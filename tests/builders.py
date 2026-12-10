"""Service-level builders that move a visit to a given point in the patient journey.

API tests use these to set up preconditions quickly and then exercise one endpoint.
The end-to-end tests in ``tests/workflow`` drive the whole journey through the API.
"""

from datetime import time
from decimal import Decimal

from apps.appointments import services as appointment_services
from apps.billing import services as billing_services
from apps.checkins import services as checkin_services
from apps.consultations import services as consultation_services
from apps.discharges import services as discharge_services
from apps.laboratory import services as lab_services
from apps.laboratory.models import LabRequest
from apps.prescriptions import services as rx_services
from tests.constants import TODAY


def book(patient, doctor, actor, *, on=None, start=time(9, 0)):
    return appointment_services.book_appointment(
        patient=patient, doctor=doctor, appointment_date=on or TODAY, start_time=start, actor=actor
    )


def checked_in(patient, doctor, actor, **kwargs):
    appointment = book(patient, doctor, actor, **kwargs)
    return checkin_services.check_in(appointment, actor=actor)


def in_consultation(patient, doctor, actor, **kwargs):
    checkin = checked_in(patient, doctor, actor, **kwargs)
    return consultation_services.start_consultation(
        visit=checkin.visit, user=doctor.user, data={"chief_complaint": "Fever for three days"}
    )


def add_diagnosis(consultation):
    return consultation_services.add_diagnosis(
        consultation,
        user=consultation.doctor.user,
        data={"code": "J06.9", "description": "Acute upper respiratory infection"},
    )


def completed_consultation(patient, doctor, actor, *, lab_tests=None, medicines=None, **kwargs):
    consultation = in_consultation(patient, doctor, actor, **kwargs)
    add_diagnosis(consultation)
    lab_request = None
    if medicines:
        rx_services.create_prescription(
            consultation=consultation,
            user=doctor.user,
            items=[
                {
                    "medicine": medicine,
                    "dosage": "1 tablet",
                    "frequency": "BD",
                    "route": "ORAL",
                    "duration_days": 5,
                    "quantity": 10,
                }
                for medicine in medicines
            ],
        )
    if lab_tests:
        lab_request = lab_services.create_lab_request(
            consultation=consultation, user=doctor.user, tests=list(lab_tests)
        )
    consultation_services.complete_consultation(consultation, user=doctor.user)
    consultation.refresh_from_db()
    return consultation, lab_request


def complete_lab(lab_request, lab_user):
    Status = LabRequest.Status
    lab_services.update_status(lab_request, user=lab_user, new_status=Status.SAMPLE_COLLECTED)
    lab_services.update_status(lab_request, user=lab_user, new_status=Status.PROCESSING)
    lab_services.record_results(
        lab_request,
        user=lab_user,
        results=[
            {"lab_test": item.lab_test, "result_value": "13.4", "is_abnormal": False}
            for item in lab_request.items.all()
        ],
    )
    lab_services.update_status(lab_request, user=lab_user, new_status=Status.COMPLETED)
    lab_services.update_status(lab_request, user=lab_user, new_status=Status.REPORT_AVAILABLE)
    lab_request.refresh_from_db()
    return lab_request


def billed(patient, doctor, actor, billing_user, **kwargs):
    consultation, _ = completed_consultation(patient, doctor, actor, **kwargs)
    invoice = billing_services.generate_invoice(visit=consultation.visit, actor=billing_user)
    return consultation, invoice


def paid(patient, doctor, actor, billing_user, **kwargs):
    consultation, invoice = billed(patient, doctor, actor, billing_user, **kwargs)
    billing_services.process_payment(
        invoice=invoice,
        actor=billing_user,
        amount=invoice.total_amount,
        method="CASH",
        idempotency_key=f"pay-{invoice.invoice_number}",
    )
    invoice.refresh_from_db()
    return consultation, invoice


def discharge_ready(patient, doctor, actor, billing_user, **kwargs):
    """Paid visit with a requested discharge, completed summary and cleared billing."""
    consultation, _invoice = paid(patient, doctor, actor, billing_user, **kwargs)
    discharge = discharge_services.request_discharge(visit=consultation.visit, actor=doctor.user)
    discharge_services.update_summary(
        discharge,
        actor=doctor.user,
        data={
            "final_diagnosis": "Acute upper respiratory infection",
            "treatment_summary": "Symptomatic treatment given.",
            "condition_at_discharge": "IMPROVED",
        },
    )
    discharge_services.validate_final_billing(discharge, actor=billing_user)
    discharge.refresh_from_db()
    return discharge


ZERO = Decimal("0.00")
