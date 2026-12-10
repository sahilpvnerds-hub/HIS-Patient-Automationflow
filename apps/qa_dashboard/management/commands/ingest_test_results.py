from django.core.management.base import BaseCommand

from apps.qa_dashboard.services import ingest_summary
from qa.alerts import AlertContext
from qa.cli import expand_paths, parse_stages
from qa.junit import parse_coverage, parse_junit
from qa.report import RunSummary


class Command(BaseCommand):
    help = "Store JUnit/coverage results in the QA dashboard database."

    def add_arguments(self, parser):
        parser.add_argument("--junit", nargs="+", required=True)
        parser.add_argument("--coverage", default=None)
        parser.add_argument("--stage", action="append", default=[])
        parser.add_argument("--source", default=None, choices=["LOCAL", "CI", "API"])

    def handle(self, *args, **options):
        summary = RunSummary(
            report=parse_junit(expand_paths(options["junit"])),
            coverage=parse_coverage(options["coverage"]),
            stages=parse_stages(options["stage"]),
        )
        context = AlertContext.from_github_env()
        run = ingest_summary(summary, context, source=options["source"])
        self.stdout.write(
            self.style.SUCCESS(
                f"Ingested run #{run.pk}: {run.status} {run.passed}/{run.total} passed, "
                f"coverage={run.coverage_percent}"
            )
        )
