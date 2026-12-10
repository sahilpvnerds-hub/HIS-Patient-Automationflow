from datetime import time

import pytest

from apps.appointments.models import Appointment
from apps.checkins.models import CheckIn
from apps.patients.models import Patient
from apps.workflow.models import Visit
from tests.builders import book, checked_in, completed_consultation
from tests.constants import TOMORROW
from tests.factories import PatientFactory
from tests.helpers import fail, ok

pytestmark = [pytest.mark.api, pytest.mark.functional]

URL = "/api/v1/checkins/"


class TestCheckIn:
    @pytest.mark.critical
    def test_check_in_generates_token(self, reception_client, patient, doctor, receptionist):
        appointment = book(patient, doctor, receptionist)
        response = reception_client.post(URL, {"appointment": appointment.id})
        data = ok(response, 201)
        assert data["token_number"] == f"TKN-20300107-{doctor.doctor_code}-001"
        assert data["queue_number"] == 1 and data["status"] == "WAITING"
        assert "Queue token" in response.json()["message"]
        appointment.refresh_from_db()
        assert appointment.status == Appointment.Status.CHECKED_IN
        assert Visit.objects.get(appointment=appointment).stage == Visit.Stage.CHECKED_IN

    @pytest.mark.critical
    def test_duplicate_check_in_rejected(self, reception_client, patient, doctor, receptionist):
        appointment = book(patient, doctor, receptionist)
        ok(reception_client.post(URL, {"appointment": appointment.id}), 201)
        body = fail(reception_client.post(URL, {"appointment": appointment.id}), 409)
        assert body["error_code"] == "duplicate_checkin"
        assert CheckIn.objects.count() == 1

    def test_only_on_appointment_date(self, reception_client, patient, doctor, receptionist):
        appointment = book(patient, doctor, receptionist, on=TOMORROW)
        body = fail(reception_client.post(URL, {"appointment": appointment.id}), 400)
        assert body["error_code"] == "invalid_checkin_date"

    def test_only_registered_active_patients(self, reception_client, patient, doctor, receptionist):
        appointment = book(patient, doctor, receptionist)
        Patient.objects.filter(pk=patient.pk).update(status=Patient.Status.INACTIVE)
        body = fail(reception_client.post(URL, {"appointment": appointment.id}), 400)
        assert body["error_code"] == "patient_not_active"

    def test_unknown_appointment(self, reception_client):
        fail(reception_client.post(URL, {"appointment": 424242}), 400)

    def test_tokens_are_unique_and_sequential(self, reception_client, doctor, receptionist):
        ids = []
        for hour in (9, 10, 11):
            appointment = book(PatientFactory(), doctor, receptionist, start=time(hour, 0))
            ids.append(ok(reception_client.post(URL, {"appointment": appointment.id}), 201))
        assert [c["queue_number"] for c in ids] == [1, 2, 3]
        assert len({c["token_number"] for c in ids}) == 3
        assert ok(reception_client.get(f"{URL}{ids[2]['id']}/token/"))["patients_ahead"] == 2

    def test_queue_numbers_are_per_doctor(self, doctor, other_doctor, receptionist):
        first = checked_in(PatientFactory(), doctor, receptionist)
        second = checked_in(PatientFactory(), other_doctor, receptionist)
        assert first.queue_number == second.queue_number == 1


class TestQueueManagement:
    def _three_waiting(self, doctor, receptionist):
        return [
            checked_in(PatientFactory(), doctor, receptionist, start=time(9 + i, 0))
            for i in range(3)
        ]

    def test_status_endpoint(self, reception_client, doctor, receptionist):
        checkins = self._three_waiting(doctor, receptionist)
        data = ok(reception_client.get(f"{URL}{checkins[1].id}/status/"))
        assert data == {
            **data,
            "status": "WAITING",
            "patients_ahead": 1,
            "visit_stage": "CHECKED_IN",
        }

    def test_queue_summary(self, reception_client, doctor, receptionist):
        self._three_waiting(doctor, receptionist)
        data = ok(reception_client.get(f"{URL}queue/", {"doctor": doctor.id}))
        assert data["summary"] == {"WAITING": 3, "IN_PROGRESS": 0, "COMPLETED": 0}
        assert [e["queue_number"] for e in data["entries"]] == [1, 2, 3]

    def test_waiting_list_ordered(self, nurse_client, doctor, receptionist):
        self._three_waiting(doctor, receptionist)
        data = ok(nurse_client.get(f"{URL}waiting/", {"doctor": doctor.id}))
        assert [e["queue_number"] for e in data] == [1, 2, 3]

    def test_queue_requires_doctor_for_front_desk(self, reception_client):
        fail(reception_client.get(f"{URL}queue/"), 400)

    def test_doctor_sees_own_queue_without_param(self, doctor_client, doctor, receptionist):
        self._three_waiting(doctor, receptionist)
        assert len(ok(doctor_client.get(f"{URL}waiting/"))) == 3

    def test_doctor_cannot_manage_other_queue(self, doctor_client, other_doctor):
        fail(doctor_client.get(f"{URL}queue/", {"doctor": other_doctor.id}), 403)

    def test_call_next_and_busy_doctor(self, doctor_client, doctor, receptionist):
        checkins = self._three_waiting(doctor, receptionist)
        called = ok(doctor_client.post(f"{URL}queue/call-next/", {}))
        assert called["id"] == checkins[0].id and called["status"] == "IN_PROGRESS"
        body = fail(doctor_client.post(f"{URL}queue/call-next/", {}), 409)
        assert body["error_code"] == "doctor_busy"

    def test_call_next_empty_queue(self, reception_client, doctor):
        fail(reception_client.post(f"{URL}queue/call-next/", {"doctor": doctor.id}), 404)

    def test_call_specific_patient_only_when_waiting(self, nurse_client, doctor, receptionist):
        checkin = checked_in(PatientFactory(), doctor, receptionist)
        ok(nurse_client.post(f"{URL}{checkin.id}/call/"))
        fail(nurse_client.post(f"{URL}{checkin.id}/call/"), 409)

    def test_consultation_completion_completes_queue_entry(self, patient, doctor, receptionist):
        consultation, _ = completed_consultation(patient, doctor, receptionist)
        checkin = CheckIn.objects.get(visit=consultation.visit)
        assert checkin.status == CheckIn.Status.COMPLETED and checkin.completed_at
        assert checkin.appointment.status == Appointment.Status.COMPLETED

    def test_list_filters(self, reception_client, doctor, other_doctor, receptionist):
        checked_in(PatientFactory(), doctor, receptionist)
        checked_in(PatientFactory(), other_doctor, receptionist)
        assert len(ok(reception_client.get(URL, {"doctor": doctor.id, "status": "WAITING"}))) == 1
