import pytest

from apps.accounts.models import DoctorProfile, User
from tests.conftest import auth_client
from tests.factories import TEST_PASSWORD
from tests.helpers import fail, ok

pytestmark = [pytest.mark.api]

AUTH = "/api/v1/auth/"
USERS = "/api/v1/accounts/users/"
DOCTORS = "/api/v1/accounts/doctors/"
SCHEDULES = [
    {"weekday": 0, "start_time": "09:00", "end_time": "13:00", "slot_minutes": 20},
    {"weekday": 2, "start_time": "14:00", "end_time": "18:00"},
]


class TestLogin:
    @pytest.mark.critical
    def test_login_returns_tokens_and_profile(self, anon_client, receptionist):
        response = anon_client.post(
            f"{AUTH}login/", {"username": receptionist.username, "password": TEST_PASSWORD}
        )
        assert response.json()["message"] == "Login successful"
        data = ok(response)
        assert data["access"] and data["refresh"]
        assert data["user"]["role"] == "RECEPTIONIST"

    def test_wrong_password(self, anon_client, receptionist):
        body = fail(
            anon_client.post(
                f"{AUTH}login/", {"username": receptionist.username, "password": "nope"}
            ),
            401,
        )
        assert "No active account" in body["message"]

    def test_inactive_user_cannot_login(self, anon_client, receptionist):
        receptionist.is_active = False
        receptionist.save()
        fail(
            anon_client.post(
                f"{AUTH}login/", {"username": receptionist.username, "password": TEST_PASSWORD}
            ),
            401,
        )

    def test_refresh_and_logout(self, anon_client, receptionist):
        tokens = ok(
            anon_client.post(
                f"{AUTH}login/", {"username": receptionist.username, "password": TEST_PASSWORD}
            )
        )
        refreshed = ok(anon_client.post(f"{AUTH}refresh/", {"refresh": tokens["refresh"]}))
        assert refreshed["access"]
        client = auth_client(None)
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {refreshed['access']}")
        ok(client.post(f"{AUTH}logout/", {"refresh": refreshed["refresh"]}))
        fail(anon_client.post(f"{AUTH}refresh/", {"refresh": refreshed["refresh"]}), 401)
        # the rotated-out refresh token is blacklisted as well
        fail(anon_client.post(f"{AUTH}refresh/", {"refresh": tokens["refresh"]}), 401)

    def test_cannot_logout_someone_elses_token(self, anon_client, receptionist, nurse_client):
        tokens = ok(
            anon_client.post(
                f"{AUTH}login/", {"username": receptionist.username, "password": TEST_PASSWORD}
            )
        )
        fail(nurse_client.post(f"{AUTH}logout/", {"refresh": tokens["refresh"]}), 400)

    def test_me(self, doctor_client, doctor):
        data = ok(doctor_client.get(f"{AUTH}me/"))
        assert data["role"] == "DOCTOR" and data["doctor_id"] == doctor.id


