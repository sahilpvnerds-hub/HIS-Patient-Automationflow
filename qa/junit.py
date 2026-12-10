"""Parse pytest JUnit XML (and coverage.py XML) reports."""

from __future__ import annotations

# Reports can arrive from outside the CI job (the QA ingest API accepts uploads), so all
# parsing goes through defusedxml, which rejects entity-expansion / external-entity attacks.
import xml.etree.ElementTree as ET  # nosec B405 - used only for the Element type hint
from dataclasses import asdict, dataclass, field
from pathlib import Path

from defusedxml.ElementTree import parse as safe_parse

from qa.modules import module_for

PASSED, FAILED, ERROR, SKIPPED = "passed", "failed", "error", "skipped"


@dataclass
class TestCaseResult:
    __test__ = False  # not a pytest test class

    name: str
    classname: str
    status: str
    duration: float = 0.0
    message: str = ""
    details: str = ""
    file: str = ""
    suite: str = ""

    @property
    def nodeid(self) -> str:
        parts = self.classname.split(".")
        module_idx = next(
            (i for i, part in enumerate(parts) if part.startswith("test_")), len(parts) - 1
        )
        path = "/".join(parts[: module_idx + 1]) + ".py"
        tail = parts[module_idx + 1 :]
        return "::".join([path, *tail, self.name])

    @property
    def module(self) -> str:
        return module_for(self.nodeid)

    @property
    def is_failure(self) -> bool:
        return self.status in (FAILED, ERROR)

    def to_dict(self) -> dict:
        data = asdict(self)
        data.update(nodeid=self.nodeid, module=self.module)
        return data


@dataclass
class TestReport:
    __test__ = False  # not a pytest test class

    cases: list[TestCaseResult] = field(default_factory=list)
    duration: float = 0.0
    sources: list[str] = field(default_factory=list)

    def count(self, status: str) -> int:
        return sum(1 for c in self.cases if c.status == status)

    @property
    def total(self) -> int:
        return len(self.cases)

    @property
    def passed(self) -> int:
        return self.count(PASSED)

    @property
    def failed(self) -> int:
        return self.count(FAILED)

    @property
    def errors(self) -> int:
        return self.count(ERROR)

    @property
    def skipped(self) -> int:
        return self.count(SKIPPED)

    @property
    def failures(self) -> list[TestCaseResult]:
        return [c for c in self.cases if c.is_failure]

    @property
    def success(self) -> bool:
        return self.total > 0 and not self.failures

    def by_module(self) -> dict[str, dict[str, int]]:
        modules: dict[str, dict[str, int]] = {}
        for case in self.cases:
            bucket = modules.setdefault(
                case.module, {"total": 0, PASSED: 0, FAILED: 0, ERROR: 0, SKIPPED: 0}
            )
            bucket["total"] += 1
            bucket[case.status] += 1
        return dict(sorted(modules.items()))


def _case_from_element(element: ET.Element, suite: str) -> TestCaseResult:
    status, message, details = PASSED, "", ""
    for tag, case_status in (("failure", FAILED), ("error", ERROR), ("skipped", SKIPPED)):
        child = element.find(tag)
        if child is not None:
            status = case_status
            message = (child.get("message") or "").strip()
            details = (child.text or "").strip()
            break
    return TestCaseResult(
        name=element.get("name", ""),
        classname=element.get("classname", ""),
        status=status,
        duration=float(element.get("time") or 0),
        message=message,
        details=details,
        file=element.get("file", ""),
        suite=suite,
    )


def parse_junit(paths: list[str | Path]) -> TestReport:
    """Merge one or more JUnit XML files into a single report (missing files are skipped)."""
    report = TestReport()
    for raw_path in paths:
        path = Path(raw_path)
        if not path.is_file():
            continue
        root = safe_parse(path).getroot()
        suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
        for suite in suites:
            report.duration += float(suite.get("time") or 0)
            for element in suite.iter("testcase"):
                report.cases.append(_case_from_element(element, suite.get("name", path.stem)))
        report.sources.append(str(path))
    return report


def parse_coverage(path: str | Path | None) -> float | None:
    """Return line coverage percentage from a coverage.py XML report."""
    if not path or not Path(path).is_file():
        return None
    root = safe_parse(path).getroot()
    rate = root.get("line-rate")
    return round(float(rate) * 100, 2) if rate is not None else None
