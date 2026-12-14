"""Valkey caching: doctor availability and authenticated user lookups.

The suite runs on the in-process cache (same Django cache API as Valkey); the behaviour
against a real Valkey server is covered in tests/integration/test_messaging_live.py.
"""

from datetime import time
from unittest import mock

import pytest
from django.core.cache import cache
from rest_framework_simplejwt.tokens import AccessToken

from apps.accounts.authentication import user_cache_key
from apps.accounts.models import DoctorLeave
from apps.appointments import cache as availability_cache
from apps.appointments.models import Appointment
from tests.builders import book
from tests.conftest import auth_client
from tests.constants import TODAY, TOMORROW
from tests.helpers import fail, ok

pytestmark = [pytest.mark.api, pytest.mark.functional]

URL = "/api/v1/appointments/doctor-availability/"
DOCTORS = "/api/v1/accounts/doctors/"


def lookup(client, doctor, on=TOMORROW):
    response = client.get(URL, {"doctor": doctor.id, "date": on.isoformat()})
    return ok(response), response["X-Cache"]


def test_second_lookup_is_served_from_cache(reception_client, doctor):
    first, status1 = lookup(reception_client, doctor)
    second, status2 = lookup(reception_client, doctor)
    assert (status1, status2) == ("MISS", "HIT")
    assert first == second and first["available_slots"] == 32


def test_cache_is_per_doctor_and_per_date(reception_client, doctor, other_doctor):
    lookup(reception_client, doctor)
    assert lookup(reception_client, other_doctor)[1] == "MISS"
    assert lookup(reception_client, doctor, TOMORROW.replace(day=9))[1] == "MISS"


def test_today_is_never_cached(reception_client, doctor):
    # Today's slots close as the clock moves, so they are always computed.
    assert lookup(reception_client, doctor, TODAY)[1] == "MISS"
    assert lookup(reception_client, doctor, TODAY)[1] == "MISS"


def test_cache_disabled_by_setting(reception_client, doctor, settings):
    settings.AVAILABILITY_CACHE_SECONDS = 0
    lookup(reception_client, doctor)
    assert lookup(reception_client, doctor)[1] == "MISS"


def test_booking_invalidates_cached_slots(reception_client, patient, doctor):
    lookup(reception_client, doctor)
    ok(
        reception_client.post(
            "/api/v1/appointments/",
            {
                "patient": patient.patient_id,
                "doctor": doctor.id,
                "appointment_date": TOMORROW.isoformat(),
                "start_time": "10:00",
            },
        ),
        201,
    )
    data, status = lookup(reception_client, doctor)
    assert status == "MISS" and data["available_slots"] == 31
    assert next(s for s in data["slots"] if s["start_time"] == "10:00")["is_available"] is False


def test_cancel_and_reschedule_invalidate(reception_client, patient, doctor, receptionist):
    appointment = book(patient, doctor, receptionist, on=TOMORROW, start=time(10, 0))
    assert lookup(reception_client, doctor)[0]["available_slots"] == 31

    ok(reception_client.patch(f"/api/v1/appointments/{appointment.id}/", {"start_time": "11:00"}))
    data, status = lookup(reception_client, doctor)
    free = {s["start_time"]: s["is_available"] for s in data["slots"]}
    assert status == "MISS" and free["10:00"] is True and free["11:00"] is False

    ok(reception_client.post(f"/api/v1/appointments/{appointment.id}/cancel/", {"reason": "Ill"}))
    data, status = lookup(reception_client, doctor)
    assert status == "MISS" and data["available_slots"] == 32


