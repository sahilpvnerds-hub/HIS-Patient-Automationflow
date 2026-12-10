"""The CI notify job runs `python -m qa.cli` with only requirements-qa.txt installed.

Regression: qa/junit.py imported defusedxml, but the notify job installed nothing, so the alert
step crashed with ModuleNotFoundError and no QA e-mail was sent.
"""

import ast
import re
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]


def _requirement_names(path: Path) -> set[str]:
    names = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line and not line.startswith("-"):
            names.add(re.split(r"[\[=<>!~; ]", line, maxsplit=1)[0].lower().replace("-", "_"))
    return names


def _third_party_imports() -> set[str]:
    found = set()
    for source in (ROOT / "qa").glob("*.py"):
        for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                modules = [node.module]
            else:
                continue
            for module in modules:
                top = module.split(".", 1)[0]
                if top not in sys.stdlib_module_names and top not in {"qa", "__future__"}:
                    found.add(top.lower())
    return found


def test_every_qa_third_party_import_is_in_requirements_qa():
    missing = _third_party_imports() - _requirement_names(ROOT / "requirements-qa.txt")
    assert not missing, f"Add to requirements-qa.txt: {sorted(missing)}"


def test_qa_package_does_not_import_django():
    assert "django" not in _third_party_imports()


def test_app_requirements_include_qa_requirements():
    lines = (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
    assert "-r requirements-qa.txt" in [line.strip() for line in lines]


def test_notify_job_installs_qa_requirements_before_running_the_cli():
    workflow = (ROOT / ".github" / "workflows" / "django-ci.yml").read_text(encoding="utf-8")
    notify = workflow.split("\n  notify:", 1)[1]
    install = notify.find("pip install -r requirements-qa.txt")
    assert install != -1, "notify job must install requirements-qa.txt"
    assert install < notify.find("python -m qa.cli alert")
