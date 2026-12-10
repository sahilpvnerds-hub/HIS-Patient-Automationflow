import pytest

from apps.patients.models import Patient
from tests.helpers import fail, ok

pytestmark = [pytest.mark.security]


@pytest.mark.parametrize(
    "term",
    [
        "' OR '1'='1",
        "'; DROP TABLE patients_patient; --",
        '" OR 1=1 --',
        "%' UNION SELECT password FROM accounts_user --",
    ],
)
def test_sql_injection_in_search_is_harmless(reception_client, patient, term):
    response = reception_client.get("/api/v1/patients/search/", {"q": term})
    assert response.status_code == 200 and response.json()["data"] == []
    response = reception_client.get("/api/v1/patients/", {"search": term})
    assert response.status_code == 200 and response.json()["data"] == []
    assert Patient.objects.filter(pk=patient.pk).exists()


@pytest.mark.parametrize("value", ["<script>alert(1)</script>", "Robert'); --", "A" * 101, "   "])
def test_malicious_names_rejected(reception_client, value):
    response = reception_client.post(
        "/api/v1/patients/",
        {
            "first_name": value,
            "last_name": "Safe",
            "date_of_birth": "1990-01-01",
            "gender": "MALE",
            "mobile": "9123456789",
        },
    )
    fail(response, 400)


def test_malformed_json_returns_structured_400(reception_client):
    response = reception_client.generic(
        "POST", "/api/v1/patients/", "{not json", content_type="application/json"
    )
    body = fail(response, 400)
    assert body["error_code"] == "parse_error"


def test_unsupported_media_type(reception_client):
    response = reception_client.generic(
        "POST", "/api/v1/patients/", "<x/>", content_type="application/xml"
    )
    fail(response, 415)


def test_method_not_allowed_is_enveloped(reception_client, patient):
    body = fail(reception_client.delete(f"/api/v1/patients/{patient.patient_id}/"), 405)
    assert body["error_code"] == "method_not_allowed"


def test_non_numeric_ids_return_404_not_500(reception_client):
    fail(reception_client.get("/api/v1/appointments/abc/"), 404)
    fail(reception_client.get("/api/v1/patients/1;DROP/"), 404)


def test_page_size_is_capped(reception_client):
    body = reception_client.get("/api/v1/patients/", {"page_size": 100000}).json()
    assert body["pagination"]["page_size"] == 100


def test_responses_do_not_leak_internal_fields(reception_client, patient):
    data = ok(reception_client.get(f"/api/v1/patients/{patient.patient_id}/"))
    assert "user" not in data and "registered_by" not in data


def test_security_headers_present(reception_client):
    response = reception_client.get("/api/v1/patients/")
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["X-Frame-Options"] == "DENY"
    assert response["X-Request-ID"]


def test_unhandled_errors_return_generic_message(reception_client, monkeypatch):
    from apps.patients import views

    def boom(*args, **kwargs):
        raise RuntimeError("database password=secret leaked?")

    monkeypatch.setattr(views, "build_patient_history", boom)
    from tests.factories import PatientFactory

    patient = PatientFactory()
    body = fail(reception_client.get(f"/api/v1/patients/{patient.patient_id}/history/"), 500)
    assert "secret" not in str(body) and body["error_code"] == "server_error"