def test_leave_schedule_and_profile_changes_invalidate(reception_client, admin_client, doctor):
    lookup(reception_client, doctor)
    ok(admin_client.post(f"{DOCTORS}{doctor.id}/leaves/", {"date": TOMORROW.isoformat()}), 201)
    data, status = lookup(reception_client, doctor)
    assert status == "MISS" and "on leave" in data["reason"]

    DoctorLeave.objects.filter(doctor=doctor).delete()
    data, status = lookup(reception_client, doctor)
    assert status == "MISS" and data["available_slots"] == 32

    # Schedule replacement uses bulk_create (no signals): the service invalidates explicitly.
    ok(
        admin_client.put(
            f"{DOCTORS}{doctor.id}/schedules/",
            {"schedules": [{"weekday": 1, "start_time": "09:00", "end_time": "10:00"}]},
        )
    )
    data, status = lookup(reception_client, doctor)
    assert status == "MISS" and data["total_slots"] == 4

    ok(admin_client.patch(f"{DOCTORS}{doctor.id}/", {"is_accepting_appointments": False}))
    data, status = lookup(reception_client, doctor)
    assert status == "MISS" and data["is_available"] is False


def test_deactivating_doctor_account_invalidates(reception_client, admin_client, doctor):
    lookup(reception_client, doctor)
    ok(admin_client.patch(f"/api/v1/accounts/users/{doctor.user.id}/", {"is_active": False}))
    data, status = lookup(reception_client, doctor)
    assert status == "MISS" and data["reason"] == "Doctor is not accepting appointments."


def test_stale_cache_can_never_cause_a_double_booking(
    reception_client, patient, other_patient, doctor, receptionist
):
    lookup(reception_client, doctor)
    stale = cache.get(availability_cache.entry_key(doctor.id, TOMORROW))
    book(patient, doctor, receptionist, on=TOMORROW, start=time(9, 0))
    # Simulate the worst case: a stale entry survives (e.g. written by a slow reader).
    cache.set(availability_cache.entry_key(doctor.id, TOMORROW), stale, 300)
    assert lookup(reception_client, doctor)[1] == "HIT"

    fail(
        reception_client.post(
            "/api/v1/appointments/",
            {
                "patient": other_patient.patient_id,
                "doctor": doctor.id,
                "appointment_date": TOMORROW.isoformat(),
                "start_time": "09:00",
            },
        ),
        409,
    )
    assert Appointment.objects.filter(appointment_date=TOMORROW).count() == 1


def test_invalidate_ignores_missing_doctor():
    availability_cache.invalidate_doctor(None)  # no error, nothing to rotate


# --- authenticated user cache (FRD MAP-08 / urgent access removal) ----------------------
def test_user_lookup_is_cached_after_first_request(receptionist):
    client = auth_client(receptionist)
    assert cache.get(user_cache_key(receptionist.pk)) is None
    ok(client.get("/api/v1/auth/me/"))
    assert cache.get(user_cache_key(receptionist.pk)).pk == receptionist.pk


def test_deactivation_takes_effect_on_the_next_request(admin_client, receptionist):
    client = auth_client(receptionist)
    ok(client.get("/api/v1/patients/"))  # warms the cache
    ok(admin_client.patch(f"/api/v1/accounts/users/{receptionist.id}/", {"is_active": False}))
    fail(client.get("/api/v1/patients/"), 401)


def test_role_change_takes_effect_on_the_next_request(receptionist):
    client = auth_client(receptionist)
    fail(client.get("/api/v1/messaging/outbox/"), 403)
    receptionist.role = receptionist.Role.ADMIN
    receptionist.save(update_fields=["role"])
    ok(client.get("/api/v1/messaging/outbox/"))


def test_deleted_user_is_rejected(receptionist):
    token = str(AccessToken.for_user(receptionist))
    client = auth_client(None)
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    ok(client.get("/api/v1/auth/me/"))
    receptionist.delete()
    fail(client.get("/api/v1/auth/me/"), 401)


def test_user_cache_can_be_disabled(receptionist, settings):
    settings.AUTH_USER_CACHE_SECONDS = 0
    ok(auth_client(receptionist).get("/api/v1/auth/me/"))
    assert cache.get(user_cache_key(receptionist.pk)) is None


def test_revocation_check_bypasses_cache(receptionist):
    from apps.accounts import authentication

    with mock.patch.object(authentication.api_settings, "CHECK_REVOKE_TOKEN", True, create=True):
        ok(auth_client(receptionist).get("/api/v1/auth/me/"))
    assert cache.get(user_cache_key(receptionist.pk)) is None
