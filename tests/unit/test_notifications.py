from unittest import mock

import pytest
from django.core import mail
from django.core.management import CommandError, call_command

from apps.notifications.models import EmailNotificationLog
from apps.notifications.services import send_qa_alert, send_test_email
from apps.qa_dashboard.models import TestRun
from qa.alerts import AlertContext, build_alert
from qa.junit import parse_junit
from qa.report import RunSummary, StageResult
from tests.fake_smtp import FakeSMTPServer

pytestmark = [pytest.mark.unit]

Status = EmailNotificationLog.Status
FAILING_JUNIT = (
    '<testsuite name="pytest" time="1.2">'
    '<testcase classname="tests.api.test_appointments.TestCreateAppointment"'
    ' name="test_duplicate_appointment" time="0.4">'
    '<failure message="Duplicate appointment booking was accepted for the same doctor and'
    ' time slot.">trace</failure></testcase>'
    '<testcase classname="tests.api.test_patients" name="test_ok" time="0.1"/></testsuite>'
)


@pytest.fixture
def failing_junit(tmp_path):
    path = tmp_path / "junit.xml"
    path.write_text(FAILING_JUNIT, encoding="utf-8")
    return path


@pytest.fixture
def alert(failing_junit):
    summary = RunSummary(report=parse_junit([failing_junit]))
    return build_alert(summary, AlertContext(branch="main", commit="abc")), summary


def test_alert_is_sent_and_logged(alert):
    alert, _ = alert
    log = send_qa_alert(alert, context=AlertContext(branch="main", commit="abc"))
    assert log.status == Status.SENT and log.failed_modules == ["Appointment Management"]
    assert len(mail.outbox) == 1
    message = mail.outbox[0]
    assert (
        message.subject == "[HIS QA ALERT] Automated Testing Failed - Appointment Management Module"
    )
    assert message.to == ["qa-team@example.com"]
    assert message.alternatives[0][1] == "text/html"


def test_duplicate_alert_is_suppressed(alert):
    alert, _ = alert
    ctx = AlertContext(branch="main")
    send_qa_alert(alert, context=ctx)
    second = send_qa_alert(alert, context=ctx)
    assert second.status == Status.SKIPPED_DUPLICATE and len(mail.outbox) == 1
    forced = send_qa_alert(alert, context=ctx, force=True)
    assert forced.status == Status.SENT and len(mail.outbox) == 2


def test_duplicate_window_expires(alert, frozen_clock, settings):
    alert, _ = alert
    settings.ALERT_DEDUP_WINDOW_HOURS = 1
    send_qa_alert(alert, context=AlertContext())
    frozen_clock.move_to("2030-01-07 10:00:00")
    assert send_qa_alert(alert, context=AlertContext()).status == Status.SENT


def test_delivery_failure_is_logged(alert):
    alert, _ = alert
    with mock.patch(
        "django.core.mail.EmailMultiAlternatives.send", side_effect=OSError("SMTP down")
    ):
        log = send_qa_alert(alert, context=AlertContext())
    assert log.status == Status.FAILED and "SMTP down" in log.error_message


def test_not_configured(alert, settings):
    alert, _ = alert
    settings.ALERT_EMAIL_TO = []
    assert send_qa_alert(alert, context=AlertContext()).status == Status.SKIPPED_NOT_CONFIGURED


def test_real_smtp_backend_delivery(alert, settings):
    """Django's SMTP backend talks to a real (local) SMTP server."""
    alert, _ = alert
    with FakeSMTPServer() as server:
        settings.EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
        settings.EMAIL_HOST, settings.EMAIL_PORT = "127.0.0.1", server.port
        settings.EMAIL_USE_TLS = settings.EMAIL_USE_SSL = False
        log = send_qa_alert(alert, context=AlertContext())
    assert log.status == Status.SENT
    assert server.messages[0]["message"]["Subject"] == alert.subject


def test_test_email():
    log = send_test_email(["ops@example.test"])
    assert log.status == Status.SENT and mail.outbox[0].to == ["ops@example.test"]


def test_send_qa_alert_command_records_run(failing_junit, capsys):
    call_command("send_qa_alert", "--junit", str(failing_junit), "--stage", "Ruff Lint=success")
    run = TestRun.objects.get()
    assert run.status == "FAILED" and run.failed == 1 and run.cases.count() == 2
    assert len(mail.outbox) == 1
    assert "Email SENT" in capsys.readouterr().out


def test_send_qa_alert_command_no_failures(tmp_path, capsys):
    junit = tmp_path / "ok.xml"
    junit.write_text(
        '<testsuite name="p"><testcase classname="tests.api.test_patients" name="t"/></testsuite>',
        encoding="utf-8",
    )
    call_command("send_qa_alert", "--junit", str(junit))
    assert mail.outbox == [] and "alert not required" in capsys.readouterr().out


def test_send_qa_alert_command_failure_raises(failing_junit):
    with (
        mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=OSError("down")),
        pytest.raises(CommandError),
    ):
        call_command("send_qa_alert", "--junit", str(failing_junit), "--no-ingest")


def test_send_test_email_command():
    call_command("send_test_email", "--to", "ops@example.test")
    assert len(mail.outbox) == 1
    with (
        mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=OSError("down")),
        pytest.raises(CommandError),
    ):
        call_command("send_test_email")


def test_ingest_command(failing_junit, capsys):
    call_command(
        "ingest_test_results",
        "--junit",
        str(failing_junit),
        "--source",
        "LOCAL",
        "--stage",
        "Bandit Security Scan=failure",
    )
    run = TestRun.objects.get()
    assert run.stage_results == [{"name": "Bandit Security Scan", "outcome": "failure"}]
    assert "Ingested run" in capsys.readouterr().out


def test_stage_only_failure_alert():
    summary = RunSummary(
        report=parse_junit([]), stages=[StageResult("Black Formatting", "failure")]
    )
    log = send_qa_alert(build_alert(summary, AlertContext()), context=AlertContext())
    assert log.status == Status.SENT and "Black Formatting" in mail.outbox[0].subject
