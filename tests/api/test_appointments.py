from datetime import time

import pytest

from apps.accounts.models import DoctorLeave
from apps.appointments.models import Appointment
from apps.workflow.models import Visit
from tests.builders import book, checked_in
from tests.constants import SUNDAY, TOMORROW
from tests.factories import PatientFactory
from tests.helpers import fail, ok

pytestmark = [pytest.mark.api, pytest.mark.functional]

URL = "/api/v1/appointments/"


def booking(patient_obj, doctor_obj, **overrides):
    data = {
        "patient": patient_obj.patient_id,
        "doctor": doctor_obj.id,
        "appointment_date": "2030-01-07",
        "start_time": "09:00",
        "reason": "Routine check-up",
    }
    data.update(overrides)
    return data


class TestCreateAppointment:
    @pytest.mark.critical
    def test_valid_booking_creates_visit(self, reception_client, patient, doctor):
        response = reception_client.post(URL, booking(patient, doctor))
        assert response.json()["message"] == "Appointment booked successfully"
        data = ok(response, 201)
        assert data["appointment_number"].startswith("APT-")
        assert data["end_time"] == "09:15:00" and data["status"] == "SCHEDULED"
        assert Visit.objects.get(pk=data["visit_id"]).stage == Visit.Stage.SCHEDULED

    def test_past_date_rejected(self, reception_client, patient, doctor):
        body = fail(
            reception_client.post(URL, booking(patient, doctor, appointment_date="2030-01-06")), 400
        )
        assert body["error_code"] == "invalid_appointment_date"

    def test_past_time_today_rejected(
        self, client_for, receptionist, patient, doctor, frozen_clock
    ):
        frozen_clock.move_to("2030-01-07 10:00:00")
        client = client_for(receptionist)  # token issued after the clock moved
        body = fail(client.post(URL, booking(patient, doctor, start_time="09:30")), 400)
        assert body["error_code"] == "invalid_appointment_date"

    def test_too_far_in_future_rejected(self, reception_client, patient, doctor):
        body = fail(
            reception_client.post(URL, booking(patient, doctor, appointment_date="2030-06-03")), 400
        )
        assert "appointment_date" in body["errors"]

    def test_invalid_date_format_rejected(self, reception_client, patient, doctor):
        fail(
            reception_client.post(URL, booking(patient, doctor, appointment_date="07/01/2030")), 400
        )

    def test_doctor_not_working_that_day(self, reception_client, patient, doctor):
        body = fail(
            reception_client.post(
                URL, booking(patient, doctor, appointment_date=SUNDAY.isoformat())
            ),
            400,
        )
        assert body["error_code"] == "doctor_unavailable"

    def test_doctor_on_leave(self, reception_client, patient, doctor):
        DoctorLeave.objects.create(doctor=doctor, date=TOMORROW, reason="Conference")
        body = fail(
            reception_client.post(
                URL, booking(patient, doctor, appointment_date=TOMORROW.isoformat())
            ),
            400,
        )
        assert "leave" in body["message"]

    def test_doctor_not_accepting(self, reception_client, patient, doctor):
        doctor.is_accepting_appointments = False
        doctor.save()
        assert fail(reception_client.post(URL, booking(patient, doctor)), 400)["error_code"] == (
            "doctor_unavailable"
        )

    @pytest.mark.parametrize("start", ["09:07", "08:45", "17:00", "16:59"])
    def test_time_outside_slots_rejected(self, reception_client, patient, doctor, start):
        body = fail(reception_client.post(URL, booking(patient, doctor, start_time=start)), 400)
        assert body["error_code"] == "invalid_slot"

    @pytest.mark.critical
    def test_duplicate_appointment(self, reception_client, patient, other_patient, doctor):
        ok(reception_client.post(URL, booking(patient, doctor)), 201)
        body = fail(reception_client.post(URL, booking(other_patient, doctor)), 409)
        assert body["error_code"] == "slot_unavailable"
        assert Appointment.objects.filter(doctor=doctor).count() == 1

    def test_patient_double_booked_with_other_doctor(
        self, reception_client, patient, doctor, other_doctor
    ):
        ok(reception_client.post(URL, booking(patient, doctor)), 201)
        body = fail(reception_client.post(URL, booking(patient, other_doctor)), 409)
        assert body["error_code"] == "duplicate_appointment"

    def test_patient_cannot_book_same_doctor_twice_same_day(
        self, reception_client, patient, doctor
    ):
        ok(reception_client.post(URL, booking(patient, doctor)), 201)
        fail(reception_client.post(URL, booking(patient, doctor, start_time="11:00")), 409)

    def test_unknown_patient_and_doctor(self, reception_client, patient, doctor):
        body = fail(
            reception_client.post(URL, booking(patient, doctor, patient="PAT-0", doctor=99999)), 400
        )
        assert {"patient", "doctor"} <= set(body["errors"])

    def test_patient_can_self_book(self, patient_client, patient, doctor):
        ok(patient_client.post(URL, booking(patient, doctor)), 201)

    def test_patient_cannot_book_for_someone_else(
        self, patient_client, patient_user, other_patient, doctor
    ):
        fail(patient_client.post(URL, booking(other_patient, doctor)), 404)


