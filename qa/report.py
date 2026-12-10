"""Human and machine readable test summaries (Markdown, JSON, GitHub annotations)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from qa.junit import TestReport

MAX_ERROR_CHARS = 600


@dataclass
class StageResult:
    name: str
    outcome: str  # success | failure | cancelled | skipped

    @property
    def failed(self) -> bool:
        return self.outcome == "failure"


@dataclass
class RunSummary:
    report: TestReport
    coverage: float | None = None
    stages: list[StageResult] = field(default_factory=list)
    generated_at: str = field(
        default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds")
    )

    @property
    def failed_stages(self) -> list[StageResult]:
        return [s for s in self.stages if s.failed]

    @property
    def status(self) -> str:
        if self.failed_stages or self.report.failures:
            return "FAILED"
        if self.report.total == 0 and not self.stages:
            return "NO_RESULTS"
        return "PASSED"

    def to_dict(self) -> dict:
        report = self.report
        return {
            "status": self.status,
            "generated_at": self.generated_at,
            "totals": {
                "total": report.total,
                "passed": report.passed,
                "failed": report.failed,
                "errors": report.errors,
                "skipped": report.skipped,
                "duration_seconds": round(report.duration, 2),
                "pass_rate": round(report.passed / report.total * 100, 2) if report.total else 0.0,
            },
            "coverage_percent": self.coverage,
            "stages": [{"name": s.name, "outcome": s.outcome} for s in self.stages],
            "modules": report.by_module(),
            "failures": [
                {
                    "nodeid": c.nodeid,
                    "module": c.module,
                    "status": c.status,
                    "message": truncate(c.message, MAX_ERROR_CHARS),
                }
                for c in report.failures
            ],
        }


def truncate(text: str, limit: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 3] + "..."


def first_line(text: str) -> str:
    return (text or "").strip().splitlines()[0] if (text or "").strip() else ""


def render_markdown(summary: RunSummary) -> str:
    data = summary.to_dict()
    totals = data["totals"]
    icon = {"PASSED": "✅", "FAILED": "❌"}.get(summary.status, "⚠️")
    coverage = f"{summary.coverage:.2f}%" if summary.coverage is not None else "n/a"
    lines = [
        f"## {icon} HIS Patient Flow - Automated QA Report ({summary.status})",
        "",
        "| Total | Passed | Failed | Errors | Skipped | Duration | Coverage |",
        "|---:|---:|---:|---:|---:|---:|---:|",
        f"| {totals['total']} | {totals['passed']} | {totals['failed']} | {totals['errors']} "
        f"| {totals['skipped']} | {totals['duration_seconds']}s | {coverage} |",
        "",
    ]
    if summary.stages:
        lines += ["### Pipeline stages", "", "| Stage | Result |", "|---|---|"]
        for stage in summary.stages:
            mark = {"success": "✅", "failure": "❌", "skipped": "⏭️"}.get(stage.outcome, "⚠️")
            lines.append(f"| {stage.name} | {mark} {stage.outcome} |")
        lines.append("")
    if data["modules"]:
        lines += [
            "### Module-wise results",
            "",
            "| Module | Total | Passed | Failed | Errors | Skipped |",
            "|---|---:|---:|---:|---:|---:|",
        ]
        for module, counts in data["modules"].items():
            lines.append(
                f"| {module} | {counts['total']} | {counts['passed']} | {counts['failed']} "
                f"| {counts['error']} | {counts['skipped']} |"
            )
        lines.append("")
    if summary.report.failures:
        lines += ["### Failed test cases", ""]
        for case in summary.report.failures:
            lines += [
                f"<details><summary><code>{case.nodeid}</code> - {case.module}</summary>",
                "",
                "```",
                truncate(case.details or case.message, 3000),
                "```",
                "</details>",
                "",
            ]
    return "\n".join(lines)


def github_annotations(summary: RunSummary) -> list[str]:
    """``::error`` workflow commands so failures show up inline on the PR."""
    annotations = []
    for case in summary.report.failures:
        path = case.nodeid.split("::", 1)[0]
        message = first_line(case.message) or case.status
        message = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        annotations.append(
            f"::error file={path},title={case.module} - {case.name}::{truncate(message, 400)}"
        )
    for stage in summary.failed_stages:
        annotations.append(f"::error title=CI stage failed::{stage.name} failed")
    return annotations


def write_outputs(summary: RunSummary, out_dir: str | Path) -> dict[str, Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / "test-summary.json"
    md_path = out / "test-summary.md"
    json_path.write_text(json.dumps(summary.to_dict(), indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(summary), encoding="utf-8")
    return {"json": json_path, "markdown": md_path}
