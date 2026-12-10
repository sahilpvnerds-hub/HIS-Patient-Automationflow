"""Composition, de-duplication and SMTP delivery of QA email alerts."""

from __future__ import annotations

import hashlib
import json
import os
import smtplib
import ssl
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from html import escape
from pathlib import Path

from qa import PROJECT_NAME
from qa.report import RunSummary, first_line, truncate

STAGE_SUGGESTIONS = {
    "Install Dependencies": "Verify requirements files and package versions; run "
    "`pip install -r requirements-dev.txt` locally.",
    "Django System Check": "Run `python manage.py check` (and `check --deploy` with production "
    "settings) and fix the reported configuration errors.",
    "Migrations Check": "Model changes are missing migrations. Run `python manage.py "
    "makemigrations`, review and commit the generated files.",
    "Database Migrations": "Migrations failed to apply on PostgreSQL. Run `python manage.py "
    "migrate` against a clean database and fix the failing migration.",
    "Ruff Lint": "Run `ruff check .` (auto-fix safe issues with `ruff check . --fix`).",
    "Black Formatting": "Run `black .` and commit the re-formatted files.",
    "Bandit Security Scan": "Review the Bandit report artifact (reports/bandit.json) and fix "
    "the flagged security issues.",
    "API Tests": "Reproduce locally with the failing test id shown below (`pytest <id> -vv`).",
    "Workflow Tests": "The end-to-end patient journey is broken. Run `pytest tests/workflow "
    "tests/integration -vv` and inspect the failing transition.",
    "Coverage Threshold": "Code coverage fell below the required threshold. Add tests for the "
    "new/changed code paths.",
    "Docker Build": "Run `docker build .` locally and fix the Dockerfile or dependency issue.",
}
DEFAULT_SUGGESTION = (
    "Review the GitHub Actions logs and the uploaded test-report artifacts, fix the issue and "
    "push again. Do not merge until all required checks pass."
)


@dataclass
class AlertContext:
    project: str = PROJECT_NAME
    repository: str = ""
    branch: str = ""
    commit: str = ""
    author: str = ""
    run_url: str = ""
    workflow: str = ""
    event: str = ""
    source: str = "CI"
    timestamp: str = field(
        default_factory=lambda: datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    )

    @classmethod
    def from_github_env(cls, env: dict | None = None) -> AlertContext:
        env = os.environ if env is None else env
        server = env.get("GITHUB_SERVER_URL", "https://github.com")
        repo = env.get("GITHUB_REPOSITORY", "")
        run_id = env.get("GITHUB_RUN_ID", "")
        return cls(
            repository=repo,
            branch=env.get("GITHUB_HEAD_REF") or env.get("GITHUB_REF_NAME", ""),
            commit=env.get("GITHUB_SHA", ""),
            author=env.get("COMMIT_AUTHOR") or env.get("GITHUB_ACTOR", ""),
            run_url=f"{server}/{repo}/actions/runs/{run_id}" if repo and run_id else "",
            workflow=env.get("GITHUB_WORKFLOW", ""),
            event=env.get("GITHUB_EVENT_NAME", ""),
            source="CI" if env.get("GITHUB_ACTIONS") == "true" else "LOCAL",
        )


@dataclass
class Alert:
    subject: str
    text: str
    html: str
    fingerprint: str
    status: str
    failed_modules: list[str]


def failure_fingerprint(summary: RunSummary, ctx: AlertContext) -> str:
    """Identity of a failure: same branch + same failing stages/tests => same alert."""
    parts = [ctx.repository, ctx.branch, summary.status]
    parts += sorted(f"stage:{s.name}" for s in summary.failed_stages)
    parts += sorted(f"test:{c.nodeid}" for c in summary.report.failures)
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:24]


def _subject(summary: RunSummary, ctx: AlertContext, modules: list[str]) -> str:
    if summary.status == "PASSED":
        return f"[HIS QA] Automated Testing Passed - {ctx.branch or 'local run'}"
    if len(modules) == 1:
        target = f"{modules[0]} Module"
    elif modules:
        target = (
            f"{len(modules)} Modules ({', '.join(modules[:3])}{'...' if len(modules) > 3 else ''})"
        )
    else:
        target = ", ".join(s.name for s in summary.failed_stages) or "Pipeline"
    return f"[HIS QA ALERT] Automated Testing Failed - {target}"


