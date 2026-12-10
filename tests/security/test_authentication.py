from datetime import timedelta

import pytest
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from tests.helpers import fail

pytestmark = [pytest.mark.security, pytest.mark.critical]

PROTECTED_ENDPOINTS = [
    ("get", "/api/v1/patients/"),
    ("post", "/api/v1/patients/"),
    ("get", "/api/v1/appointments/"),
    ("get", "/api/v1/checkins/"),
    ("get", "/api/v1/consultations/"),
    ("get", "/api/v1/prescriptions/"),
    ("get", "/api/v1/laboratory/requests/"),
    ("get", "/api/v1/billing/invoices/"),
    ("post", "/api/v1/billing/payments/"),
    ("get", "/api/v1/discharges/"),
    ("get", "/api/v1/workflow/visits/"),
    ("get", "/api/v1/qa/summary/"),
    ("get", "/api/v1/notifications/email-logs/"),
    ("get", "/api/v1/auth/me/"),
]


@pytest.mark.parametrize("method,url", PROTECTED_ENDPOINTS)
def test_unauthenticated_access_is_rejected(anon_client, method, url):
    body = fail(getattr(anon_client, method)(url), 401)
    assert body["error_code"] == "not_authenticated"


@pytest.mark.parametrize(
    "header",
    [
        "Bearer not-a-jwt",
        "Bearer eyJhbGciOiJIUzI1NiJ9.eyJ1c2VyX2lkIjoxfQ.invalidsignature",
        "Token abc",
        "Bearer ",
    ],
)
def test_invalid_tokens_are_rejected(header):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=header)
    assert client.get("/api/v1/patients/").status_code == 401


def test_tampered_token_is_rejected(receptionist):
    token = str(AccessToken.for_user(receptionist))
    header, payload, signature = token.split(".")
    tampered = ".".join([header, payload, signature[::-1]])
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {tampered}")
    fail(client.get("/api/v1/patients/"), 401)


def test_token_signed_with_other_key_is_rejected(receptionist):
    import jwt

    forged = jwt.encode(
        {"token_type": "access", "user_id": str(receptionist.pk), "exp": 4102444800, "jti": "x"},
        "attacker-controlled-secret-key-of-32+bytes",
        algorithm="HS256",
    )
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {forged}")
    fail(client.get("/api/v1/patients/"), 401)


def test_unsigned_alg_none_token_is_rejected(receptionist):
    import base64
    import json

    def b64(data):
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()

    header = b64({"alg": "none", "typ": "JWT"})
    payload = b64({"token_type": "access", "user_id": str(receptionist.pk)})
    token = f"{header}.{payload}."
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    fail(client.get("/api/v1/patients/"), 401)


def test_expired_token_is_rejected(receptionist, frozen_clock):
    token = str(AccessToken.for_user(receptionist))
    frozen_clock.tick(timedelta(minutes=31))
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    body = fail(client.get("/api/v1/patients/"), 401)
    assert body["error_code"] == "token_not_valid"


def test_refresh_token_cannot_be_used_as_access_token(receptionist):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(receptionist)}")
    fail(client.get("/api/v1/patients/"), 401)


def test_deactivated_user_token_is_rejected(receptionist):
    token = str(AccessToken.for_user(receptionist))
    receptionist.is_active = False
    receptionist.save()
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    fail(client.get("/api/v1/patients/"), 401)


def test_login_is_rate_limited(anon_client, receptionist, settings):
    from django.core.cache import cache

    from apps.common.throttling import LoginThrottle

    cache.clear()
    original = LoginThrottle.THROTTLE_RATES
    LoginThrottle.THROTTLE_RATES = {**original, "login": "3/min"}
    try:
        codes = [
            anon_client.post(
                "/api/v1/auth/login/", {"username": receptionist.username, "password": "bad"}
            ).status_code
            for _ in range(4)
        ]
    finally:
        LoginThrottle.THROTTLE_RATES = original
        cache.clear()
    assert codes == [401, 401, 401, 429]
