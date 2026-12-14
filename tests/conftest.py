import pytest
from freezegun import freeze_time
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.models import User
from tests.constants import FROZEN_NOW
from tests.factories import (
    LabTestFactory,
    MedicineFactory,
    PatientFactory,
    UserFactory,
    create_doctor,
)


@pytest.fixture(autouse=True)
def frozen_clock():
    """Deterministic 'now' (a Monday morning) for every test."""
    with freeze_time(FROZEN_NOW, tick=True) as frozen:
        yield frozen


@pytest.fixture(autouse=True)
def _enable_db(db):
    """All tests in this suite may use the database."""


@pytest.fixture(autouse=True)
def _fresh_cache():
    """No cached availability, user or lockout counter leaks from one test into another."""
    from django.core.cache import cache

    cache.clear()
    yield
    cache.clear()


def auth_client(user: User | None) -> APIClient:
    client = APIClient()
    if user is not None:
        token = RefreshToken.for_user(user).access_token
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return client


@pytest.fixture
def client_for():
    return auth_client


@pytest.fixture
def anon_client():
    return APIClient()


@pytest.fixture
def admin_user():
    return UserFactory(role=User.Role.ADMIN, username="admin1", is_staff=True)


@pytest.fixture
def receptionist():
    return UserFactory(role=User.Role.RECEPTIONIST, username="reception1")


@pytest.fixture
def nurse():
    return UserFactory(role=User.Role.NURSE, username="nurse1")


@pytest.fixture
def lab_tech():
    return UserFactory(role=User.Role.LAB_TECHNICIAN, username="labtech1")


@pytest.fixture
def billing_clerk():
    return UserFactory(role=User.Role.BILLING_CLERK, username="billing1")


@pytest.fixture
def doctor():
    return create_doctor(username="doctor1")


@pytest.fixture
def other_doctor():
    return create_doctor(username="doctor2")


@pytest.fixture
def patient():
    return PatientFactory()


@pytest.fixture
def other_patient():
    return PatientFactory()


@pytest.fixture
def patient_user(patient):
    user = UserFactory(role=User.Role.PATIENT, username="portal1")
    patient.user = user
    patient.save(update_fields=["user"])
    return user


@pytest.fixture
def medicine():
    return MedicineFactory()


@pytest.fixture
def lab_test():
    return LabTestFactory()


@pytest.fixture
def admin_client(admin_user):
    return auth_client(admin_user)


@pytest.fixture
def reception_client(receptionist):
    return auth_client(receptionist)


@pytest.fixture
def nurse_client(nurse):
    return auth_client(nurse)


@pytest.fixture
def doctor_client(doctor):
    return auth_client(doctor.user)


@pytest.fixture
def other_doctor_client(other_doctor):
    return auth_client(other_doctor.user)


@pytest.fixture
def lab_client(lab_tech):
    return auth_client(lab_tech)


@pytest.fixture
def billing_client(billing_clerk):
    return auth_client(billing_clerk)


@pytest.fixture
def patient_client(patient_user):
    return auth_client(patient_user)
