"""Database relationships and constraints back up the service-level rules."""

import threading
from datetime import time
from decimal import Decimal

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.models import ProtectedError

from apps.appointments import services as appointment_services
from apps.appointments.models import Appointment
from apps.billing.models import Invoice, Payment
from apps.checkins.models import CheckIn
from apps.common.exceptions import ConflictError
from apps.common.sequences import next_number
from apps.discharges.models import Discharge
from apps.patients.models import Patient
from apps.workflow.models import Visit
from tests.builders import billed, book, checked_in, completed_consultation
from tests.constants import TODAY
from tests.factories import PatientFactory, UserFactory, create_doctor

pytestmark = [pytest.mark.integration]


def test_journey_relationships(patient, doctor, receptionist, billing_clerk, lab_test, medicine):
    consultation, invoice = billed(
        patient, doctor, receptionist, billing_clerk, medicines=[medicine]
    )
    visit = consultation.visit
    assert visit.appointment.patient == patient == visit.patient
    assert visit.checkin.appointment == visit.appointment
    assert visit.consultation == consultation
    assert invoice.visit == visit and invoice.patient == patient
    assert consultation.prescriptions.get().patient == patient
    assert patient.visits.count() == patient.appointments.count() == 1


def test_db_prevents_double_booking_even_without_service(patient, other_patient, doctor):
    Appointment.objects.create(
        appointment_number="APT-X1",
        patient=patient,
        doctor=doctor,
        appointment_date=TODAY,
        start_time=time(9),
        end_time=time(9, 15),
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        Appointment.objects.create(
            appointment_number="APT-X2",
            patient=other_patient,
            doctor=doctor,
            appointment_date=TODAY,
            start_time=time(9),
            end_time=time(9, 15),
        )


def test_cancelled_slot_can_be_reused_at_db_level(patient, other_patient, doctor):
    Appointment.objects.create(
        appointment_number="APT-C1",
        patient=patient,
        doctor=doctor,
        appointment_date=TODAY,
        start_time=time(9),
        end_time=time(9, 15),
        status=Appointment.Status.CANCELLED,
    )
    Appointment.objects.create(
        appointment_number="APT-C2",
        patient=other_patient,
        doctor=doctor,
        appointment_date=TODAY,
        start_time=time(9),
        end_time=time(9, 15),
    )


def test_one_checkin_per_appointment(patient, doctor, receptionist):
    checkin = checked_in(patient, doctor, receptionist)
    with pytest.raises(IntegrityError), transaction.atomic():
        CheckIn.objects.create(
            appointment=checkin.appointment,
            visit=checkin.visit,
            patient=patient,
            doctor=doctor,
            queue_date=TODAY,
            queue_number=99,
            token_number="T-dup",
        )


def test_one_invoice_and_discharge_per_visit(patient, doctor, receptionist, billing_clerk):
    consultation, _invoice = billed(patient, doctor, receptionist, billing_clerk)
    with pytest.raises(IntegrityError), transaction.atomic():
        Invoice.objects.create(invoice_number="INV-dup", visit=consultation.visit, patient=patient)
    Discharge.objects.create(discharge_number="DIS-1", visit=consultation.visit, patient=patient)
    with pytest.raises(IntegrityError), transaction.atomic():
        Discharge.objects.create(
            discharge_number="DIS-2", visit=consultation.visit, patient=patient
        )


def test_invoice_cannot_be_overpaid_at_db_level(patient, doctor, receptionist, billing_clerk):
    _, invoice = billed(patient, doctor, receptionist, billing_clerk)
    with pytest.raises(IntegrityError), transaction.atomic():
        Invoice.objects.filter(pk=invoice.pk).update(amount_paid=Decimal("500.01"))


def test_payment_idempotency_key_unique(patient, doctor, receptionist, billing_clerk):
    _, invoice = billed(patient, doctor, receptionist, billing_clerk)
    Payment.objects.create(
        payment_number="P1",
        invoice=invoice,
        patient=patient,
        amount=1,
        method="CASH",
        idempotency_key="k",
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        Payment.objects.create(
            payment_number="P2",
            invoice=invoice,
            patient=patient,
            amount=1,
            method="CASH",
            idempotency_key="k",
        )


def test_patients_with_history_cannot_be_deleted(patient, doctor, receptionist):
    book(patient, doctor, receptionist)
    with pytest.raises(ProtectedError):
        patient.delete()


def test_sequences_are_monotonic():
    first, second = next_number("TST"), next_number("TST")
    assert (first, second) == ("TST-1001", "TST-1002")


@pytest.mark.django_db(transaction=True)
def test_concurrent_double_booking_only_one_succeeds():
    """Two simultaneous requests for the same slot: exactly one wins (real DB locking)."""
    doctor = create_doctor()
    actor = UserFactory()
    patients = [PatientFactory(), PatientFactory()]
    barrier = threading.Barrier(2)
    results: list[str] = []

    def attempt(patient):
        try:
            barrier.wait()
            appointment_services.book_appointment(
                patient=patient,
                doctor=doctor,
                appointment_date=TODAY,
                start_time=time(9, 0),
                actor=actor,
            )
            results.append("booked")
        except ConflictError:
            results.append("conflict")
        finally:
            connection.close()

    threads = [threading.Thread(target=attempt, args=(p,)) for p in patients]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert sorted(results) == ["booked", "conflict"]
    assert Appointment.objects.filter(doctor=doctor).count() == 1
    assert Visit.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_duplicate_payments_only_one_succeeds():
    doctor = create_doctor()
    actor = UserFactory()
    billing_user = UserFactory(role="BILLING_CLERK")
    _, invoice = billed(PatientFactory(), doctor, actor, billing_user)
    from apps.billing import services as billing_services

    barrier = threading.Barrier(2)
    results: list[str] = []

    def attempt(key):
        try:
            barrier.wait()
            billing_services.process_payment(
                invoice=invoice,
                actor=billing_user,
                amount=Decimal("500.00"),
                method="CASH",
                idempotency_key=key,
            )
            results.append("paid")
        except ConflictError:
            results.append("conflict")
        finally:
            connection.close()

    threads = [threading.Thread(target=attempt, args=(k,)) for k in ("k-a", "k-b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    invoice.refresh_from_db()
    assert sorted(results) == ["conflict", "paid"]
    assert invoice.amount_paid == Decimal("500.00") and Payment.objects.count() == 1


def test_completed_consultation_patient_link(patient, doctor, receptionist):
    consultation, _ = completed_consultation(patient, doctor, receptionist)
    assert Patient.objects.get(consultations=consultation) == patient
