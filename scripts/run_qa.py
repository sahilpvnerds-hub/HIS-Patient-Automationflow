"""Run the full CI quality gate locally - the same stages as .github/workflows/django-ci.yml.

    python scripts/run_qa.py                 # all stages
    python scripts/run_qa.py --fast          # skip bandit and coverage threshold
    python scripts/run_qa.py --alert         # also e-mail the result (SMTP_* env vars)
    python scripts/run_qa.py --ingest        # also store the run in the QA dashboard database

Every stage runs even if an earlier one fails; the exit code is non-zero if any stage failed.
"""

from __future__ import annotations

import argparse
import os
import subprocess  # nosec B404 - fixed argument lists, no shell
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports"
PY = sys.executable
COVERAGE_MIN = os.environ.get("COVERAGE_MIN", "85")

TEST_GROUPS = [
    ("API Tests", "api", ["tests/api"]),
    ("Workflow Tests", "workflow", ["tests/workflow", "tests/integration"]),
    ("Security Tests", "security", ["tests/security"]),
    ("Unit Tests", "unit", ["tests/unit"]),
]


def run(name: str, args: list[str], env: dict | None = None) -> str:
    print(f"\n=== {name} ===", flush=True)
    started = time.monotonic()
    result = subprocess.run(args, cwd=ROOT, env=env, check=False)  # nosec B603
    outcome = "success" if result.returncode == 0 else "failure"
    print(f"--- {name}: {outcome.upper()} ({time.monotonic() - started:.1f}s)")
    return outcome


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--fast", action="store_true")
    parser.add_argument("--alert", action="store_true", help="send the QA e-mail via qa.cli")
    parser.add_argument("--ingest", action="store_true", help="record results in the dashboard DB")
    args = parser.parse_args()

    REPORTS.mkdir(exist_ok=True)
    for old in REPORTS.glob("junit-*.xml"):
        old.unlink()
    (ROOT / ".coverage").unlink(missing_ok=True)

    test_env = {**os.environ, "DJANGO_SETTINGS_MODULE": "config.settings.test"}
    stages: dict[str, str] = {}
    stages["Django System Check"] = run(
        "Django system check", [PY, "manage.py", "check", "--fail-level", "WARNING"]
    )
    stages["Migrations Check"] = run(
        "Migrations check", [PY, "manage.py", "makemigrations", "--check", "--dry-run"]
    )
    stages["Ruff Lint"] = run("Ruff", [PY, "-m", "ruff", "check", "."])
    stages["Black Formatting"] = run("Black", [PY, "-m", "black", "--check", "."])
    if not args.fast:
        stages["Bandit Security Scan"] = run(
            "Bandit",
            [PY, "-m", "bandit", "-c", "pyproject.toml", "-r", "apps", "config", "qa", "-q"],
        )

    for index, (stage, slug, paths) in enumerate(TEST_GROUPS):
        cov = ["--cov", "--cov-branch", "--cov-report="] + (["--cov-append"] if index else [])
        stages[stage] = run(
            stage,
            [
                PY,
                "-m",
                "pytest",
                *paths,
                "-p",
                "no:cacheprovider",
                "-q",
                *cov,
                f"--junitxml=reports/junit-{slug}.xml",
            ],
            env=test_env,
        )

    run("Coverage XML", [PY, "-m", "coverage", "xml", "-o", "reports/coverage.xml", "-q"])
    if not args.fast:
        stages["Coverage Threshold"] = run(
            f"Coverage >= {COVERAGE_MIN}%",
            [PY, "-m", "coverage", "report", "--skip-covered", f"--fail-under={COVERAGE_MIN}"],
        )

    stage_args = [
        arg for name, outcome in stages.items() for arg in ("--stage", f"{name}={outcome}")
    ]
    common = ["--junit", "reports/junit-*.xml", "--coverage", "reports/coverage.xml", *stage_args]
    run("Summary", [PY, "-m", "qa.cli", "summary", *common, "--out-dir", "reports"])
    if args.alert:
        run(
            "QA alert e-mail",
            [
                PY,
                "-m",
                "qa.cli",
                "alert",
                *common,
                "--out-dir",
                "reports",
                "--state-file",
                ".qa-state/alert-state.json",
            ],
        )
    if args.ingest:
        run(
            "Dashboard ingest",
            [
                PY,
                "manage.py",
                "ingest_test_results",
                "--source",
                "LOCAL",
                "--junit",
                "reports/junit-*.xml",
                "--coverage",
                "reports/coverage.xml",
                *stage_args,
            ],
        )

    failed = [name for name, outcome in stages.items() if outcome != "success"]
    print("\n" + ("ALL STAGES PASSED" if not failed else "FAILED STAGES: " + ", ".join(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
