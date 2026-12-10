import json
from unittest import mock

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.notifications.models import EmailNotificationLog
from apps.qa_dashboard.models import TestRun
from tests.helpers import fail, ok
from tests.unit.test_notifications import FAILING_JUNIT

pytestmark = [pytest.mark.api]

URL = "/api/v1/qa/"


@pytest.fixture
def junit_file():
    return SimpleUploadedFile("junit.xml", FAILING_JUNIT.encode(), content_type="application/xml")


@pytest.fixture
def ingested(admin_client, junit_file):
    coverage = SimpleUploadedFile("coverage.xml", b'<coverage line-rate="0.875"/>')
    return ok(
        admin_client.post(
            f"{URL}runs/ingest/",
            {
                "junit": [junit_file],
                "coverage": coverage,
                "branch": "main",
                "commit": "abc",
                "stages": ["Ruff Lint=success"],
            },
            format="multipart",
        ),
        201,
    )


def test_empty_summary(admin_client):
    data = ok(admin_client.get(f"{URL}summary/"))
    assert data["latest_run"] is None and data["module_results"] == []
    assert data["latest_build_status"]["available"] is False


def test_ingest_and_summary(admin_client, ingested):
    assert ingested["status"] == "FAILED" and float(ingested["coverage_percent"]) == 87.5
    data = ok(admin_client.get(f"{URL}summary/"))
    latest = data["latest_run"]
    assert (latest["total"], latest["passed"], latest["failed"]) == (2, 1, 1)
    assert {m["module"]: m["status"] for m in data["module_results"]} == {
        "Appointment Management": "FAILED",
        "Patient Management": "PASSED",
    }
    assert data["recent_failures"][0]["nodeid"].endswith("test_duplicate_appointment")


def test_runs_modules_failures_alerts(admin_client, ingested):
    runs = ok(admin_client.get(f"{URL}runs/"))
    detail = ok(admin_client.get(f"{URL}runs/{runs[0]['id']}/"))
    assert len(detail["cases"]) == 2
    assert len(ok(admin_client.get(f"{URL}modules/"))) == 2
    assert len(ok(admin_client.get(f"{URL}failures/"))) == 1
    EmailNotificationLog.objects.create(
        event_type="TEST_FAILURE", subject="s", recipients="r", body="b", status="SENT"
    )
    assert ok(admin_client.get(f"{URL}alerts/"))[0]["subject"] == "s"
    assert ok(admin_client.get("/api/v1/notifications/email-logs/"))[0]["status"] == "SENT"


def test_ingest_with_ci_token(anon_client, junit_file, settings):
    settings.QA_INGEST_TOKEN = "sample-ci-token-for-tests"
    response = anon_client.post(
        f"{URL}runs/ingest/",
        {"junit": [junit_file]},
        format="multipart",
        HTTP_X_QA_TOKEN="sample-ci-token-for-tests",
    )
    assert response.status_code == 201
    assert TestRun.objects.get().source == "API"


def test_ingest_rejects_bad_token(anon_client, junit_file, settings):
    settings.QA_INGEST_TOKEN = "sample-ci-token-for-tests"
    response = anon_client.post(
        f"{URL}runs/ingest/", {"junit": [junit_file]}, format="multipart", HTTP_X_QA_TOKEN="wrong"
    )
    assert response.status_code in (401, 403)


def test_ingest_rejects_invalid_xml(admin_client):
    bad = SimpleUploadedFile("junit.xml", b"<not-closed")
    fail(admin_client.post(f"{URL}runs/ingest/", {"junit": [bad]}, format="multipart"), 400)


def test_non_admin_forbidden(doctor_client):
    fail(doctor_client.get(f"{URL}summary/"), 403)


def test_build_status_from_github(admin_client, settings):
    settings.GITHUB_REPOSITORY = "example/his"
    from django.core.cache import cache

    cache.clear()
    payload = {
        "workflow_runs": [
            {
                "status": "completed",
                "conclusion": "failure",
                "head_branch": "main",
                "head_sha": "abc",
                "event": "push",
                "html_url": "https://github.com/x",
                "updated_at": "2030-01-07T08:00:00Z",
            }
        ]
    }
    response = mock.MagicMock()
    response.__enter__.return_value.read.return_value = json.dumps(payload).encode()
    with mock.patch("urllib.request.urlopen", return_value=response):
        data = ok(admin_client.get(f"{URL}build-status/"))
    assert data["conclusion"] == "failure" and data["source"] == "github"
    cache.clear()


def test_build_status_github_unreachable(admin_client, settings):
    settings.GITHUB_REPOSITORY = "example/his"
    from django.core.cache import cache

    cache.clear()
    with mock.patch("urllib.request.urlopen", side_effect=OSError("offline")):
        data = ok(admin_client.get(f"{URL}build-status/"))
    assert data["available"] is False and "offline" in data["error"]


def test_build_status_falls_back_to_ci_runs(admin_client):
    TestRun.objects.create(source="CI", status="PASSED", branch="main", total=1, passed=1)
    data = ok(admin_client.get(f"{URL}build-status/"))
    assert data["source"] == "test_runs" and data["conclusion"] == "success"


def test_html_dashboard(client, admin_user, ingested):
    client.force_login(admin_user)
    response = client.get("/qa/")
    html = response.content.decode()
    assert response.status_code == 200
    assert (
        "QA Dashboard" in html
        and "Appointment Management" in html
        and "test_duplicate_appointment" in html
    )


def test_html_dashboard_requires_login(client):
    assert client.get("/qa/").status_code == 302


def test_html_dashboard_forbidden_for_non_staff(client, receptionist):
    client.force_login(receptionist)
    assert client.get("/qa/").status_code == 403


def test_test_email_endpoint(admin_client):
    data = ok(admin_client.post("/api/v1/notifications/test-email/", {"to": ["ops@example.test"]}))
    assert data["status"] == "SENT"


def test_test_email_endpoint_reports_failure(admin_client):
    with mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=OSError("down")):
        response = admin_client.post("/api/v1/notifications/test-email/", {})
    assert response.status_code == 502


def test_health_and_docs(client):
    assert client.get("/health/").json()["data"]["database"] == "ok"
    assert client.get("/api/schema/").status_code == 200
    assert client.get("/api/docs/").status_code == 200


@pytest.mark.security
def test_ingest_rejects_xml_entity_expansion(admin_client):
    """Billion-laughs style payloads must be refused, not expanded."""
    bomb = (
        b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">'
        b'<!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">]>'
        b'<testsuite name="x"><testcase classname="tests.api.test_patients" name="&lol2;"/></testsuite>'
    )
    upload = SimpleUploadedFile("junit.xml", bomb)
    body = fail(
        admin_client.post(f"{URL}runs/ingest/", {"junit": [upload]}, format="multipart"), 400
    )
    assert body["message"] == "Uploaded reports could not be parsed."
    assert not TestRun.objects.exists()


@pytest.mark.security
def test_ingest_rejects_external_entities(admin_client):
    xxe = (
        b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        b'<testsuite name="x"><testcase classname="c" name="&xxe;"/></testsuite>'
    )
    upload = SimpleUploadedFile("junit.xml", xxe)
    fail(admin_client.post(f"{URL}runs/ingest/", {"junit": [upload]}, format="multipart"), 400)
