"""Command line entry point used by GitHub Actions and local scripts.

python -m qa.cli summary --junit reports/junit-*.xml --coverage reports/coverage.xml
python -m qa.cli alert   --junit ... --stage "Ruff Lint=failure" --state-file ...
"""

from __future__ import annotations

import argparse
import glob
import os
import sys
from pathlib import Path

from qa.alerts import AlertContext, DedupStore, SMTPConfig, build_alert, send_via_smtp
from qa.junit import parse_coverage, parse_junit
from qa.report import RunSummary, StageResult, github_annotations, render_markdown, write_outputs


def expand_paths(patterns: list[str]) -> list[str]:
    paths: list[str] = []
    for pattern in patterns or []:
        matches = sorted(glob.glob(pattern))
        paths.extend(matches or [pattern])
    return paths


def parse_stages(values: list[str]) -> list[StageResult]:
    stages = []
    for value in values or []:
        name, _, outcome = value.rpartition("=")
        if name and outcome:
            stages.append(StageResult(name=name.strip(), outcome=outcome.strip().lower()))
    return stages


def load_summary(args) -> RunSummary:
    return RunSummary(
        report=parse_junit(expand_paths(args.junit)),
        coverage=parse_coverage(args.coverage),
        stages=parse_stages(args.stage),
    )


def cmd_summary(args) -> int:
    summary = load_summary(args)
    outputs = write_outputs(summary, args.out_dir)
    markdown = render_markdown(summary)
    print(markdown)
    step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if step_summary:
        with open(step_summary, "a", encoding="utf-8") as handle:
            handle.write(markdown + "\n")
    if args.annotate:
        for line in github_annotations(summary):
            print(line)
    print(f"\nReports written: {', '.join(str(p) for p in outputs.values())}")
    return 0


def cmd_alert(args) -> int:
    summary = load_summary(args)
    ctx = AlertContext.from_github_env()
    alert = build_alert(summary, ctx)
    Path(args.out_dir).mkdir(parents=True, exist_ok=True)
    preview = Path(args.out_dir) / "alert-email.txt"
    preview.write_text(f"Subject: {alert.subject}\n\n{alert.text}\n", encoding="utf-8")
    print(f"Alert status={alert.status} fingerprint={alert.fingerprint}")
    print(f"Subject: {alert.subject}")

    if alert.status == "PASSED" and not args.send_success:
        print("All checks passed - no alert required (success notifications disabled).")
        return 0
    if alert.status == "NO_RESULTS" and not summary.stages:
        print("::warning::No test results or stage outcomes were provided; nothing to report.")
        return 0

    store = DedupStore(args.state_file, window_hours=args.dedup_hours) if args.state_file else None
    if alert.status == "FAILED" and store and store.is_duplicate(alert.fingerprint):
        print(
            "Duplicate failure already alerted within the last "
            f"{args.dedup_hours}h (fingerprint {alert.fingerprint}) - skipping email."
        )
        return 0

    if args.dry_run:
        print("Dry run - email not sent. Preview:", preview)
        return 0
    config = SMTPConfig.from_env()
    if config is None:
        print(
            "::warning::SMTP is not configured (SMTP_HOST / ALERT_EMAIL_TO secrets missing); "
            "alert email was not sent."
        )
        return 0
    try:
        send_via_smtp(alert, config)
    except Exception as exc:  # report any SMTP/network failure loudly
        print(f"::error::Failed to send alert email via {config.host}:{config.port}: {exc}")
        return 1
    print(f"Alert email sent to {', '.join(config.recipients)}")
    if store and alert.status == "FAILED":
        store.record(alert.fingerprint)
        store.save()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="qa", description="HIS QA reporting & alerting")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("summary", "alert"):
        p = sub.add_parser(name)
        p.add_argument("--junit", nargs="*", default=[], help="JUnit XML files / globs")
        p.add_argument("--coverage", default=None, help="coverage.xml path")
        p.add_argument("--stage", action="append", default=[], help='"Stage Name=outcome"')
        p.add_argument("--out-dir", default="reports")
    sub.choices["summary"].add_argument("--annotate", action="store_true")
    alert = sub.choices["alert"]
    alert.add_argument("--state-file", default=None, help="JSON file used for de-duplication")
    alert.add_argument("--dedup-hours", type=int, default=24)
    alert.add_argument("--send-success", action="store_true", help="Also email on success")
    alert.add_argument("--dry-run", action="store_true")
    return parser


def _safe_console() -> None:
    """Never crash on consoles that cannot encode the report symbols (e.g. Windows cp1252)."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")


def main(argv: list[str] | None = None) -> int:
    _safe_console()
    args = build_parser().parse_args(argv)
    handler = {"summary": cmd_summary, "alert": cmd_alert}[args.command]
    return handler(args)


if __name__ == "__main__":
    sys.exit(main())