def build_alert(summary: RunSummary, ctx: AlertContext) -> Alert:
    data = summary.to_dict()
    totals = data["totals"]
    failures = summary.report.failures
    modules = sorted({c.module for c in failures})
    coverage = f"{summary.coverage:.2f}%" if summary.coverage is not None else "n/a"

    header = [
        ("Project", ctx.project),
        ("GitHub Repository", ctx.repository or "n/a (local run)"),
        ("Branch", ctx.branch or "n/a"),
        ("Commit ID", ctx.commit or "n/a"),
        ("Developer", ctx.author or "n/a"),
        ("Trigger", ctx.event or ctx.source),
        ("Status", summary.status),
        ("Failure Timestamp" if summary.status == "FAILED" else "Timestamp", ctx.timestamp),
        ("GitHub Workflow", ctx.run_url or "n/a"),
        (
            "Tests",
            f"{totals['total']} total, {totals['passed']} passed, {totals['failed']} failed, "
            f"{totals['errors']} errors, {totals['skipped']} skipped",
        ),
        ("Coverage", coverage),
    ]
    text = [f"{k}: {v}" for k, v in header]

    if summary.failed_stages:
        text += ["", "FAILED PIPELINE STAGES", "-" * 24]
        for stage in summary.failed_stages:
            text += [
                f"* {stage.name}: FAILED",
                f"  Action: {STAGE_SUGGESTIONS.get(stage.name, DEFAULT_SUGGESTION)}",
            ]
    if failures:
        text += ["", f"FAILED TEST CASES ({len(failures)})", "-" * 24]
        for case in failures[:25]:
            text += [
                f"Module: {case.module}",
                f"Test Case: {case.name}",
                f"Test Id: {case.nodeid}",
                f"Status: {case.status.upper()}",
                "Error:",
                f"  {truncate(first_line(case.message) or case.details, 500)}",
                "",
            ]
        if len(failures) > 25:
            text.append(f"... and {len(failures) - 25} more (see the workflow report).")
    action_text = (
        "Please review the failed test cases / stages above, fix the issue and push again. "
        "The pull request must not be merged until all required checks pass."
        if summary.status == "FAILED"
        else "All automated checks passed."
    )
    text += ["", "Action Required:" if summary.status == "FAILED" else "Notes:", action_text]
    if ctx.run_url:
        text.append(f"Full logs and downloadable reports: {ctx.run_url}")
    body_text = "\n".join(text)

    def cell(key: str, value) -> str:
        return _link(value) if key == "GitHub Workflow" else escape(str(value))

    rows = "".join(
        f"<tr><th align='left' style='padding:4px 12px 4px 0'>{escape(k)}</th>"
        f"<td style='padding:4px 0'>{cell(k, v)}</td></tr>"
        for k, v in header
    )
    stage_html = "".join(
        f"<li><b>{escape(s.name)}</b> failed - "
        f"{escape(STAGE_SUGGESTIONS.get(s.name, DEFAULT_SUGGESTION))}</li>"
        for s in summary.failed_stages
    )
    case_html = "".join(
        "<tr>"
        f"<td style='padding:4px;border:1px solid #ddd'>{escape(c.module)}</td>"
        f"<td style='padding:4px;border:1px solid #ddd'><code>{escape(c.nodeid)}</code></td>"
        f"<td style='padding:4px;border:1px solid #ddd'>{escape(c.status.upper())}</td>"
        f"<td style='padding:4px;border:1px solid #ddd'>"
        f"{escape(truncate(first_line(c.message) or c.details, 500))}</td></tr>"
        for c in failures[:25]
    )
    color = "#b00020" if summary.status == "FAILED" else "#1b7f3b"
    html = (
        f"<div style='font-family:Arial,sans-serif;font-size:14px'>"
        f"<h2 style='color:{color}'>{escape(_subject(summary, ctx, modules))}</h2>"
        f"<table>{rows}</table>"
        + (f"<h3>Failed pipeline stages</h3><ul>{stage_html}</ul>" if stage_html else "")
        + (
            "<h3>Failed test cases</h3><table style='border-collapse:collapse'>"
            "<tr><th>Module</th><th>Test case</th><th>Status</th><th>Error</th></tr>"
            f"{case_html}</table>"
            if case_html
            else ""
        )
        + f"<p><b>{'Action Required' if summary.status == 'FAILED' else 'Notes'}:</b> "
        + escape(action_text)
        + "</p></div>"
    )
    return Alert(
        subject=_subject(summary, ctx, modules),
        text=body_text,
        html=html,
        fingerprint=failure_fingerprint(summary, ctx),
        status=summary.status,
        failed_modules=modules,
    )


