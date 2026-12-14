"""Run only the tests relevant to the files changed since a base ref (plus all critical tests).

    python scripts/run_tests_for_changes.py              # vs origin/main (falls back to main)
    python scripts/run_tests_for_changes.py --base HEAD~1
    python scripts/run_tests_for_changes.py --dry-run    # print the pytest command only

Shared code (apps/common, config, tests helpers, requirements) triggers the full suite.
"""

from __future__ import annotations

import argparse
import subprocess  # nosec B404 - fixed argument lists, no shell
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

APP_TESTS = {
    "accounts": ["tests/api/test_accounts.py", "tests/security", "tests/api/test_caching.py"],
    "patients": ["tests/api/test_patients.py", "tests/security/test_data_isolation.py"],
    "appointments": [
        "tests/api/test_appointments.py",
        "tests/api/test_caching.py",
        "tests/integration",
    ],
    "checkins": ["tests/api/test_checkins.py"],
    "consultations": ["tests/api/test_consultations.py"],
    "prescriptions": ["tests/api/test_prescriptions.py"],
    "laboratory": ["tests/api/test_laboratory.py"],
    "billing": ["tests/api/test_billing.py", "tests/unit/test_core_utilities.py"],
    "discharges": ["tests/api/test_discharges.py"],
    "workflow": [
        "tests/workflow",
        "tests/unit/test_workflow_state_machine.py",
        "tests/api/test_workflow_api.py",
        "tests/integration/test_outbox.py",  # log_activity writes the outbox event
    ],
    "notifications": ["tests/unit/test_notifications.py", "tests/unit/test_messaging_consumers.py"],
    "messaging": [
        "tests/unit/test_messaging_events.py",
        "tests/unit/test_messaging_consumers.py",
        "tests/integration/test_outbox.py",
        "tests/integration/test_messaging_live.py",
    ],
    "qa_dashboard": ["tests/api/test_qa_dashboard_api.py"],
}
FULL_SUITE_PREFIXES = (
    "apps/common/",
    "config/",
    "tests/conftest.py",
    "tests/helpers.py",
    "tests/factories.py",
    "tests/builders.py",
    "tests/contract.py",
    "tests/snapshots/",
    "requirements",
    "pytest.ini",
    "pyproject.toml",
)


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True, check=True  # nosec B603 B607
    ).stdout


def changed_files(base: str) -> list[str]:
    for ref in (base, "main", "master"):
        try:
            merge_base = git("merge-base", ref, "HEAD").strip()
            committed = git("diff", "--name-only", merge_base, "HEAD").split()
            break
        except subprocess.CalledProcessError:
            continue
    else:
        committed = []
    try:
        working = git("diff", "--name-only", "HEAD").split()
    except subprocess.CalledProcessError:  # no commits yet: compare against the index
        working = git("diff", "--name-only", "--cached").split()
    untracked = git("ls-files", "--others", "--exclude-standard").split()
    return sorted({f.replace("\\", "/") for f in committed + working + untracked})


def select_targets(files: list[str]) -> list[str] | None:
    """Return pytest targets, or None for 'run everything'."""
    targets: set[str] = set()
    for path in files:
        if path.startswith(FULL_SUITE_PREFIXES):
            return None
        if path.startswith("apps/"):
            app = path.split("/")[1]
            targets.update(APP_TESTS.get(app, []))
            targets.add("tests/workflow")  # every app participates in the patient journey
        elif path.startswith("qa/"):
            targets.update(["tests/unit/test_qa_reporting.py", "tests/unit/test_notifications.py"])
        elif path.startswith("tests/") and path.endswith(".py"):
            targets.add(path)
    return sorted(t for t in targets if (ROOT / t).exists())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    files = changed_files(args.base)
    print(f"{len(files)} changed file(s)")
    targets = select_targets(files)
    pytest = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    critical = [*pytest, "tests", "-m", "critical"]
    if targets is None:
        print("Shared code changed -> full suite")
        commands = [[*pytest, "tests"]]
    elif not targets:
        print("No mapped changes -> critical tests only")
        commands = [critical]
    else:
        # The changed areas, plus every critical test so core journeys are always protected.
        print("Targets: " + " ".join(targets))
        commands = [[*pytest, *targets], critical]

    if args.dry_run:
        for command in commands:
            print(" ".join(command))
        return 0
    codes = [subprocess.run(c, cwd=ROOT, check=False).returncode for c in commands]  # nosec B603
    return max(codes)


if __name__ == "__main__":
    sys.exit(main())
