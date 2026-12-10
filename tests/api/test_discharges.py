from datetime import time

import pytest

from apps.discharges.models import Discharge
from apps.workflow.models import Visit
from tests.builders import book, completed_consultation, discharge_ready, in_consultation, paid
from tests.helpers import fail, ok

pytestmark = [pytest.mark.api, pytest.mark.functional]

URL = "/api/v1/discharges/"
SUMMARY = {
    "final_diagnosis": "Viral fever",
    "treatment_summary": "Hydration and antipyretics.",
    "condition_at_discharge": "RECOVERED",
    "follow_up_instructions": "Return if fever recurs.",
    "follow_up_date": "2030-01-14",
}


class TestRequest:
    @pytest.mark.critical
    def test_request(self, doctor_client, patient, doctor, receptionist, billing_clerk):
        consultation, _ = paid(patient, doctor, receptionist, billing_clerk)
        data = ok(
            doctor_client.post(URL, {"visit": consultation.visit_id, "reason": "Recovered"}), 201
        )
        assert data["discharge_number"].startswith("DIS-") and data["status"] == "REQUESTED"
        assert data["final_diagnosis"] == "Acute upper respiratory infection"

    def test_not_before_consultation_completed(self, doctor_client, patient, doctor, receptionist):
        consultation = in_consultation(patient, doctor, receptionist)
        fail(doctor_client.post(URL, {"visit": consultation.visit_id}), 409)

    def test_duplicate_request(self, nurse_client, patient, doctor, receptionist):
        consultation, _ = completed_consultation(patient, doctor, receptionist)
        ok(nurse_client.post(URL, {"visit": consultation.visit_id}), 201)
        assert (
            fail(nurse_client.post(URL, {"visit": consultation.visit_id}), 409)["error_code"]
            == "duplicate_discharge"
        )

    def test_non_treating_doctor(
        self, other_doctor_client, patient, doctor, other_doctor, receptionist
    ):
        consultation, _ = completed_consultation(patient, doctor, receptionist)
        book(patient, other_doctor, receptionist, start=time(15, 0))
        fail(other_doctor_client.post(URL, {"visit": consultation.visit_id}), 403)


class TestSummaryAndValidation:
    @pytest.fixture
    def discharge(self, patient, doctor, receptionist):
        consultation, _ = completed_consultation(patient, doctor, receptionist)
        from apps.discharges.services import request_discharge

        return request_discharge(visit=consultation.visit, actor=doctor.user)

    def test_summary_update_and_read(self, doctor_client, nurse_client, discharge):
        ok(doctor_client.put(f"{URL}{discharge.id}/summary/", SUMMARY))
        data = ok(nurse_client.get(f"{URL}{discharge.id}/summary/"))
        assert data["condition_at_discharge"] == "RECOVERED" and data["status"] == "REQUESTED"

    def test_follow_up_must_be_future(self, doctor_client, discharge):
        fail(
            doctor_client.put(f"{URL}{discharge.id}/summary/", {"follow_up_date": "2030-01-01"}),
            400,
        )

    def test_nurse_cannot_write_summary(self, nurse_client, discharge):
        fail(nurse_client.put(f"{URL}{discharge.id}/summary/", SUMMARY), 403)

    @pytest.mark.critical
    def test_pending_billing_blocks_discharge(self, billing_client, discharge):
        report = ok(billing_client.get(f"{URL}{discharge.id}/billing-validation/"))
        assert report["is_cleared"] is False
        failed = {c["check"] for c in report["checks"] if not c["passed"]}
        assert failed == {"invoice_generated", "invoice_paid"}
        body = fail(billing_client.post(f"{URL}{discharge.id}/billing-validation/"), 409)
        assert body["error_code"] == "billing_not_cleared"
        assert {"invoice_generated", "invoice_paid"} <= set(body["errors"])

    def test_partial_payment_blocks_discharge(self, billing_client, discharge, billing_clerk):
        from apps.billing.services import generate_invoice, process_payment

        invoice = generate_invoice(visit=discharge.visit, actor=billing_clerk)
        process_payment(
            invoice=invoice,
            actor=billing_clerk,
            amount="100.00",
            method="CASH",
            idempotency_key="pp",
        )
        body = fail(billing_client.post(f"{URL}{discharge.id}/billing-validation/"), 409)
        assert "Outstanding balance: 400.00" in body["errors"]["invoice_paid"][0]

    def test_confirm_requires_validation(self, doctor_client, discharge):
        assert (
            fail(doctor_client.post(f"{URL}{discharge.id}/confirm/"), 409)["error_code"]
            == "invalid_transition"
        )


class TestConfirmation:
    @pytest.mark.critical
    def test_confirm(self, doctor_client, patient, doctor, receptionist, billing_clerk):
        discharge = discharge_ready(patient, doctor, receptionist, billing_clerk)
        data = ok(doctor_client.post(f"{URL}{discharge.id}/confirm/"))
        assert data["status"] == "CONFIRMED" and data["confirmed_at"]
        assert Visit.objects.get(pk=discharge.visit_id).stage == Visit.Stage.DISCHARGED

    def test_duplicate_discharge_processing(
        self, doctor_client, patient, doctor, receptionist, billing_clerk
    ):
        discharge = discharge_ready(patient, doctor, receptionist, billing_clerk)
        ok(doctor_client.post(f"{URL}{discharge.id}/confirm/"))
        assert (
            fail(doctor_client.post(f"{URL}{discharge.id}/confirm/"), 409)["error_code"]
            == "duplicate_discharge"
        )
        fail(doctor_client.put(f"{URL}{discharge.id}/summary/", SUMMARY), 409)

    def test_incomplete_summary(self, doctor_client, patient, doctor, receptionist, billing_clerk):
        discharge = discharge_ready(patient, doctor, receptionist, billing_clerk)
        Discharge.objects.filter(pk=discharge.pk).update(treatment_summary="")
        body = fail(doctor_client.post(f"{URL}{discharge.id}/confirm/"), 400)
        assert body["error_code"] == "summary_incomplete" and "treatment_summary" in body["errors"]

    def test_history(
        self, doctor_client, patient_client, patient, doctor, receptionist, billing_clerk
    ):
        discharge = discharge_ready(patient, doctor, receptionist, billing_clerk)
        ok(doctor_client.post(f"{URL}{discharge.id}/confirm/"))
        assert (
            ok(doctor_client.get(f"{URL}history/", {"patient": patient.patient_id}))[0]["status"]
            == "CONFIRMED"
        )
        assert len(ok(patient_client.get(f"{URL}history/"))) == 1
        fail(doctor_client.get(f"{URL}history/"), 400)