def _link(url: str) -> str:
    if url.startswith(("https://", "http://")):
        return f"<a href='{escape(url)}'>{escape(url)}</a>"
    return escape(url)


# --- de-duplication --------------------------------------------------------


class DedupStore:
    """Remembers which failure fingerprints were already alerted (JSON file)."""

    def __init__(self, path: str | Path, window_hours: int = 24):
        self.path = Path(path)
        self.window = timedelta(hours=window_hours)
        self.entries: dict[str, str] = {}
        if self.path.is_file():
            try:
                self.entries = json.loads(self.path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                self.entries = {}

    def is_duplicate(self, fingerprint: str, now: datetime | None = None) -> bool:
        sent = self.entries.get(fingerprint)
        if not sent:
            return False
        now = now or datetime.now(UTC)
        try:
            return now - datetime.fromisoformat(sent) < self.window
        except ValueError:
            return False

    def record(self, fingerprint: str, now: datetime | None = None) -> None:
        now = now or datetime.now(UTC)
        cutoff = now - self.window * 7
        self.entries = {
            k: v for k, v in self.entries.items() if datetime.fromisoformat(v) >= cutoff
        }
        self.entries[fingerprint] = now.isoformat()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.entries, indent=2), encoding="utf-8")


# --- SMTP delivery ---------------------------------------------------------


@dataclass
class SMTPConfig:
    host: str
    port: int
    username: str
    password: str
    sender: str
    recipients: list[str]
    use_tls: bool = True
    use_ssl: bool = False
    timeout: int = 30

    @classmethod
    def from_env(cls, env: dict | None = None) -> SMTPConfig | None:
        env = os.environ if env is None else env
        host = env.get("SMTP_HOST", "").strip()
        recipients = [r.strip() for r in env.get("ALERT_EMAIL_TO", "").split(",") if r.strip()]
        if not host or not recipients:
            return None
        port = int(env.get("SMTP_PORT") or 587)
        truthy = {"1", "true", "yes", "on"}
        use_ssl = env.get("SMTP_USE_SSL", "").lower() in truthy or port == 465
        use_tls = (
            env.get("SMTP_USE_TLS", "true" if port == 587 else "false").lower() in truthy
            and not use_ssl
        )
        return cls(
            host=host,
            port=port,
            username=env.get("SMTP_USERNAME", ""),
            password=env.get("SMTP_PASSWORD", ""),
            sender=env.get("ALERT_EMAIL_FROM") or env.get("SMTP_USERNAME") or "his-qa@localhost",
            recipients=recipients,
            use_tls=use_tls,
            use_ssl=use_ssl,
        )


def build_message(alert: Alert, config: SMTPConfig) -> EmailMessage:
    message = EmailMessage()
    message["Subject"] = alert.subject
    message["From"] = config.sender
    message["To"] = ", ".join(config.recipients)
    message["X-HIS-Alert-Fingerprint"] = alert.fingerprint
    message.set_content(alert.text)
    message.add_alternative(alert.html, subtype="html")
    return message


def send_via_smtp(alert: Alert, config: SMTPConfig) -> None:
    message = build_message(alert, config)
    context = ssl.create_default_context()
    if config.use_ssl:
        server: smtplib.SMTP = smtplib.SMTP_SSL(
            config.host, config.port, timeout=config.timeout, context=context
        )
    else:
        server = smtplib.SMTP(config.host, config.port, timeout=config.timeout)
    with server:
        server.ehlo()
        if config.use_tls:
            server.starttls(context=context)
            server.ehlo()
        if config.username and config.password:
            server.login(config.username, config.password)
        server.send_message(message)