class TestUpdateAndCancel:
    def test_reschedule(self, reception_client, patient, doctor, receptionist):
        appointment = book(patient, doctor, receptionist)
        data = ok(
            reception_client.patch(
                f"{URL}{appointment.id}/", {"start_time": "10:30", "reason": "Moved"}
            )
        )
        assert data["start_time"] == "10:30:00" and data["end_time"] == "10:45:00"
        assert data["reason"] == "Moved"

    def test_reschedule_into_booked_slot(
        self, reception_client, patient, other_patient, doctor, receptionist
    ):
        book(other_patient, doctor, receptionist, start=time(10, 0))
        appointment = book(patient, doctor, receptionist)
        fail(reception_client.patch(f"{URL}{appointment.id}/", {"start_time": "10:00"}), 409)

    def test_reschedule_requires_fields(self, reception_client, patient, doctor, receptionist):
        appointment = book(patient, doctor, receptionist)
        fail(reception_client.patch(f"{URL}{appointment.id}/", {}), 400)

    def test_cannot_update_after_check_in(self, reception_client, patient, doctor, receptionist):
        checkin = checked_in(patient, doctor, receptionist)
        body = fail(
            reception_client.patch(f"{URL}{checkin.appointment_id}/", {"start_time": "11:00"}), 409
        )
        assert body["error_code"] == "invalid_transition"

    @pytest.mark.critical
    def test_cancel(self, reception_client, patient, doctor, receptionist):
        appointment = book(patient, doctor, receptionist)
        data = ok(reception_client.post(f"{URL}{appointment.id}/cancel/", {"reason": "Unwell"}))
        assert data["status"] == "CANCELLED" and data["visit_stage"] == "CANCELLED"
        assert data["cancellation_reason"] == "Unwell"

    def test_cancel_requires_reason(self, reception_client, patient, doctor, receptionist):
        appointment = book(patient, doctor, receptionist)
        fail(reception_client.post(f"{URL}{appointment.id}/cancel/", {}), 400)

    def test_cancel_twice_conflicts(self, reception_client, patient, doctor, receptionist):
        appointment = book(patient, doctor, receptionist)
        ok(reception_client.post(f"{URL}{appointment.id}/cancel/", {"reason": "x"}))
        fail(reception_client.post(f"{URL}{appointment.id}/cancel/", {"reason": "x"}), 409)

    def test_cannot_cancel_after_check_in(self, reception_client, patient, doctor, receptionist):
        checkin = checked_in(patient, doctor, receptionist)
        fail(reception_client.post(f"{URL}{checkin.appointment_id}/cancel/", {"reason": "x"}), 409)


class TestListAvailabilityHistory:
    def test_list_filters(
        self, reception_client, patient, other_patient, doctor, other_doctor, receptionist
    ):
        book(patient, doctor, receptionist)
        book(other_patient, other_doctor, receptionist)
        data = ok(
            reception_client.get(URL, {"doctor": doctor.id, "appointment_date": "2030-01-07"})
        )
        assert len(data) == 1 and data[0]["patient"]["patient_id"] == patient.patient_id
        assert len(ok(reception_client.get(URL, {"patient": other_patient.patient_id}))) == 1

    def test_doctor_sees_only_own_appointments(
        self, doctor_client, patient, other_patient, doctor, other_doctor, receptionist
    ):
        book(patient, doctor, receptionist)
        book(other_patient, other_doctor, receptionist)
        data = ok(doctor_client.get(URL))
        assert [a["doctor"]["id"] for a in data] == [doctor.id]

    def test_doctor_availability(self, reception_client, patient, doctor, receptionist):
        book(patient, doctor, receptionist, start=time(9, 15))
        data = ok(
            reception_client.get(
                f"{URL}doctor-availability/", {"doctor": doctor.id, "date": "2030-01-07"}
            )
        )
        assert data["total_slots"] == 32 and data["available_slots"] == 31
        slot = next(s for s in data["slots"] if s["start_time"] == "09:15")
        assert slot["is_available"] is False

    def test_availability_on_non_working_day(self, reception_client, doctor):
        data = ok(
            reception_client.get(
                f"{URL}doctor-availability/", {"doctor": doctor.id, "date": SUNDAY.isoformat()}
            )
        )
        assert data["is_available"] is False and data["slots"] == []
        assert "Sunday" in data["reason"]

    def test_availability_requires_params(self, reception_client):
        body = fail(reception_client.get(f"{URL}doctor-availability/"), 400)
        assert {"doctor", "date"} <= set(body["errors"])

    def test_history_includes_cancelled(self, reception_client, patient, doctor, receptionist):
        first = book(patient, doctor, receptionist)
        ok(reception_client.post(f"{URL}{first.id}/cancel/", {"reason": "x"}))
        book(patient, doctor, receptionist, on=TOMORROW)
        data = ok(reception_client.get(f"{URL}history/", {"patient": patient.patient_id}))
        assert {a["status"] for a in data} == {"CANCELLED", "SCHEDULED"}

    def test_history_requires_patient(self, reception_client):
        fail(reception_client.get(f"{URL}history/"), 400)

    def test_patient_history_is_own(
        self, patient_client, patient, other_patient, doctor, receptionist
    ):
        book(patient, doctor, receptionist)
        book(PatientFactory(), doctor, receptionist, start=time(10, 0))
        data = ok(patient_client.get(f"{URL}history/"))
        assert [a["patient"]["patient_id"] for a in data] == [patient.patient_id]
