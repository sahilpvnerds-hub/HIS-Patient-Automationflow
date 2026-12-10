"""Unit tests for the framework-independent QA reporting / alerting package."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

import pytest

from qa import cli
from qa.alerts import (
    AlertContext,
    DedupStore,
    SMTPConfig,
    build_alert,
    build_message,
    failure_fingerprint,
    send_via_smtp,
)
from qa.junit import parse_coverage, parse_junit
from qa.report import RunSummary, StageResult, github_annotations, render_markdown, write_outputs
from tests.fake_smtp import FakeSMTPServer

pytestmark = [pytest.mark.unit]

JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" errors="1" failures="1" skipped="1" tests="5" time="3.5">
<testcase classname="tests.api.test_appointments.TestCreateAppointment" name="test_duplicate_appointment" time="0.4">
  <failure message="AssertionError: Duplicate appointment booking was accepted for the same doctor and time slot.">Traceback line 1
assert 201 == 409</failure>
</testcase>
<testcase classname="tests.api.test_appointments.TestCreateAppointment" name="test_valid_booking" time="0.2"/>
<testcase classname="tests.api.test_billing" name="test_tax" time="0.1"><error message="RuntimeError: boom">trace</error></testcase>
<testcase classname="tests.api.test_patients.TestPatientRegistration" name="test_ok" time="0.3"/>
<testcase classname="tests.api.test_patients.TestPatientRegistration" name="test_skip" time="0.0"><skipped message="not today"/></testcase>
</testsuite></testsuites>"""

COVERAGE = '<?xml version="1.0" ?><coverage line-rate="0.9123" branch-rate="0.8"></coverage>'


@pytest.fixture
def reports(tmp_path):
    junit = tmp_path / "junit.xml"
    junit.write_text(JUNIT, encoding="utf-8")
    coverage = tmp_path / "coverage.xml"
    coverage.write_text(COVERAGE, encoding="utf-8")
    return junit, coverage


@pytest.fixture
def summary(reports):
    junit, coverage = reports
    return RunSummary(
        report=parse_junit([junit]),
        coverage=parse_coverage(coverage),
        stages=[StageResult("Ruff Lint", "success"), StageResult("Migrations Check", "failure")],
    )


@pytest.fixture
def ctx():
    return AlertContext(
        repository="example/his",
        branch="feature/x",
        commit="abc123",
        author="dev-sample",
        run_url="https://github.com/example/his/actions/runs/1",
        event="pull_request",
    )


class TestParsing:
    def test_junit_totals(self, summary):
        report = summary.report
        assert (report.total, report.passed, report.failed, report.errors, report.skipped) == (
            5,
            2,
            1,
            1,
            1,
        )
        assert report.duration == 3.5 and not report.success

    def test_nodeid_and_module(self, summary):
        failure = summary.report.failures[0]
        assert failure.nodeid == (
            "tests/api/test_appointments.py::TestCreateAppointment::test_duplicate_appointment"
        )
        assert failure.module == "Appointment Management"
        assert summary.report.failures[1].nodeid == "tests/api/test_billing.py::test_tax"

    def test_by_module(self, summary):
        modules = summary.report.by_module()
        assert modules["Appointment Management"]["failed"] == 1
        assert modules["Patient Management"] == {
            "total": 2,
            "passed": 1,
            "failed": 0,
            "error": 0,
            "skipped": 1,
        }

    def test_missing_files_are_ignored(self, tmp_path):
        assert parse_junit([tmp_path / "nope.xml"]).total == 0
        assert parse_coverage(tmp_path / "nope.xml") is None
        assert parse_coverage(None) is None

    def test_coverage(self, summary):
        assert summary.coverage == 91.23


