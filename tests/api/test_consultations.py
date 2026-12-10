from datetime import time

import pytest

from apps.consultations.models import Diagnosis
from apps.workflow.models import Visit
from tests.builders import add_diagnosis, book, checked_in, completed_consultation, in_consultation
from tests.factories import PatientFactory
from tests.helpers import fail, ok

pytestmark = [pytest.mark.api, pytest.mark.functional]

URL = "/api/v1/consultations/"


class TestDoctorList:
    def test_doctor_list(self, reception_client, doctor, other_doctor):
        data = ok(reception_client.get(f"{URL}doctors/"))
        assert {d["id"] for d in data} == {doctor.id, other_doctor.id}
        assert data[0]["schedules"]

    def test_inactive_doctor_hidden(self, reception_client, doctor, other_doctor):
        other_doctor.user.is_active = False
        other_doctor.user.save()
        assert [d["id"] for d in ok(reception_client.get(f"{URL}doctors/"))] == [doctor.id]


class TestStartConsultation:
    @pytest.mark.critical
    def test_start(self, doctor_client, patient, doctor, receptionist):
        checkin = checked_in(patient, doctor, receptionist)
        data = ok(
            doctor_client.post(
                URL, {"visit": checkin.visit_id, "chief_complaint": "Headache", "spo2": 98}
            ),
            201,
        )
        assert data["consultation_number"].startswith("CON-")
        assert data["status"] == "IN_PROGRESS" and data["visit_stage"] == "IN_CONSULTATION"
        checkin.refresh_from_db()
        assert checkin.status == "IN_PROGRESS"

    def test_must_be_checked_in(self, doctor_client, patient, doctor, receptionist):
        appointment = book(patient, doctor, receptionist)
        body = fail(
            doctor_client.post(URL, {"visit": appointment.visit.id, "chief_complaint": "x"}), 409
        )
        assert body["error_code"] == "invalid_transition"

    def test_only_assigned_doctor_can_start(
        self, other_doctor_client, patient, doctor, other_doctor, receptionist
    ):
        checkin = checked_in(patient, doctor, receptionist)
        # make the visit visible to the other doctor (they also treat this patient)
        book(patient, other_doctor, receptionist, start=time(15, 0))
        fail(
            other_doctor_client.post(URL, {"visit": checkin.visit_id, "chief_complaint": "x"}), 403
        )

    def test_invisible_visit_returns_404(self, other_doctor_client, patient, doctor, receptionist):
        checkin = checked_in(patient, doctor, receptionist)
        fail(
            other_doctor_client.post(URL, {"visit": checkin.visit_id, "chief_complaint": "x"}), 404
        )

    def test_duplicate_consultation(self, doctor_client, patient, doctor, receptionist):
        consultation = in_consultation(patient, doctor, receptionist)
        fail(doctor_client.post(URL, {"visit": consultation.visit_id, "chief_complaint": "x"}), 409)

    def test_doctor_busy_with_another_consultation(
        self, doctor_client, patient, doctor, receptionist
    ):
        in_consultation(patient, doctor, receptionist)
        second = checked_in(PatientFactory(), doctor, receptionist, start=time(10, 0))
        body = fail(
            doctor_client.post(URL, {"visit": second.visit_id, "chief_complaint": "x"}), 409
        )
        assert body["error_code"] == "doctor_busy"

    def test_chief_complaint_required(self, doctor_client, patient, doctor, receptionist):
        checkin = checked_in(patient, doctor, receptionist)
        body = fail(doctor_client.post(URL, {"visit": checkin.visit_id}), 400)
        assert body["message"] == "Consultation could not be started"


