from django.core.management.base import BaseCommand, CommandError

from apps.notifications.models import EmailNotificationLog
from apps.notifications.services import send_test_email


class Command(BaseCommand):
    help = "Send a test email through the configured SMTP server."

    def add_arguments(self, parser):
        parser.add_argument("--to", nargs="*", default=None)

    def handle(self, *args, **options):
        log = send_test_email(options["to"])
        if log.status != EmailNotificationLog.Status.SENT:
            raise CommandError(f"Test email {log.status}: {log.error_message}")
        self.stdout.write(self.style.SUCCESS(f"Test email sent to {log.recipients}"))
