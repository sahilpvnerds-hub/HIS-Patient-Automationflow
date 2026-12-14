from django.core.management.base import BaseCommand

from apps.messaging.broker import ATTEMPT_HEADER, connect, message_properties
from apps.messaging.consumers import CONSUMERS


class Command(BaseCommand):
    help = (
        "Move messages from a consumer's dead-letter queue back to its main queue "
        "(after the cause, e.g. an SMTP outage, has been fixed)."
    )

    def add_arguments(self, parser):
        parser.add_argument("consumer", choices=sorted(CONSUMERS))
        parser.add_argument("--limit", type=int, default=None, help="move at most N messages")

    def handle(self, *args, **options):
        consumer = CONSUMERS[options["consumer"]]
        connection = connect()
        channel = connection.channel()
        channel.confirm_delivery()
        moved = 0
        try:
            while options["limit"] is None or moved < options["limit"]:
                method, properties, body = channel.basic_get(consumer.dead_queue, auto_ack=False)
                if method is None:
                    break
                headers = dict(properties.headers or {})
                headers[ATTEMPT_HEADER] = 1
                headers["x-his-replayed"] = int(headers.get("x-his-replayed", 0)) + 1
                channel.basic_publish(
                    "",
                    consumer.queue,
                    body,
                    message_properties(
                        message_id=properties.message_id or "",
                        event_type=properties.type or "",
                        headers=headers,
                        timestamp=properties.timestamp,
                    ),
                    mandatory=True,
                )
                channel.basic_ack(method.delivery_tag)
                moved += 1
        finally:
            connection.close()
        self.stdout.write(
            self.style.SUCCESS(
                f"Moved {moved} message(s) {consumer.dead_queue} -> {consumer.queue}"
            )
        )
