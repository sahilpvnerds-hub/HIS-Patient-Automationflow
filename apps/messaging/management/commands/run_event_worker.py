import signal

from django.core.management.base import BaseCommand, CommandError

from apps.messaging.consumers import CONSUMERS
from apps.messaging.worker import EventWorker


class Command(BaseCommand):
    help = "Consume domain events from RabbitMQ (notifications, live stats, security alerts)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--consumer",
            action="append",
            choices=sorted(CONSUMERS),
            help="consumer(s) to run; default: all of them",
        )
        parser.add_argument("--prefetch", type=int, default=None)

    def handle(self, *args, **options):
        names = options["consumer"] or sorted(CONSUMERS)
        unknown = set(names) - set(CONSUMERS)
        if unknown:  # pragma: no cover - argparse choices already prevent this
            raise CommandError(f"Unknown consumer(s): {', '.join(sorted(unknown))}")
        worker = EventWorker([CONSUMERS[n] for n in names], prefetch=options["prefetch"])
        signal.signal(signal.SIGTERM, worker.stop)
        signal.signal(signal.SIGINT, worker.stop)
        self.stdout.write(self.style.SUCCESS(f"Event worker starting: {', '.join(names)}"))
        worker.run()
        self.stdout.write(f"Event worker stopped after {worker.handled} message(s)")
