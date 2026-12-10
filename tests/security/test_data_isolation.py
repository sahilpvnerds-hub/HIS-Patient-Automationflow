"""One patient's data must never be visible to another unauthorised user."""

from datetime import time

import pytest

from tests.builders import book, completed_consultation, paid
from tests.conftest import auth_client
from tests.factories import PatientFactory, UserFactory
from tests.helpers import fail, ok

pytestmark = [pytest.mark.security, pytest.mark.critical]


@pytest.fixture
def victim(doctor, receptionist, billing_clerk, lab_test):
    """Another patient with a full clinical record."""
    patient = PatientFactory()
    consultation, lab = completed_consultation(
        patient, doctor, receptionist, lab_tests=[lab_test], start=time(11, 0)
    )
    return {"patient": patient, "consultation": consultation, "lab": lab}


@pytest.fixture
def victim_paid(doctor, receptionist, billing_clerk):
    patient = PatientFactory()
    _consultation, invoice = paid(patient, doctor, receptionist, billing_clerk, start=time(12, 0))
    return {"patient": patient, "invoice": invoice, "payment": invoice.payments.first()}


def test_patient_cannot_read_another_patients_profile(patient_client, victim):
    pid = victim["patient"].patient_id
    fail(patient_client.get(f"/api/v1/patients/{pid}/"), 404)
    fail(patient_client.get(f"/api/v1/patients/{pid}/history/"), 404)


def test_patient_list_only_contains_self(patient_client, patient, victim):
    data = ok(patient_client.get("/api/v1/patients/"))
    assert [p["patient_id"] for p in data] == [patient.patient_id]


def test_patient_cannot_read_another_patients_clinical_records(patient_client, victim):
    fail(patient_client.get(f"/api/v1/consultations/{victim['consultation'].id}/"), 404)
    fail(patient_client.get(f"/api/v1/laboratory/requests/{victim['lab'].id}/"), 404)
    fail(patient_client.get(f"/api/v1/workflow/visits/{victim['consultation'].visit_id}/"), 404)
    assert ok(patient_client.get("/api/v1/consultations/")) == []


def test_patient_cannot_read_another_patients_billing(patient_client, victim_paid):
    fail(patient_client.get(f"/api/v1/billing/invoices/{victim_paid['invoice'].id}/"), 404)
    fail(patient_client.get(f"/api/v1/billing/payments/{victim_paid['payment'].id}/"), 404)
    assert ok(patient_client.get("/api/v1/billing/invoices/")) == []


def test_patient_history_param_cannot_target_others(patient_client, victim):
    data = ok(
        patient_client.get(
            "/api/v1/appointments/history/", {"patient": victim["patient"].patient_id}
        )
    )
    assert all(a["patient"]["patient_id"] != victim["patient"].patient_id for a in data)
    fail(
        patient_client.get(
            "/api/v1/consultations/history/", {"patient": victim["patient"].patient_id}
        ),
        404,
    )


def test_doctor_cannot_access_patients_they_do_not_treat(other_doctor_client, victim):
    pid = victim["patient"].patient_id
    fail(other_doctor_client.get(f"/api/v1/patients/{pid}/"), 404)
    fail(other_doctor_client.get(f"/api/v1/consultations/{victim['consultation'].id}/"), 404)
    assert ok(other_doctor_client.get("/api/v1/patients/")) == []


def test_doctor_gains_access_once_patient_is_booked_with_them(
    other_doctor_client, other_doctor, receptionist, victim
):
    book(victim["patient"], other_doctor, receptionist, start=time(16, 0))
    ok(other_doctor_client.get(f"/api/v1/patients/{victim['patient'].patient_id}/"))


def test_lab_technician_cannot_browse_patient_registry(lab_client, victim):
    fail(lab_client.get(f"/api/v1/patients/{victim['patient'].patient_id}/"), 403)


def test_patient_without_linked_record_sees_nothing(victim):
    orphan = auth_client(UserFactory(role="PATIENT"))
    assert ok(orphan.get("/api/v1/patients/")) == []
    fail(orphan.get("/api/v1/appointments/history/"), 404)


def test_patient_cannot_cancel_someone_elses_appointment(patient_client, doctor, receptionist):
    other = book(PatientFactory(), doctor, receptionist, start=time(14, 0))
    fail(patient_client.post(f"/api/v1/appointments/{other.id}/cancel/", {"reason": "x"}), 404)