class TestUserManagement:
    def test_admin_creates_staff_user(self, admin_client):
        data = ok(
            admin_client.post(
                USERS,
                {
                    "username": "nurse.new",
                    "password": TEST_PASSWORD,
                    "first_name": "Nia",
                    "last_name": "Sample",
                    "role": "NURSE",
                },
            ),
            201,
        )
        assert data["role"] == "NURSE"
        assert User.objects.get(username="nurse.new").check_password(TEST_PASSWORD)

    def test_weak_password_rejected(self, admin_client):
        body = fail(
            admin_client.post(
                USERS,
                {
                    "username": "weak",
                    "password": "password",
                    "first_name": "W",
                    "last_name": "P",
                    "role": "NURSE",
                },
            ),
            400,
        )
        assert body["message"] == "User creation failed"

    def test_duplicate_username(self, admin_client, receptionist):
        fail(
            admin_client.post(
                USERS,
                {
                    "username": receptionist.username,
                    "password": TEST_PASSWORD,
                    "first_name": "D",
                    "last_name": "U",
                    "role": "NURSE",
                },
            ),
            409,
        )

    def test_patient_account_requires_patient(self, admin_client):
        fail(
            admin_client.post(
                USERS,
                {
                    "username": "pp",
                    "password": TEST_PASSWORD,
                    "first_name": "P",
                    "last_name": "P",
                    "role": "PATIENT",
                },
            ),
            400,
        )

    def test_patient_account_links_patient(self, admin_client, patient):
        data = ok(
            admin_client.post(
                USERS,
                {
                    "username": "portal.x",
                    "password": TEST_PASSWORD,
                    "first_name": "P",
                    "last_name": "P",
                    "role": "PATIENT",
                    "patient_id": patient.patient_id,
                },
            ),
            201,
        )
        assert data["patient_id"] == patient.patient_id

    def test_doctor_role_must_use_doctor_endpoint(self, admin_client):
        fail(
            admin_client.post(
                USERS,
                {
                    "username": "dd",
                    "password": TEST_PASSWORD,
                    "first_name": "D",
                    "last_name": "D",
                    "role": "DOCTOR",
                },
            ),
            400,
        )

    def test_deactivate_user(self, admin_client, nurse):
        assert (
            ok(admin_client.patch(f"{USERS}{nurse.id}/", {"is_active": False}))["is_active"]
            is False
        )

    def test_non_admin_forbidden(self, reception_client):
        fail(reception_client.get(USERS), 403)


class TestDoctorManagement:
    def _create(self, client, **overrides):
        data = {
            "username": "dr.new",
            "password": TEST_PASSWORD,
            "first_name": "Kenji",
            "last_name": "Sample",
            "specialization": "Cardiology",
            "department": "Cardiology",
            "license_number": "LIC-NEW-1",
            "consultation_fee": "800.00",
            "schedules": SCHEDULES,
        }
        data.update(overrides)
        return client.post(DOCTORS, data)

    def test_create_doctor_with_schedule(self, admin_client):
        data = ok(self._create(admin_client), 201)
        assert data["doctor_code"].startswith("DOC-") and len(data["schedules"]) == 2
        assert data["schedules"][0]["weekday_name"] == "Monday"

    def test_duplicate_weekday(self, admin_client):
        fail(self._create(admin_client, schedules=[SCHEDULES[0], SCHEDULES[0]]), 400)

    def test_end_before_start(self, admin_client):
        fail(
            self._create(
                admin_client, schedules=[{"weekday": 1, "start_time": "12:00", "end_time": "09:00"}]
            ),
            400,
        )
        assert not DoctorProfile.objects.exists()  # atomic: no orphan user/profile
        assert not User.objects.filter(username="dr.new").exists()

    def test_duplicate_license(self, admin_client, doctor):
        fail(self._create(admin_client, license_number=doctor.license_number), 409)

    def test_replace_schedule_and_leave(self, admin_client, doctor):
        data = ok(admin_client.put(f"{DOCTORS}{doctor.id}/schedules/", {"schedules": SCHEDULES}))
        assert [s["weekday"] for s in data["schedules"]] == [0, 2]
        ok(
            admin_client.post(
                f"{DOCTORS}{doctor.id}/leaves/", {"date": "2030-02-01", "reason": "Leave"}
            ),
            201,
        )
        fail(admin_client.post(f"{DOCTORS}{doctor.id}/leaves/", {"date": "2030-02-01"}), 409)
        assert len(ok(admin_client.get(f"{DOCTORS}{doctor.id}/leaves/"))) == 1

    def test_update_fee(self, admin_client, doctor):
        assert (
            ok(admin_client.patch(f"{DOCTORS}{doctor.id}/", {"consultation_fee": "650.00"}))[
                "consultation_fee"
            ]
            == "650.00"
        )

    def test_everyone_can_list_doctors(self, patient_client, doctor):
        assert ok(patient_client.get(DOCTORS))[0]["id"] == doctor.id

    def test_only_admin_creates_doctors(self, reception_client):
        fail(self._create(reception_client), 403)
