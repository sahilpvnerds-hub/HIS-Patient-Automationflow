"""Capacity limits: what happens when every slot is taken (the "10 beds, 10 patients" case).

A doctor's day is a fixed pool of slots, exactly like a ward's beds. When the pool is full the
next request must be refused with a clear 409 - never over-allocated - and a cancellation must
free exactly one place. The concurrent version of this test is in
tests/integration/test_database_integrity.py.
"""

from datetime import time, timedelta

import pytest

from apps.accounts.models import DoctorLeave
from apps.appointments.models import Appointment
from apps.workflow.models import Visit
from tests.constants import TOMORROW
from tests.factories import PatientFactory, create_doctor
from tests.helpers import fail, ok

pytestmark = [pytest.mark.api, pytest.mark.functional, pytest.mark.boundary]

URL = "/api/v1/appointments/"
DAY = TOMORROW.isoformat()
# 09:00-11:30 with 15-minute slots = exactly 10 places.
SLOTS = [f"{9 + m // 60:02d}:{m % 60:02d}" for m in range(0, 150, 15)]


@pytest.fixture
def ten_slot_doctor():
    return create_doctor(start=time(9, 0), end=time(11, 30))


@pytest.fixture
def patients():
    return [PatientFactory() for _ in range(12)]


def book(client, patient, doctor, start, day=DAY):
    return client.post(
        URL,
        {
            "patient": patient.patient_id,
            "doctor": doctor.id,
            "appointment_date": day,
            "start_time": start,
        },
    )


def availability(client, doctor, day=DAY):
    return ok(client.get(f"{URL}doctor-availability/", {"doctor": doctor.id, "date": day}))


@pytest.fixture
def full_day(reception_client, ten_slot_doctor, patients):
    """All 10 places taken by the first 10 patients."""
    for patient, start in zip(patients[:10], SLOTS, strict=True):
        ok(book(reception_client, patient, ten_slot_doctor, start), 201)
    return ten_slot_doctor


class TestAppointmentCapacityFull:
    def test_capacity_is_exactly_ten(self, reception_client, ten_slot_doctor):
        data = availability(reception_client, ten_slot_doctor)
        assert len(SLOTS) == 10
        assert data["total_slots"] == data["available_slots"] == 10

    @pytest.mark.critical
    def test_ten_patients_fill_all_ten_places(self, reception_client, full_day):
        data = availability(reception_client, full_day)
        assert data["total_slots"] == 10 and data["available_slots"] == 0
        assert data["is_available"] is False
        assert data["reason"] == "No free slots on this date."
        assert Appointment.objects.filter(doctor=full_day).count() == 10

    @pytest.mark.critical
    @pytest.mark.parametrize("start", SLOTS)
    def test_eleventh_patient_is_refused_for_every_slot(
        self, reception_client, full_day, patients, start
    ):
        body = fail(book(reception_client, patients[10], full_day, start), 409)
        assert body["error_code"] == "slot_unavailable"
        assert Appointment.objects.filter(doctor=full_day).count() == 10
        assert Visit.objects.filter(patient=patients[10]).count() == 0

    @pytest.mark.parametrize("start", ["08:45", "11:30", "11:45"])
    def test_cannot_overflow_by_booking_outside_the_schedule(
        self, reception_client, full_day, patients, start
    ):
        body = fail(book(reception_client, patients[10], full_day, start), 400)
        assert body["error_code"] == "invalid_slot"

    @pytest.mark.critical
    def test_cancellation_frees_exactly_one_place(self, reception_client, full_day, patients):
        freed = Appointment.objects.get(doctor=full_day, start_time=time(9, 45))
        ok(reception_client.post(f"{URL}{freed.id}/cancel/", {"reason": "Patient travelling"}))

        data = availability(reception_client, full_day)
        assert data["available_slots"] == 1
        assert [s["start_time"] for s in data["slots"] if s["is_available"]] == ["09:45"]

        ok(book(reception_client, patients[10], full_day, "09:45"), 201)
        assert availability(reception_client, full_day)["available_slots"] == 0
        body = fail(book(reception_client, patients[11], full_day, "09:45"), 409)
        assert body["error_code"] == "slot_unavailable"

    def test_full_day_does_not_block_the_next_day(self, reception_client, full_day, patients):
        next_day = (TOMORROW + timedelta(days=1)).isoformat()
        ok(book(reception_client, patients[10], full_day, "09:00", day=next_day), 201)

    def test_full_doctor_does_not_block_another_doctor(
        self, reception_client, full_day, patients, other_doctor
    ):
        ok(book(reception_client, patients[10], other_doctor, "09:00"), 201)


class TestAppointmentCapacityEdges:
    def test_zero_capacity_day_refuses_booking(self, reception_client, ten_slot_doctor, patients):
        DoctorLeave.objects.create(doctor=ten_slot_doctor, date=TOMORROW, reason="Training")
        data = availability(reception_client, ten_slot_doctor)
        assert data["total_slots"] == 0 and data["is_available"] is False
        body = fail(book(reception_client, patients[0], ten_slot_doctor, "09:00"), 400)
        assert body["error_code"] == "doctor_unavailable"

    def test_single_place_capacity(self, reception_client, patients):
        doctor = create_doctor(start=time(9, 0), end=time(9, 15))
        assert availability(reception_client, doctor)["total_slots"] == 1
        ok(book(reception_client, patients[0], doctor, "09:00"), 201)
        fail(book(reception_client, patients[1], doctor, "09:00"), 409)

    def test_cancelled_appointments_do_not_count_against_capacity(
        self, reception_client, ten_slot_doctor, patients
    ):
        first = ok(book(reception_client, patients[0], ten_slot_doctor, "09:00"), 201)
        ok(reception_client.post(f"{URL}{first['id']}/cancel/", {"reason": "Rescheduling"}))
        assert availability(reception_client, ten_slot_doctor)["available_slots"] == 10
