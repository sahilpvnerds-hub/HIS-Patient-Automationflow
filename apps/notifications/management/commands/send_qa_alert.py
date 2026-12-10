from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.notifications.models import EmailNotificationLog
from apps.notifications.services import send_qa_alert
from apps.qa_dashboard.services import ingest_summary
from qa.alerts import AlertContext, build_alert
from qa.cli import expand_paths, parse_stages
from qa.junit import parse_coverage, parse_junit
from qa.report import RunSummary


class Command(BaseCommand):
    help = (
        "Parse test reports, record the run in the QA dashboard and email an alert "
        "(Django SMTP settings) when tests or pipeline stages failed."
    )

    def add_arguments(self, parser):
        parser.add_argument("--junit", nargs="*", default=[])
        parser.add_argument("--coverage", default=None)
        parser.add_argument("--stage", action="append", default=[], help='"Name=outcome"')
        parser.add_argument("--to", nargs="*", default=None, help="Override recipients")
        parser.add_argument("--send-success", action="store_true")
        parser.add_argument("--force", action="store_true", help="Ignore de-duplication")
        parser.add_argument("--no-ingest", action="store_true")

    def handle(self, *args, **options):
        summary = RunSummary(
            report=parse_junit(expand_paths(options["junit"])),
            coverage=parse_coverage(options["coverage"]),
            stages=parse_stages(options["stage"]),
        )
        context = AlertContext.from_github_env()
        if not options["no_ingest"] and summary.report.total:
            run = ingest_summary(summary, context)
            self.stdout.write(f"Recorded test run #{run.pk} ({run.status}).")
        alert = build_alert(summary, context)
        self.stdout.write(f"Status: {alert.status} | Subject: {alert.subject}")
        send_success = options["send_success"] or settings.ALERT_SEND_SUCCESS
        if alert.status != "FAILED" and not send_success:
            self.stdout.write(self.style.SUCCESS("No failures - alert not required."))
            return
        log = send_qa_alert(
            alert, context=context, recipients=options["to"], force=options["force"]
        )
        message = f"Email {log.status} to {log.recipients or '-'} {log.error_message}".strip()
        if log.status == EmailNotificationLog.Status.FAILED:
            raise CommandError(message)
        self.stdout.write(self.style.SUCCESS(message))