class TestSummaryOutputs:
    def test_status(self, summary):
        assert summary.status == "FAILED"
        assert RunSummary(report=parse_junit([])).status == "NO_RESULTS"

    def test_markdown_and_json(self, summary, tmp_path):
        markdown = render_markdown(summary)
        assert "❌" in markdown and "Migrations Check" in markdown
        assert (
            "test_duplicate_appointment" in markdown
            and "| Appointment Management | 2 | 1 | 1 |" in markdown
        )
        paths = write_outputs(summary, tmp_path / "out")
        data = json.loads(paths["json"].read_text(encoding="utf-8"))
        assert data["totals"]["failed"] == 1 and data["coverage_percent"] == 91.23
        assert data["failures"][0]["module"] == "Appointment Management"

    def test_github_annotations(self, summary):
        lines = github_annotations(summary)
        assert lines[0].startswith(
            "::error file=tests/api/test_appointments.py,title=Appointment Management"
        )
        assert "::error title=CI stage failed::Migrations Check failed" in lines


class TestAlertComposition:
    def test_failure_alert_contents(self, reports, ctx):
        junit, _ = reports
        only_appointments = RunSummary(report=parse_junit([junit]))
        only_appointments.report.cases = [
            c for c in only_appointments.report.cases if "appointments" in c.classname
        ]
        alert = build_alert(only_appointments, ctx)
        assert (
            alert.subject
            == "[HIS QA ALERT] Automated Testing Failed - Appointment Management Module"
        )
        for expected in (
            "Project: HIS Patient Flow",
            "GitHub Repository: example/his",
            "Branch: feature/x",
            "Commit ID: abc123",
            "Developer: dev-sample",
            "Module: Appointment Management",
            "Test Case: test_duplicate_appointment",
            "Status: FAILED",
            "Duplicate appointment booking was accepted for the same doctor and time slot.",
            "GitHub Workflow: https://github.com/example/his/actions/runs/1",
            "Action Required:",
            "Failure Timestamp:",
        ):
            assert expected in alert.text, expected
        assert "<a href='https://github.com/example/his/actions/runs/1'>" in alert.html

    def test_multi_module_subject_and_stage_suggestions(self, summary, ctx):
        alert = build_alert(summary, ctx)
        assert alert.subject.startswith("[HIS QA ALERT] Automated Testing Failed - 2 Modules (")
        assert "Migrations Check: FAILED" in alert.text and "makemigrations" in alert.text

    def test_stage_only_failure_subject(self, ctx):
        summary = RunSummary(
            report=parse_junit([]), stages=[StageResult("Bandit Security Scan", "failure")]
        )
        assert build_alert(summary, ctx).subject.endswith("- Bandit Security Scan")

    def test_success_alert(self, ctx):
        summary = RunSummary(report=parse_junit([]), stages=[StageResult("Ruff Lint", "success")])
        alert = build_alert(summary, ctx)
        assert alert.status == "PASSED" and alert.subject.startswith(
            "[HIS QA] Automated Testing Passed"
        )

    def test_html_is_escaped(self, ctx, tmp_path):
        junit = tmp_path / "j.xml"
        junit.write_text(
            JUNIT.replace(
                "AssertionError: Duplicate", "&lt;script&gt;alert(1)&lt;/script&gt; Duplicate"
            ),
            encoding="utf-8",
        )
        alert = build_alert(RunSummary(report=parse_junit([junit])), ctx)
        assert "<script>" not in alert.html and "&lt;script&gt;" in alert.html

    def test_fingerprint_is_stable_and_commit_independent(self, summary, ctx):
        other_commit = AlertContext(**{**ctx.__dict__, "commit": "zzz"})
        assert failure_fingerprint(summary, ctx) == failure_fingerprint(summary, other_commit)
        other_branch = AlertContext(**{**ctx.__dict__, "branch": "main"})
        assert failure_fingerprint(summary, ctx) != failure_fingerprint(summary, other_branch)

    def test_context_from_github_env(self):
        ctx = AlertContext.from_github_env(
            {
                "GITHUB_REPOSITORY": "org/repo",
                "GITHUB_RUN_ID": "42",
                "GITHUB_SHA": "deadbeef",
                "GITHUB_REF_NAME": "main",
                "GITHUB_ACTOR": "someone",
                "GITHUB_ACTIONS": "true",
                "COMMIT_AUTHOR": "Sample Dev",
            }
        )
        assert ctx.run_url == "https://github.com/org/repo/actions/runs/42"
        assert (ctx.branch, ctx.author, ctx.source) == ("main", "Sample Dev", "CI")
        assert AlertContext.from_github_env({"GITHUB_HEAD_REF": "feature"}).branch == "feature"


