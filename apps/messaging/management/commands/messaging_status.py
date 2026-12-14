import json

from django.core.management.base import BaseCommand

from apps.messaging.broker import connect, declare_topology
from apps.messaging.status import full_status


class Command(BaseCommand):
    help = "Show outbox, RabbitMQ queue and Valkey cache status (optionally declare queues)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--setup", action="store_true", help="declare the exchange and all queues first"
        )

    def handle(self, *args, **options):
        if options["setup"]:
            connection = connect()
            try:
                declare_topology(connection.channel())
            finally:
                connection.close()
            self.stdout.write(self.style.SUCCESS("RabbitMQ exchange and queues declared"))
        self.stdout.write(json.dumps(full_status(), indent=2, default=str))
