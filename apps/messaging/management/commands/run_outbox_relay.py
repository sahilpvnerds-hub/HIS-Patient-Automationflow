import logging
import signal
import time

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections
from pika.exceptions import AMQPError

from apps.messaging.broker import EventPublisher
from apps.messaging.relay import relay_batch

logger = logging.getLogger("his.messaging")


class Command(BaseCommand):
    help = "Publish committed outbox events to RabbitMQ (runs until stopped)."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="publish what is due, then exit")
        parser.add_argument("--batch-size", type=int, default=settings.OUTBOX_RELAY_BATCH_SIZE)
        parser.add_argument(
            "--poll-interval", type=float, default=settings.OUTBOX_RELAY_POLL_SECONDS
        )

    def handle(self, *args, **options):
        self.stopping = False
        signal.signal(signal.SIGTERM, self._stop)
        signal.signal(signal.SIGINT, self._stop)
        delay = 1
        while not self.stopping:
            try:
                publisher = EventPublisher.connect()
            except (AMQPError, OSError) as exc:
                if options["once"]:
                    raise
                logger.warning("RabbitMQ unreachable (%r); retrying in %ss", exc, delay)
                time.sleep(delay)
                delay = min(delay * 2, 10)
                continue
            delay = 1
            self.stdout.write(self.style.SUCCESS("Outbox relay connected to RabbitMQ"))
            try:
                total = self._pump(publisher, options)
            finally:
                publisher.close()
            if options["once"]:
                self.stdout.write(f"Published {total} event(s)")
                return

    def _pump(self, publisher, options) -> int:
        total = 0
        while not self.stopping:
            close_old_connections()
            result = relay_batch(publisher, batch_size=options["batch_size"])
            total += result.published
            if result.error:
                logger.warning("Reconnecting after publish failure: %s", result.error)
                return total
            if options["once"] and result.published < options["batch_size"]:
                return total
            if result.published == 0:
                publisher.sleep(options["poll_interval"])  # keeps heartbeats flowing
        return total

    def _stop(self, *_args):
        self.stopping = True