class TestDedupAndSmtp:
    def test_dedup_store(self, tmp_path):
        store = DedupStore(tmp_path / "state.json", window_hours=24)
        now = datetime(2030, 1, 7, tzinfo=UTC)
        assert not store.is_duplicate("fp", now)
        store.record("fp", now)
        store.save()
        reloaded = DedupStore(tmp_path / "state.json", window_hours=24)
        assert reloaded.is_duplicate("fp", now + timedelta(hours=23))
        assert not reloaded.is_duplicate("fp", now + timedelta(hours=25))

    def test_corrupt_state_file_is_ignored(self, tmp_path):
        path = tmp_path / "state.json"
        path.write_text("{broken", encoding="utf-8")
        assert DedupStore(path).entries == {}

    def test_smtp_config_from_env(self):
        assert SMTPConfig.from_env({}) is None
        cfg = SMTPConfig.from_env(
            {
                "SMTP_HOST": "smtp.example.test",
                "ALERT_EMAIL_TO": "a@x.test, b@x.test",
                "SMTP_PORT": "587",
                "SMTP_USERNAME": "u",
            }
        )
        assert cfg.recipients == ["a@x.test", "b@x.test"] and cfg.use_tls and not cfg.use_ssl
        assert cfg.sender == "u"
        ssl_cfg = SMTPConfig.from_env(
            {"SMTP_HOST": "h", "ALERT_EMAIL_TO": "a@x.test", "SMTP_PORT": "465"}
        )
        assert ssl_cfg.use_ssl and not ssl_cfg.use_tls

    def test_real_smtp_delivery(self, summary, ctx):
        with FakeSMTPServer() as server:
            config = SMTPConfig(
                host="127.0.0.1",
                port=server.port,
                username="qa-bot",
                password="sample-pass",
                sender="qa@example.test",
                recipients=["dev@example.test"],
                use_tls=False,
            )
            alert = build_alert(summary, ctx)
            send_via_smtp(alert, config)
        assert len(server.messages) == 1
        delivered = server.messages[0]
        assert delivered["to"] == ["dev@example.test"]
        assert delivered["message"]["Subject"] == alert.subject
        assert delivered["message"]["X-HIS-Alert-Fingerprint"] == alert.fingerprint
        assert server.auth_attempts  # credentials were used
        body = delivered["message"].get_body(preferencelist=("plain",)).get_content()
        assert "test_duplicate_appointment" in body

    def test_starttls_and_ssl_paths(self, summary, ctx):
        alert = build_alert(summary, ctx)
        tls_cfg = SMTPConfig("h", 587, "u", "p", "f@x.test", ["t@x.test"], use_tls=True)
        with mock.patch("smtplib.SMTP") as smtp:
            send_via_smtp(alert, tls_cfg)
        server = smtp.return_value
        server.starttls.assert_called_once()
        server.login.assert_called_once_with("u", "p")
        ssl_cfg = SMTPConfig(
            "h", 465, "", "", "f@x.test", ["t@x.test"], use_tls=False, use_ssl=True
        )
        with mock.patch("smtplib.SMTP_SSL") as smtp_ssl:
            send_via_smtp(alert, ssl_cfg)
        smtp_ssl.return_value.login.assert_not_called()

    def test_message_has_text_and_html(self, summary, ctx):
        message = build_message(
            build_alert(summary, ctx), SMTPConfig("h", 25, "", "", "f@x.test", ["t@x.test"])
        )
        assert {part.get_content_type() for part in message.iter_parts()} == {
            "text/plain",
            "text/html",
        }


