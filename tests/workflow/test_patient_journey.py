"""End-to-end patient journey, driven exclusively through the REST API.

Registration -> Appointment -> Check-in -> Queue token -> Consultation -> Diagnosis ->
Prescription -> Lab request -> Lab results -> Billing -> Payment -> Discharge
"""

from decimal import Decimal

import pytest

from apps.workflow.models import ActivityLog, Visit
from tests.conftest import auth_client
from tests.factories import TEST_PASSWORD
from tests.helpers import fail, ok

pytestmark = [pytest.mark.workflow, pytest.mark.critical]

API = "/api/v1"


def register_patient(client, **overrides):
    payload = {
        "first_name": "Asha",
        "last_name": "Journeyman",
        "date_of_birth": "1988-04-12",
        "gender": "FEMALE",
        "mobile": "+919812345670",
        "email": "asha.journey@example.test",
        "address": "42 Sample Road, Testville",
        "blood_group": "B+",
    }
    payload.update(overrides)
    return ok(client.post(f"{API}/patients/", payload), 201)


def book(client, patient_id, doctor_id, start="09:00", on="2030-01-07"):
    return ok(
        client.post(
            f"{API}/appointments/",
            {
                "patient": patient_id,
                "doctor": doctor_id,
                "appointment_date": on,
                "start_time": start,
                "reason": "Fever and cough",
            },
        ),
        201,
    )


