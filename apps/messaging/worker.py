"""Long-running RabbitMQ consumer process (``manage.py run_event_worker``)."""

from __future__ import annotations

import contextlib
import logging
import time
from functools import partial

import pika
from django.conf import settings
from django.db import close_old_connections
from pika.exceptions import AMQPConnectionError, AMQPError

from apps.messaging.broker import (
    ATTEMPT_HEADER,
    ERROR_HEADER,
    connect,
    declare_topology,
    message_properties,
)
from apps.messaging.consumers import CONSUMERS, DEAD, RETRY, Consumer, process_delivery

logger = logging.getLogger("his.messaging")


def attempt_of(properties) -> int:
    try:
        return max(int((properties.headers or {}).get(ATTEMPT_HEADER, 1)), 1)
    except (TypeError, ValueError):
        return 1


def forwarded_properties(properties, *, attempt: int, error: str) -> pika.BasicProperties:
    headers = dict(properties.headers or {})
    headers[ATTEMPT_HEADER] = attempt
    headers[ERROR_HEADER] = error[:500]
    return message_properties(
        message_id=properties.message_id or "",
        event_type=properties.type or "",
        headers=headers,
        timestamp=properties.timestamp,
    )


class EventWorker:
    def __init__(self, consumers: list[Consumer] | None = None, *, prefetch: int | None = None):
        self.consumers = consumers or list(CONSUMERS.values())
        self.prefetch = prefetch or settings.MESSAGING_PREFETCH
        self.connection = None
        self.channel = None
        self.stopping = False
        self.handled = 0

    def on_message(self, consumer: Consumer, channel, method, properties, body: bytes) -> None:
        close_old_connections()  # long-running process: never reuse a dead DB connection
        attempt = attempt_of(properties)
        outcome = process_delivery(consumer, body, attempt=attempt)
        if outcome.action == RETRY:
            channel.basic_publish(
                "",
                consumer.retry_queue,
                body,
                forwarded_properties(properties, attempt=attempt + 1, error=outcome.reason),
                mandatory=True,
            )
        elif outcome.action == DEAD:
            channel.basic_publish(
                "",
                consumer.dead_queue,
                body,
                forwarded_properties(properties, attempt=attempt, error=outcome.reason),
                mandatory=True,
            )
            logger.error(
                "%s: message %s dead-lettered: %s",
                consumer.name,
                properties.message_id,
                outcome.reason,
            )
        # The retry/dead copy is confirmed by the broker before the original is acknowledged.
        channel.basic_ack(method.delivery_tag)
        self.handled += 1
        close_old_connections()

    def _consume_once(self) -> None:
        self.connection = connect()
        self.channel = self.connection.channel()
        self.channel.confirm_delivery()
        self.channel.basic_qos(prefetch_count=self.prefetch)
        declare_topology(self.channel)
        for consumer in self.consumers:
            self.channel.basic_consume(consumer.queue, partial(self.on_message, consumer))
        logger.info("Worker consuming from %s", ", ".join(c.queue for c in self.consumers))
        self.channel.start_consuming()

    def run(self) -> None:
        delay = 1
        while not self.stopping:
            try:
                self._consume_once()
                delay = 1
            except (AMQPConnectionError, AMQPError, OSError) as exc:
                if self.stopping:
                    break
                logger.warning("Broker connection lost (%r); reconnecting in %ss", exc, delay)
                time.sleep(delay)
                delay = min(delay * 2, 10)
            finally:
                if self.connection is not None and self.connection.is_open:
                    with contextlib.suppress(AMQPError):  # already closing
                        self.connection.close()

    def stop(self, *_args) -> None:
        self.stopping = True
        if self.connection is not None and self.connection.is_open and self.channel is not None:
            self.connection.add_callback_threadsafe(self.channel.stop_consuming)