class TestCli:
    def _args(self, reports, tmp_path, *extra):
        junit, coverage = reports
        return [
            "--junit",
            str(junit),
            "--coverage",
            str(coverage),
            "--out-dir",
            str(tmp_path / "out"),
            *extra,
        ]

    def test_summary_command(self, reports, tmp_path, monkeypatch, capsys):
        step_summary = tmp_path / "step.md"
        monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(step_summary))
        assert cli.main(["summary", *self._args(reports, tmp_path, "--annotate")]) == 0
        output = capsys.readouterr().out
        assert "::error file=tests/api/test_appointments.py" in output
        assert "HIS Patient Flow - Automated QA Report" in step_summary.read_text(encoding="utf-8")
        assert (tmp_path / "out" / "test-summary.json").exists()

    def test_alert_sends_then_deduplicates(self, reports, tmp_path, monkeypatch, capsys):
        state = tmp_path / "state.json"
        with FakeSMTPServer() as server:
            monkeypatch.setenv("SMTP_HOST", "127.0.0.1")
            monkeypatch.setenv("SMTP_PORT", str(server.port))
            monkeypatch.setenv("SMTP_USE_TLS", "false")
            monkeypatch.setenv("ALERT_EMAIL_TO", "qa@example.test")
            args = ["alert", *self._args(reports, tmp_path, "--state-file", str(state))]
            assert cli.main(args) == 0
            assert cli.main(args) == 0  # same failure again
        assert len(server.messages) == 1
        assert "Duplicate failure already alerted" in capsys.readouterr().out
        assert (
            Path(tmp_path / "out" / "alert-email.txt")
            .read_text(encoding="utf-8")
            .startswith("Subject: [HIS QA ALERT]")
        )

    def test_alert_without_smtp_config_warns(self, reports, tmp_path, monkeypatch, capsys):
        for var in ("SMTP_HOST", "ALERT_EMAIL_TO"):
            monkeypatch.delenv(var, raising=False)
        assert cli.main(["alert", *self._args(reports, tmp_path)]) == 0
        assert "SMTP is not configured" in capsys.readouterr().out

    def test_alert_smtp_failure_returns_error(self, reports, tmp_path, monkeypatch, capsys):
        monkeypatch.setenv("SMTP_HOST", "127.0.0.1")
        monkeypatch.setenv("SMTP_PORT", "1")  # nothing listens here
        monkeypatch.setenv("SMTP_USE_TLS", "false")
        monkeypatch.setenv("ALERT_EMAIL_TO", "qa@example.test")
        assert cli.main(["alert", *self._args(reports, tmp_path)]) == 1
        assert "::error::Failed to send alert email" in capsys.readouterr().out

    def test_passing_run_sends_nothing_unless_requested(self, tmp_path, monkeypatch, capsys):
        junit = tmp_path / "ok.xml"
        junit.write_text(
            '<testsuite name="p" time="1"><testcase classname="tests.api.test_patients" name="t"/></testsuite>',
            encoding="utf-8",
        )
        assert (
            cli.main(["alert", "--junit", str(junit), "--out-dir", str(tmp_path), "--dry-run"]) == 0
        )
        assert "no alert required" in capsys.readouterr().out
        assert (
            cli.main(
                [
                    "alert",
                    "--junit",
                    str(junit),
                    "--out-dir",
                    str(tmp_path),
                    "--send-success",
                    "--dry-run",
                ]
            )
            == 0
        )
        assert "Dry run" in capsys.readouterr().out

    def test_stage_parsing(self):
        stages = cli.parse_stages(["Ruff Lint=failure", "Django System Check = success", "bad"])
        assert [(s.name, s.outcome) for s in stages] == [
            ("Ruff Lint", "failure"),
            ("Django System Check", "success"),
        ]


def test_cli_survives_non_utf8_console(reports, tmp_path):
    """Regression: printing the report on a cp1252 console (Windows) must not crash."""
    import os
    import subprocess
    import sys

    junit, coverage = reports
    env = {**os.environ, "PYTHONIOENCODING": "cp1252"}
    env.pop("GITHUB_STEP_SUMMARY", None)
    result = subprocess.run(  # noqa: S603 - fixed argv, sys.executable
        [
            sys.executable,
            "-m",
            "qa.cli",
            "summary",
            "--junit",
            str(junit),
            "--coverage",
            str(coverage),
            "--out-dir",
            str(tmp_path),
        ],
        capture_output=True,
        env=env,
        check=False,
    )
    assert result.returncode == 0, result.stderr.decode(errors="replace")
    assert b"Automated QA Report" in result.stdout