def test_complete_patient_journey_with_lab(
    reception_client,
    doctor_client,
    lab_client,
    billing_client,
    admin_client,
    doctor,
    medicine,
    lab_test,
):
    # 1. Registration
    patient = register_patient(reception_client)
    pid = patient["patient_id"]
    assert pid.startswith("PAT-") and patient["status"] == "ACTIVE"

    # Patient portal account (created by admin) - used later to read the lab report.
    ok(
        admin_client.post(
            f"{API}/accounts/users/",
            {
                "username": "asha.portal",
                "password": TEST_PASSWORD,
                "first_name": "Asha",
                "last_name": "Journeyman",
                "role": "PATIENT",
                "patient_id": pid,
            },
        ),
        201,
    )
    login = ok(
        auth_client(None).post(
            f"{API}/auth/login/", {"username": "asha.portal", "password": TEST_PASSWORD}
        )
    )
    portal = auth_client(None)
    portal.credentials(HTTP_AUTHORIZATION=f"Bearer {login['access']}")

    # 2. Doctor availability + appointment booking
    availability = ok(
        reception_client.get(
            f"{API}/appointments/doctor-availability/",
            {"doctor": doctor.id, "date": "2030-01-07"},
        )
    )
    first_free = next(s for s in availability["slots"] if s["is_available"])
    appointment = book(reception_client, pid, doctor.id, start=first_free["start_time"])
    assert appointment["visit_stage"] == "SCHEDULED"
    visit_id = appointment["visit_id"]

    # 3. Check-in + 4. queue token
    checkin = ok(reception_client.post(f"{API}/checkins/", {"appointment": appointment["id"]}), 201)
    assert checkin["token_number"].startswith("TKN-20300107-")
    assert checkin["status"] == "WAITING" and checkin["visit_stage"] == "CHECKED_IN"
    token = ok(reception_client.get(f"{API}/checkins/{checkin['id']}/token/"))
    assert token["patients_ahead"] == 0
    called = ok(doctor_client.post(f"{API}/checkins/queue/call-next/", {}))
    assert called["id"] == checkin["id"] and called["status"] == "IN_PROGRESS"

    # 5. Consultation, 6. diagnosis, clinical notes
    consultation = ok(
        doctor_client.post(
            f"{API}/consultations/",
            {
                "visit": visit_id,
                "chief_complaint": "Fever and dry cough for 3 days",
                "blood_pressure": "118/76",
                "temperature_c": "38.4",
                "pulse_rate": 96,
            },
        ),
        201,
    )
    cid = consultation["id"]
    assert consultation["visit_stage"] == "IN_CONSULTATION"
    ok(
        doctor_client.post(
            f"{API}/consultations/{cid}/diagnoses/",
            {"code": "J06.9", "description": "Acute upper respiratory infection"},
        ),
        201,
    )
    ok(
        doctor_client.post(
            f"{API}/consultations/{cid}/notes/",
            {"note_type": "OBSERVATION", "content": "Mild pharyngeal congestion."},
        ),
        201,
    )

    # 7. Prescription
    prescription = ok(
        doctor_client.post(
            f"{API}/prescriptions/",
            {
                "consultation": cid,
                "items": [
                    {
                        "medicine": medicine.id,
                        "dosage": "1 tablet",
                        "frequency": "TID",
                        "route": "ORAL",
                        "duration_days": 5,
                        "quantity": 15,
                    }
                ],
            },
        ),
        201,
    )
    assert prescription["prescription_number"].startswith("RX-")

    # 8. Lab request (during consultation) then complete the consultation
    lab_request = ok(
        doctor_client.post(
            f"{API}/laboratory/requests/",
            {"consultation": cid, "priority": "URGENT", "tests": [lab_test.id]},
        ),
        201,
    )
    lid = lab_request["id"]
    completed = ok(doctor_client.post(f"{API}/consultations/{cid}/complete/"))
    assert completed["status"] == "COMPLETED"
    assert completed["visit_stage"] == "LAB_PENDING"

    # Billing must be rejected while lab results are pending.
    fail(billing_client.post(f"{API}/billing/invoices/", {"visit": visit_id}), 409)
    # The report is not visible to the patient yet.
    fail(portal.get(f"{API}/laboratory/requests/{lid}/report/"), 409)

    # 9. Lab results workflow
    for new_status in ("SAMPLE_COLLECTED", "PROCESSING"):
        ok(lab_client.post(f"{API}/laboratory/requests/{lid}/status/", {"status": new_status}))
    ok(
        lab_client.post(
            f"{API}/laboratory/requests/{lid}/results/",
            {"results": [{"lab_test": lab_test.id, "result_value": "11.2", "is_abnormal": True}]},
        )
    )
    for new_status in ("COMPLETED", "REPORT_AVAILABLE"):
        ok(lab_client.post(f"{API}/laboratory/requests/{lid}/status/", {"status": new_status}))
    assert Visit.objects.get(pk=visit_id).stage == Visit.Stage.LAB_COMPLETED
    report = ok(portal.get(f"{API}/laboratory/requests/{lid}/report/"))
    assert report["items"][0]["result_value"] == "11.2"

    # 10. Billing: fee 500 + lab 300 + medicine 15 x 2.50 - discount 50 = 787.50
    invoice = ok(
        billing_client.post(
            f"{API}/billing/invoices/", {"visit": visit_id, "discount_amount": "50.00"}
        ),
        201,
    )
    assert Decimal(invoice["subtotal"]) == Decimal("837.50")
    assert Decimal(invoice["total_amount"]) == Decimal("787.50")
    assert {i["item_type"] for i in invoice["items"]} == {"CONSULTATION", "LAB", "MEDICINE"}
    iid = invoice["id"]

    # 11. Payment (partial + duplicate attempt + final)
    first = billing_client.post(
        f"{API}/billing/payments/",
        {"invoice": iid, "amount": "300.00", "method": "CASH"},
        HTTP_IDEMPOTENCY_KEY="journey-pay-1",
    )
    ok(first, 201)
    duplicate = billing_client.post(
        f"{API}/billing/payments/",
        {"invoice": iid, "amount": "300.00", "method": "CASH"},
        HTTP_IDEMPOTENCY_KEY="journey-pay-1",
    )
    assert fail(duplicate, 409)["error_code"] == "duplicate_payment"
    assert ok(billing_client.get(f"{API}/billing/invoices/{iid}/status/"))["status"] == (
        "PARTIALLY_PAID"
    )
    ok(
        billing_client.post(
            f"{API}/billing/payments/",
            {
                "invoice": iid,
                "amount": "487.50",
                "method": "CARD",
                "transaction_reference": "TXN-SAMPLE-0001",
            },
            HTTP_IDEMPOTENCY_KEY="journey-pay-2",
        ),
        201,
    )
    status = ok(billing_client.get(f"{API}/billing/invoices/{iid}/status/"))
    assert status["status"] == "PAID" and Decimal(status["balance_due"]) == 0

    # 12. Discharge
    discharge = ok(doctor_client.post(f"{API}/discharges/", {"visit": visit_id}), 201)
    did = discharge["id"]
    assert discharge["final_diagnosis"] == "Acute upper respiratory infection"
    ok(
        doctor_client.put(
            f"{API}/discharges/{did}/summary/",
            {
                "treatment_summary": "Antipyretics; investigations reviewed.",
                "condition_at_discharge": "IMPROVED",
                "follow_up_instructions": "Review after one week if symptoms persist.",
            },
        )
    )
    validation = ok(billing_client.post(f"{API}/discharges/{did}/billing-validation/"))
    assert validation["is_cleared"] is True
    confirmed = ok(doctor_client.post(f"{API}/discharges/{did}/confirm/"))
    assert confirmed["status"] == "CONFIRMED" and confirmed["visit_stage"] == "DISCHARGED"
    assert fail(doctor_client.post(f"{API}/discharges/{did}/confirm/"), 409)["error_code"] == (
        "duplicate_discharge"
    )

    # Journey timeline contains every stage transition in order.
    timeline = ok(doctor_client.get(f"{API}/workflow/visits/{visit_id}/timeline/"))["timeline"]
    stages = [entry["to_stage"] for entry in timeline if entry["to_stage"]]
    assert stages == [
        "SCHEDULED",
        "CHECKED_IN",
        "IN_CONSULTATION",
        "LAB_PENDING",
        "LAB_COMPLETED",
        "BILLED",
        "PAID",
        "DISCHARGED",
    ]
    history = ok(reception_client.get(f"{API}/patients/{pid}/history/"))
    assert len(history["consultations"]) == 1
    assert history["invoices"][0]["status"] == "PAID"
    assert history["discharges"][0]["status"] == "CONFIRMED"
    assert ActivityLog.objects.filter(patient__patient_id=pid).count() >= 20


