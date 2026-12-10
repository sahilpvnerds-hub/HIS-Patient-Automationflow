"""Role-based access control matrix: who may call which endpoint."""

import pytest

from apps.accounts.models import User
from tests.conftest import auth_client
from tests.factories import UserFactory

pytestmark = [pytest.mark.security]

R = User.Role

# (method, url, roles that must be denied with 403)
MATRIX = [
    (
        "post",
        "/api/v1/patients/",
        [R.DOCTOR, R.NURSE, R.LAB_TECHNICIAN, R.BILLING_CLERK, R.PATIENT],
    ),
    ("get", "/api/v1/patients/", [R.LAB_TECHNICIAN]),
    ("post", "/api/v1/appointments/", [R.DOCTOR, R.NURSE, R.LAB_TECHNICIAN, R.BILLING_CLERK]),
    ("post", "/api/v1/checkins/", [R.DOCTOR, R.LAB_TECHNICIAN, R.BILLING_CLERK, R.PATIENT]),
    (
        "post",
        "/api/v1/consultations/",
        [R.ADMIN, R.RECEPTIONIST, R.NURSE, R.LAB_TECHNICIAN, R.BILLING_CLERK, R.PATIENT],
    ),
    ("get", "/api/v1/consultations/", [R.RECEPTIONIST, R.LAB_TECHNICIAN, R.BILLING_CLERK]),
    (
        "post",
        "/api/v1/prescriptions/",
        [R.ADMIN, R.RECEPTIONIST, R.NURSE, R.LAB_TECHNICIAN, R.BILLING_CLERK, R.PATIENT],
    ),
    (
        "post",
        "/api/v1/prescriptions/medicines/",
        [R.RECEPTIONIST, R.DOCTOR, R.NURSE, R.LAB_TECHNICIAN, R.BILLING_CLERK, R.PATIENT],
    ),
    (
        "post",
        "/api/v1/laboratory/requests/",
        [R.ADMIN, R.RECEPTIONIST, R.NURSE, R.LAB_TECHNICIAN, R.BILLING_CLERK, R.PATIENT],
    ),
    ("get", "/api/v1/laboratory/requests/", [R.RECEPTIONIST]),
    (
        "post",
        "/api/v1/billing/invoices/",
        [R.RECEPTIONIST, R.DOCTOR, R.NURSE, R.LAB_TECHNICIAN, R.PATIENT],
    ),
    (
        "post",
        "/api/v1/billing/payments/",
        [R.RECEPTIONIST, R.DOCTOR, R.NURSE, R.LAB_TECHNICIAN, R.PATIENT],
    ),
    ("get", "/api/v1/billing/payments/", [R.RECEPTIONIST, R.DOCTOR, R.NURSE, R.LAB_TECHNICIAN]),
    ("post", "/api/v1/discharges/", [R.LAB_TECHNICIAN, R.BILLING_CLERK, R.PATIENT]),
    (
        "get",
        "/api/v1/accounts/users/",
        [R.RECEPTIONIST, R.DOCTOR, R.NURSE, R.LAB_TECHNICIAN, R.BILLING_CLERK, R.PATIENT],
    ),
    (
        "get",
        "/api/v1/qa/summary/",
        [R.RECEPTIONIST, R.DOCTOR, R.NURSE, R.LAB_TECHNICIAN, R.BILLING_CLERK, R.PATIENT],
    ),
    ("get", "/api/v1/notifications/email-logs/", [R.RECEPTIONIST, R.DOCTOR, R.PATIENT]),
    ("post", "/api/v1/notifications/test-email/", [R.RECEPTIONIST, R.DOCTOR, R.PATIENT]),
    ("get", "/api/v1/workflow/activities/", [R.LAB_TECHNICIAN]),
]
CASES = [(method, url, role) for method, url, roles in MATRIX for role in roles]


@pytest.mark.parametrize("method,url,role", CASES, ids=[f"{m}-{u}-{r}" for m, u, r in CASES])
def test_forbidden_roles_receive_403(method, url, role):
    client = auth_client(UserFactory(role=role))
    response = getattr(client, method)(url, {})
    body = response.json()
    assert response.status_code == 403, body
    assert body["success"] is False and body["error_code"] == "permission_denied"


@pytest.mark.parametrize(
    "role,url",
    [
        (R.RECEPTIONIST, "/api/v1/patients/"),
        (R.NURSE, "/api/v1/consultations/"),
        (R.LAB_TECHNICIAN, "/api/v1/laboratory/requests/"),
        (R.BILLING_CLERK, "/api/v1/billing/invoices/"),
        (R.ADMIN, "/api/v1/qa/summary/"),
        (R.PATIENT, "/api/v1/appointments/"),
    ],
)
def test_permitted_roles_have_access(role, url):
    assert auth_client(UserFactory(role=role)).get(url).status_code == 200