class TestUpdateDiagnosisNotes:
    @pytest.fixture
    def consultation(self, patient, doctor, receptionist):
        return in_consultation(patient, doctor, receptionist)

    def test_update_vitals(self, doctor_client, consultation):
        data = ok(
            doctor_client.patch(
                f"{URL}{consultation.id}/",
                {"blood_pressure": "130/85", "temperature_c": "37.9", "advice": "Rest"},
            )
        )
        assert data["blood_pressure"] == "130/85" and data["advice"] == "Rest"

    @pytest.mark.parametrize(
        "field,value",
        [
            ("blood_pressure", "high"),
            ("temperature_c", "50"),
            ("spo2", 120),
            ("pulse_rate", 5),
            ("follow_up_date", "2030-01-01"),
        ],
    )
    def test_invalid_vitals(self, doctor_client, consultation, field, value):
        body = fail(doctor_client.patch(f"{URL}{consultation.id}/", {field: value}), 400)
        assert field in body["errors"]

    def test_other_doctor_cannot_update(
        self, other_doctor_client, consultation, other_doctor, receptionist
    ):
        book(consultation.patient, other_doctor, receptionist, start=time(15, 0))
        fail(other_doctor_client.patch(f"{URL}{consultation.id}/", {"advice": "x"}), 403)

    def test_diagnoses_primary_handling(self, doctor_client, consultation):
        first = ok(
            doctor_client.post(f"{URL}{consultation.id}/diagnoses/", {"description": "Migraine"}),
            201,
        )
        assert first["is_primary"] is True
        ok(
            doctor_client.post(
                f"{URL}{consultation.id}/diagnoses/",
                {"code": "g43.9", "description": "Migraine, unspecified", "is_primary": True},
            ),
            201,
        )
        diagnoses = ok(doctor_client.get(f"{URL}{consultation.id}/diagnoses/"))
        assert [d["is_primary"] for d in diagnoses] == [True, False]
        assert diagnoses[0]["code"] == "G43.9"

    def test_invalid_icd_code(self, doctor_client, consultation):
        fail(
            doctor_client.post(
                f"{URL}{consultation.id}/diagnoses/", {"code": "123", "description": "x"}
            ),
            400,
        )

    def test_notes_are_append_only_history(self, doctor_client, nurse_client, consultation):
        ok(doctor_client.post(f"{URL}{consultation.id}/notes/", {"content": "Note one"}), 201)
        ok(
            doctor_client.post(
                f"{URL}{consultation.id}/notes/", {"note_type": "PLAN", "content": "Plan"}
            ),
            201,
        )
        notes = ok(nurse_client.get(f"{URL}{consultation.id}/notes/"))
        assert [n["content"] for n in notes] == ["Note one", "Plan"]
        fail(doctor_client.post(f"{URL}{consultation.id}/notes/", {"content": "   "}), 400)


class TestCompletion:
    def test_requires_diagnosis(self, doctor_client, patient, doctor, receptionist):
        consultation = in_consultation(patient, doctor, receptionist)
        body = fail(doctor_client.post(f"{URL}{consultation.id}/complete/"), 400)
        assert body["error_code"] == "diagnosis_required"

    @pytest.mark.critical
    def test_complete_and_immutability(self, doctor_client, patient, doctor, receptionist):
        consultation = in_consultation(patient, doctor, receptionist)
        add_diagnosis(consultation)
        data = ok(doctor_client.post(f"{URL}{consultation.id}/complete/"))
        assert data["status"] == "COMPLETED" and data["visit_stage"] == "CONSULTATION_COMPLETED"
        fail(doctor_client.patch(f"{URL}{consultation.id}/", {"advice": "late"}), 409)
        fail(doctor_client.post(f"{URL}{consultation.id}/diagnoses/", {"description": "x"}), 409)
        fail(doctor_client.post(f"{URL}{consultation.id}/complete/"), 409)
        note = ok(
            doctor_client.post(
                f"{URL}{consultation.id}/notes/", {"content": "Late result reviewed"}
            ),
            201,
        )
        assert note["note_type"] == "ADDENDUM"

    def test_nurse_cannot_complete(self, nurse_client, patient, doctor, receptionist):
        consultation = in_consultation(patient, doctor, receptionist)
        fail(nurse_client.post(f"{URL}{consultation.id}/complete/"), 403)


class TestHistory:
    def test_history_for_patient(self, doctor_client, nurse_client, patient, doctor, receptionist):
        completed_consultation(patient, doctor, receptionist)
        data = ok(doctor_client.get(f"{URL}history/", {"patient": patient.patient_id}))
        assert len(data) == 1 and data[0]["diagnoses"][0]["description"]
        assert len(ok(nurse_client.get(f"{URL}history/", {"patient": patient.patient_id}))) == 1

    def test_history_requires_patient(self, doctor_client):
        fail(doctor_client.get(f"{URL}history/"), 400)

    def test_patient_sees_own_history(self, patient_client, patient, doctor, receptionist):
        completed_consultation(patient, doctor, receptionist)
        assert len(ok(patient_client.get(f"{URL}history/"))) == 1

    def test_filter_by_status(self, doctor_client, patient, doctor, receptionist):
        in_consultation(patient, doctor, receptionist)
        assert len(ok(doctor_client.get(URL, {"status": "IN_PROGRESS"}))) == 1
        assert ok(doctor_client.get(URL, {"status": "COMPLETED"})) == []

    def test_visit_stage_after_completion_with_lab(self, patient, doctor, receptionist, lab_test):
        consultation, _ = completed_consultation(
            patient, doctor, receptionist, lab_tests=[lab_test]
        )
        assert Visit.objects.get(pk=consultation.visit_id).stage == Visit.Stage.LAB_PENDING
        assert Diagnosis.objects.filter(consultation=consultation).count() == 1
