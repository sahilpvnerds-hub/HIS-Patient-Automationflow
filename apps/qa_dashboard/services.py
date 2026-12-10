import json
import logging
import urllib.request
from decimal import Decimal

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import Count

from apps.notifications.models import EmailNotificationLog
from apps.qa_dashboard.models import TestCaseRecord, TestRun
from qa.alerts import AlertContext
from qa.report import RunSummary, truncate

logger = logging.getLogger("his.qa")
GITHUB_API = "https://api.github.com"


@transaction.atomic
def ingest_summary(
    summary: RunSummary, context: AlertContext, source: str | None = None
) -> TestRun:
    report = summary.report
    run = TestRun.objects.create(
        source=source or context.source,
        status=summary.status,
        repository=context.repository,
        branch=context.branch,
        commit_sha=context.commit,
        author=context.author,
        workflow_url=context.run_url,
        event=context.event,
        total=report.total,
        passed=report.passed,
        failed=report.failed,
        errors=report.errors,
        skipped=report.skipped,
        duration_seconds=round(report.duration, 3),
        coverage_percent=Decimal(str(summary.coverage)) if summary.coverage is not None else None,
        stage_results=[{"name": s.name, "outcome": s.outcome} for s in summary.stages],
    )
    TestCaseRecord.objects.bulk_create(
        TestCaseRecord(
            run=run,
            nodeid=case.nodeid[:500],
            name=case.name[:255],
            module=case.module,
            status=case.status,
            duration_seconds=case.duration,
            message=truncate(case.message or case.details, 4000) if case.is_failure else "",
        )
        for case in report.cases
    )
    return run


def github_build_status() -> dict:
    """Latest GitHub Actions run of the CI workflow (cached), or the latest CI test run."""
    repo = settings.GITHUB_REPOSITORY
    if repo:
        cached = cache.get("qa:github-build-status")
        if cached:
            return cached
        url = (
            f"{GITHUB_API}/repos/{repo}/actions/workflows/"
            f"{settings.GITHUB_WORKFLOW_FILE}/runs?per_page=1"
        )
        request = urllib.request.Request(  # noqa: S310 - fixed https GitHub API URL
            url,
            headers={"Accept": "application/vnd.github+json", "User-Agent": "his-qa-dashboard"},
        )
        if settings.GITHUB_TOKEN:
            request.add_header("Authorization", f"Bearer {settings.GITHUB_TOKEN}")
        try:
            with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310  # nosec B310
                runs = json.loads(response.read().decode()).get("workflow_runs", [])
        except Exception as exc:
            logger.warning("GitHub build status unavailable: %s", exc)
            return {"source": "github", "available": False, "error": str(exc)[:200]}
        if runs:
            latest = runs[0]
            data = {
                "source": "github",
                "available": True,
                "status": latest.get("status"),
                "conclusion": latest.get("conclusion"),
                "branch": latest.get("head_branch"),
                "commit": latest.get("head_sha"),
                "event": latest.get("event"),
                "url": latest.get("html_url"),
                "updated_at": latest.get("updated_at"),
            }
            cache.set("qa:github-build-status", data, 120)
            return data
    latest_ci = TestRun.objects.filter(source=TestRun.Source.CI).first()
    if latest_ci is None:
        return {"source": "test_runs", "available": False, "error": "No CI runs recorded yet."}
    return {
        "source": "test_runs",
        "available": True,
        "status": "completed",
        "conclusion": "success" if latest_ci.status == TestRun.Status.PASSED else "failure",
        "branch": latest_ci.branch,
        "commit": latest_ci.commit_sha,
        "event": latest_ci.event,
        "url": latest_ci.workflow_url,
        "updated_at": latest_ci.created_at.isoformat(),
    }


def module_results(run: TestRun | None) -> list[dict]:
    if run is None:
        return []
    rows = run.cases.values("module", "status").annotate(n=Count("id"))
    modules: dict[str, dict] = {}
    for row in rows:
        bucket = modules.setdefault(
            row["module"],
            {
                "module": row["module"],
                "total": 0,
                "passed": 0,
                "failed": 0,
                "error": 0,
                "skipped": 0,
            },
        )
        bucket["total"] += row["n"]
        bucket[row["status"]] = bucket.get(row["status"], 0) + row["n"]
    for bucket in modules.values():
        bucket["status"] = "FAILED" if bucket["failed"] or bucket["error"] else "PASSED"
    return sorted(modules.values(), key=lambda b: b["module"])


def recent_failures(limit: int = 20) -> list[dict]:
    cases = (
        TestCaseRecord.objects.filter(status__in=["failed", "error"])
        .select_related("run")
        .order_by("-run__created_at", "nodeid")[:limit]
    )
    return [
        {
            "run_id": c.run_id,
            "nodeid": c.nodeid,
            "module": c.module,
            "status": c.status,
            "message": truncate(c.message, 500),
            "branch": c.run.branch,
            "commit": c.run.commit_sha,
            "occurred_at": c.run.created_at,
        }
        for c in cases
    ]


def alert_history(limit: int = 10) -> list[dict]:
    return list(
        EmailNotificationLog.objects.values(
            "id", "event_type", "status", "subject", "branch", "commit_sha", "created_at"
        )[:limit]
    )


def run_to_dict(run: TestRun | None) -> dict | None:
    if run is None:
        return None
    return {
        "id": run.id,
        "source": run.source,
        "status": run.status,
        "branch": run.branch,
        "commit": run.commit_sha,
        "author": run.author,
        "workflow_url": run.workflow_url,
        "total": run.total,
        "passed": run.passed,
        "failed": run.failed,
        "errors": run.errors,
        "skipped": run.skipped,
        "pass_rate": run.pass_rate,
        "duration_seconds": run.duration_seconds,
        "coverage_percent": (
            float(run.coverage_percent) if run.coverage_percent is not None else None
        ),
        "stage_results": run.stage_results,
        "created_at": run.created_at,
    }


def dashboard_summary() -> dict:
    latest = TestRun.objects.first()
    return {
        "latest_run": run_to_dict(latest),
        "latest_build_status": github_build_status(),
        "module_results": module_results(latest),
        "recent_failures": recent_failures(),
        "email_alerts": alert_history(),
        "trend": [
            {
                "id": r.id,
                "status": r.status,
                "pass_rate": r.pass_rate,
                "coverage_percent": float(r.coverage_percent) if r.coverage_percent else None,
                "created_at": r.created_at,
            }
            for r in TestRun.objects.all()[:10]
        ],
    }
