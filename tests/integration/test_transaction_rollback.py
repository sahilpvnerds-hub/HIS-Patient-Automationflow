"""Multi-step operations must be all-or-nothing."""

from unittest import mock

import pytest

from apps.appointments.models import Appointment
from apps.billing.models import Invoice, Payment
from apps.checkins.models import CheckIn
from apps.common.models import Sequence
from apps.consultations.models import Consultation
from apps.discharges.models import Discharge
from apps.workflow.models import ActivityLog, Visit
from tests.builders import billed, book, checked_in, completed_consultation, discharge_ready
from tests.helpers import fail

pytestmark = [pytest.mark.integration, pytest.mark.critical]


def boom(*args, **kwargs):
    raise RuntimeError("simulated failure mid-transaction")


def test_booking_rolls_back_when_visit_creation_fails(reception_client, patient, doctor):
    with mock.patch("apps.workflow.services.start_visit", side_effect=boom):
        fail(
            reception_client.post(
                "/api/v1/appointments/",
                {
                    "patient": patient.patient_id,
                    "doctor": doctor.id,
                    "appointment_date": "2030-01-07",
                    "start_time": "09:00",
                },
            ),
            500,
        )
    assert not Appointment.objects.exists() and not Visit.objects.exists()


def test_check_in_rolls_back_when_workflow_transition_fails(
    reception_client, patient, doctor, receptionist
):
    appointment = book(patient, doctor, receptionist)
    with mock.patch("apps.workflow.services.log_activity", side_effect=boom):
        fail(reception_client.post("/api/v1/checkins/", {"appointment": appointment.id}), 500)
    appointment.refresh_from_db()
    assert appointment.status == Appointment.Status.SCHEDULED
    assert not CheckIn.objects.exists()
    assert Visit.objects.get(appointment=appointment).stage == Visit.Stage.SCHEDULED
    # the queue counter increment was rolled back too -> next token is still 001
    assert not Sequence.objects.filter(name__startswith="QUEUE-").exclude(last_value=0).exists()
    ok_checkin = reception_client.post("/api/v1/checkins/", {"appointment": appointment.id}).json()
    assert ok_checkin["data"]["queue_number"] == 1


def test_consultation_completion_rolls_back(doctor_client, patient, doctor, receptionist):
    checkin = checked_in(patient, doctor, receptionist)
    from apps.consultations import services
    from tests.builders import add_diagnosis

    consultation = services.start_consultation(
        visit=checkin.visit, user=doctor.user, data={"chief_complaint": "x"}
    )
    add_diagnosis(consultation)
    with mock.patch("apps.workflow.services.transition", side_effect=boom):
        fail(doctor_client.post(f"/api/v1/consultations/{consultation.id}/complete/"), 500)
    consultation.refresh_from_db()
    checkin.refresh_from_db()
    assert (
        consultation.status == Consultation.Status.IN_PROGRESS and consultation.completed_at is None
    )
    assert checkin.status == CheckIn.Status.IN_PROGRESS
    assert checkin.appointment.status == Appointment.Status.CHECKED_IN


def test_invoice_generation_rolls_back(billing_client, patient, doctor, receptionist):
    consultation, _ = completed_consultation(patient, doctor, receptionist)
    with mock.patch("apps.workflow.services.transition", side_effect=boom):
        fail(
            billing_client.post("/api/v1/billing/invoices/", {"visit": consultation.visit_id}), 500
        )
    assert not Invoice.objects.exists()
    assert Visit.objects.get(pk=consultation.visit_id).stage == Visit.Stage.CONSULTATION_COMPLETED


def test_final_payment_rolls_back_when_visit_transition_fails(
    billing_client, patient, doctor, receptionist, billing_clerk
):
    _, invoice = billed(patient, doctor, receptionist, billing_clerk)
    with mock.patch("apps.workflow.services.transition", side_effect=boom):
        fail(
            billing_client.post(
                "/api/v1/billing/payments/",
                {"invoice": invoice.id, "amount": "500.00", "method": "CASH"},
                HTTP_IDEMPOTENCY_KEY="rollback-key",
            ),
            500,
        )
    invoice.refresh_from_db()
    assert not Payment.objects.exists()
    assert invoice.amount_paid == 0 and invoice.status == Invoice.Status.PENDING
    # the same idempotency key can be retried after the failed attempt
    response = billing_client.post(
        "/api/v1/billing/payments/",
        {"invoice": invoice.id, "amount": "500.00", "method": "CASH"},
        HTTP_IDEMPOTENCY_KEY="rollback-key",
    )
    assert response.status_code == 201


def test_discharge_confirmation_rolls_back(
    doctor_client, patient, doctor, receptionist, billing_clerk
):
    discharge = discharge_ready(patient, doctor, receptionist, billing_clerk)
    activity_count = ActivityLog.objects.count()
    with mock.patch("apps.workflow.services.log_activity", side_effect=boom):
        fail(doctor_client.post(f"/api/v1/discharges/{discharge.id}/confirm/"), 500)
    discharge.refresh_from_db()
    assert discharge.status == Discharge.Status.BILLING_CLEARED
    assert Visit.objects.get(pk=discharge.visit_id).stage == Visit.Stage.PAID
    assert ActivityLog.objects.count() == activity_count