def test_journey_without_lab_tests(
    reception_client, doctor_client, billing_client, doctor, medicine
):
    pid = register_patient(reception_client, mobile="9811111111")["patient_id"]
    appointment = book(reception_client, pid, doctor.id, start="10:00")
    visit_id = appointment["visit_id"]
    ok(reception_client.post(f"{API}/checkins/", {"appointment": appointment["id"]}), 201)
    cid = ok(
        doctor_client.post(f"{API}/consultations/", {"visit": visit_id, "chief_complaint": "Rash"}),
        201,
    )["id"]
    ok(
        doctor_client.post(
            f"{API}/consultations/{cid}/diagnoses/", {"description": "Contact dermatitis"}
        ),
        201,
    )
    assert ok(doctor_client.post(f"{API}/consultations/{cid}/complete/"))["visit_stage"] == (
        "CONSULTATION_COMPLETED"
    )
    invoice = ok(billing_client.post(f"{API}/billing/invoices/", {"visit": visit_id}), 201)
    assert Decimal(invoice["total_amount"]) == Decimal("500.00")
    ok(
        billing_client.post(
            f"{API}/billing/payments/",
            {
                "invoice": invoice["id"],
                "amount": "500.00",
                "method": "UPI",
                "transaction_reference": "UPI-SAMPLE-77",
            },
            HTTP_IDEMPOTENCY_KEY="no-lab-pay",
        ),
        201,
    )
    did = ok(doctor_client.post(f"{API}/discharges/", {"visit": visit_id}), 201)["id"]
    ok(
        doctor_client.put(
            f"{API}/discharges/{did}/summary/",
            {"treatment_summary": "Topical steroid.", "condition_at_discharge": "STABLE"},
        )
    )
    ok(billing_client.post(f"{API}/discharges/{did}/billing-validation/"))
    assert ok(doctor_client.post(f"{API}/discharges/{did}/confirm/"))["visit_stage"] == "DISCHARGED"
    stages = list(
        ActivityLog.objects.filter(visit_id=visit_id)
        .exclude(to_stage="")
        .order_by("created_at", "id")
        .values_list("to_stage", flat=True)
    )
    assert stages == [
        "SCHEDULED",
        "CHECKED_IN",
        "IN_CONSULTATION",
        "CONSULTATION_COMPLETED",
        "BILLED",
        "PAID",
        "DISCHARGED",
    ]


def test_cancelled_appointment_closes_journey(reception_client, doctor):
    pid = register_patient(reception_client, mobile="9822222222")["patient_id"]
    appointment = book(reception_client, pid, doctor.id, start="11:00")
    cancelled = ok(
        reception_client.post(
            f"{API}/appointments/{appointment['id']}/cancel/", {"reason": "Patient request"}
        )
    )
    assert cancelled["status"] == "CANCELLED" and cancelled["visit_stage"] == "CANCELLED"
    # A cancelled journey cannot continue.
    fail(reception_client.post(f"{API}/checkins/", {"appointment": appointment["id"]}), 409)
    # The freed slot can be booked again.
    book(reception_client, pid, doctor.id, start="11:00")
