import pytest

from apps.patients.models import Patient
from apps.workflow.models import ActivityLog
from tests.builders import book
from tests.factories import PatientFactory
from tests.helpers import fail, ok

pytestmark = [pytest.mark.api, pytest.mark.functional]

URL = "/api/v1/patients/"


def payload(**overrides):
    data = {
        "first_name": "Meera",
        "last_name": "Samplekar",
        "date_of_birth": "1992-06-15",
        "gender": "FEMALE",
        "mobile": "9876500001",
        "email": "Meera.Sample@Example.test",
        "address": "7 Demo Lane",
        "blood_group": "A+",
    }
    data.update(overrides)
    return data


class TestPatientRegistration:
    @pytest.mark.critical
    def test_valid_registration(self, reception_client, receptionist):
        response = reception_client.post(URL, payload())
        body = response.json()
        assert response.status_code == 201
        assert body["message"] == "Patient registered successfully"
        data = body["data"]
        assert data["patient_id"].startswith("PAT-") and data["status"] == "ACTIVE"
        assert data["email"] == "meera.sample@example.test"  # normalised
        patient = Patient.objects.get(patient_id=data["patient_id"])
        assert patient.registered_by == receptionist
        assert ActivityLog.objects.filter(
            patient=patient, action=ActivityLog.Action.PATIENT_REGISTERED
        ).exists()

    def test_patient_ids_are_sequential_and_unique(self, reception_client):
        first = ok(reception_client.post(URL, payload()), 201)["patient_id"]
        second = ok(
            reception_client.post(URL, payload(first_name="Ravi", mobile="9876500002")), 201
        )["patient_id"]
        assert int(second.split("-")[1]) == int(first.split("-")[1]) + 1

    def test_missing_mobile_is_rejected(self, reception_client):
        data = payload()
        del data["mobile"]
        body = fail(reception_client.post(URL, data), 400)
        assert body["message"] == "Patient registration failed"
        assert body["errors"]["mobile"] == ["This field is required."]

    @pytest.mark.parametrize(
        "field,value",
        [
            ("mobile", "12345"),
            ("mobile", "abcdefghij"),
            ("first_name", "R0b3rt"),
            ("last_name", "<script>"),
            ("date_of_birth", "2031-01-01"),
            ("date_of_birth", "1850-01-01"),
            ("gender", "UNKNOWN"),
            ("blood_group", "Z+"),
            ("email", "not-an-email"),
        ],
    )
    def test_invalid_field_values(self, reception_client, field, value):
        body = fail(reception_client.post(URL, payload(**{field: value})), 400)
        assert field in body["errors"]

    def test_mobile_is_normalised(self, reception_client):
        data = ok(reception_client.post(URL, payload(mobile="+91 98123-45670")), 201)
        assert data["mobile"] == "+919812345670"

    @pytest.mark.critical
    def test_duplicate_mobile_is_rejected(self, reception_client):
        ok(reception_client.post(URL, payload()), 201)
        body = fail(reception_client.post(URL, payload(first_name="Other")), 409)
        assert body["error_code"] == "duplicate_patient"
        assert "mobile" in body["errors"]
        assert Patient.objects.count() == 1

    def test_duplicate_name_and_birth_date_is_rejected(self, reception_client):
        ok(reception_client.post(URL, payload()), 201)
        body = fail(
            reception_client.post(URL, payload(first_name="MEERA", mobile="9876509999")), 409
        )
        assert "non_field_errors" in body["errors"]

    def test_read_only_fields_cannot_be_mass_assigned(self, reception_client):
        data = ok(
            reception_client.post(
                URL, payload(patient_id="PAT-1", status="DECEASED", registration_date="2001-01-01")
            ),
            201,
        )
        assert data["patient_id"] != "PAT-1"
        assert data["status"] == "ACTIVE"
        assert data["registration_date"] == "2030-01-07"


class TestPatientProfileAndUpdate:
    def test_profile(self, reception_client, patient):
        data = ok(reception_client.get(f"{URL}{patient.patient_id}/"))
        assert data["patient_id"] == patient.patient_id
        assert data["age"] == patient.age

    def test_unknown_patient_returns_404(self, reception_client):
        body = fail(reception_client.get(f"{URL}PAT-999999/"), 404)
        assert body["error_code"] == "not_found"

    def test_partial_update(self, reception_client, patient):
        data = ok(reception_client.patch(f"{URL}{patient.patient_id}/", {"address": "New Road"}))
        assert data["address"] == "New Road"
        log = ActivityLog.objects.get(patient=patient, action=ActivityLog.Action.PATIENT_UPDATED)
        assert log.metadata == {"fields": ["address"]}  # field names only, no PHI values

    def test_full_update_requires_all_fields(self, reception_client, patient):
        body = fail(reception_client.put(f"{URL}{patient.patient_id}/", {"address": "x"}), 400)
        assert "first_name" in body["errors"]

    def test_update_to_existing_mobile_conflicts(self, reception_client, patient, other_patient):
        fail(
            reception_client.patch(f"{URL}{patient.patient_id}/", {"mobile": other_patient.mobile}),
            409,
        )

    def test_deceased_patient_cannot_be_modified(self, reception_client, patient):
        patient.status = Patient.Status.DECEASED
        patient.save()
        fail(reception_client.patch(f"{URL}{patient.patient_id}/", {"address": "x"}), 409)


class TestPatientListAndSearch:
    def test_list_is_paginated(self, reception_client):
        PatientFactory.create_batch(3)
        body = reception_client.get(URL, {"page_size": 2}).json()
        assert body["success"] is True and len(body["data"]) == 2
        assert body["pagination"]["count"] == 3 and body["pagination"]["total_pages"] == 2

    def test_filter_by_status(self, reception_client, patient, other_patient):
        other_patient.status = Patient.Status.INACTIVE
        other_patient.save()
        data = ok(reception_client.get(URL, {"status": "INACTIVE"}))
        assert [p["patient_id"] for p in data] == [other_patient.patient_id]

    def test_search_by_name(self, reception_client):
        target = PatientFactory(first_name="Zubin", last_name="Findme")
        PatientFactory(first_name="Other")
        data = ok(reception_client.get(f"{URL}search/", {"q": "zubin findme"}))
        assert [p["patient_id"] for p in data] == [target.patient_id]

    def test_search_by_mobile_and_dob(self, reception_client, patient):
        data = ok(
            reception_client.get(
                f"{URL}search/",
                {"mobile": patient.mobile[-6:], "date_of_birth": patient.date_of_birth.isoformat()},
            )
        )
        assert data[0]["patient_id"] == patient.patient_id

    def test_search_requires_criteria(self, reception_client):
        body = fail(reception_client.get(f"{URL}search/"), 400)
        assert body["message"] == "Patient search failed"


class TestPatientHistoryAndStatus:
    def test_history_structure(self, reception_client, patient, doctor, receptionist):
        book(patient, doctor, receptionist)
        data = ok(reception_client.get(f"{URL}{patient.patient_id}/history/"))
        assert data["patient_id"] == patient.patient_id
        assert len(data["appointments"]) == 1 and len(data["visits"]) == 1
        for key in ("consultations", "prescriptions", "lab_requests", "invoices", "discharges"):
            assert data[key] == []
        assert data["activities"][0]["action"] == "APPOINTMENT_BOOKED"

    def test_deactivate_and_reactivate(self, reception_client, patient):
        url = f"{URL}{patient.patient_id}/status/"
        assert (
            ok(reception_client.post(url, {"status": "INACTIVE", "reason": "Moved"}))["status"]
            == "INACTIVE"
        )
        assert ok(reception_client.post(url, {"status": "ACTIVE"}))["status"] == "ACTIVE"

    def test_reason_required_for_deactivation(self, reception_client, patient):
        body = fail(
            reception_client.post(f"{URL}{patient.patient_id}/status/", {"status": "INACTIVE"}), 400
        )
        assert "reason" in body["errors"]

    def test_same_status_conflicts(self, reception_client, patient):
        fail(reception_client.post(f"{URL}{patient.patient_id}/status/", {"status": "ACTIVE"}), 409)

    def test_deceased_is_terminal(self, reception_client, patient):
        url = f"{URL}{patient.patient_id}/status/"
        ok(reception_client.post(url, {"status": "DECEASED", "reason": "Recorded"}))
        body = fail(reception_client.post(url, {"status": "ACTIVE"}), 409)
        assert body["error_code"] == "invalid_transition"

    def test_cannot_deactivate_with_active_visit(
        self, reception_client, patient, doctor, receptionist
    ):
        book(patient, doctor, receptionist)
        fail(
            reception_client.post(
                f"{URL}{patient.patient_id}/status/", {"status": "INACTIVE", "reason": "x"}
            ),
            409,
        )

    def test_inactive_patient_cannot_book(self, reception_client, patient, doctor):
        patient.status = Patient.Status.INACTIVE
        patient.save()
        body = fail(
            reception_client.post(
                "/api/v1/appointments/",
                {
                    "patient": patient.patient_id,
                    "doctor": doctor.id,
                    "appointment_date": "2030-01-07",
                    "start_time": "09:00",
                },
            ),
            400,
        )
        assert body["error_code"] == "patient_not_active"
