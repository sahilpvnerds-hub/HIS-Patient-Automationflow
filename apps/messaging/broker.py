"""RabbitMQ connection, topology and publishing (pika, AMQP 0-9-1).

Topology (declared idempotently by the relay, the workers and ``messaging_setup``)::

    his.events  (topic exchange, durable)
       | binding "appointment.*", "lab.completed", ...      | binding "#"        | "security.#"
       v                                                    v                    v
    his.notifications  --(x-delivery-limit / poison)-->  his.notifications.dead
       ^      |  worker: transient failure -> republish
       |      v
       +-- his.notifications.retry  (x-message-ttl, then dead-letters back to the main queue)

Every queue is a *quorum* queue: replicated across the RabbitMQ 3-node cluster named in the
SOW (it also runs on a single local node), so losing one node loses no messages.
"""

from __future__ import annotations

import json
import time

import pika
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

# A message that crashes the worker before it can ack is redelivered at most this many times
# by RabbitMQ itself, then moved to the dead-letter queue (protects against poison messages).
DELIVERY_LIMIT = 10
APP_ID = "his-patient-flow"
ATTEMPT_HEADER = "x-his-attempt"
ERROR_HEADER = "x-his-last-error"


def connection_parameters(url: str | None = None, *, timeout: float | None = None):
    url = url or settings.RABBITMQ_URL
    if not url:
        raise ImproperlyConfigured("RABBITMQ_URL is not set; messaging needs a RabbitMQ server.")
    params = pika.URLParameters(url)
    if timeout is not None:
        params.socket_timeout = timeout
        params.stack_timeout = timeout
        params.blocked_connection_timeout = timeout
        params.connection_attempts = 1
    return params


def connect(url: str | None = None, *, timeout: float | None = None) -> pika.BlockingConnection:
    return pika.BlockingConnection(connection_parameters(url, timeout=timeout))


def quorum_args(**extra) -> dict:
    return {"x-queue-type": "quorum", **extra}


def declare_topology(channel, consumers=None) -> None:
    """Declare the exchange and, for each consumer, its main, retry and dead-letter queues."""
    if consumers is None:
        from apps.messaging.consumers import CONSUMERS

        consumers = CONSUMERS.values()
    channel.exchange_declare(settings.MESSAGING_EXCHANGE, exchange_type="topic", durable=True)
    for consumer in consumers:
        channel.queue_declare(consumer.dead_queue, durable=True, arguments=quorum_args())
        channel.queue_declare(
            consumer.retry_queue,
            durable=True,
            arguments=quorum_args(
                **{
                    "x-message-ttl": settings.MESSAGING_RETRY_DELAY_SECONDS * 1000,
                    "x-dead-letter-exchange": "",
                    "x-dead-letter-routing-key": consumer.queue,
                    "x-dead-letter-strategy": "at-least-once",
                    "x-overflow": "reject-publish",
                }
            ),
        )
        channel.queue_declare(
            consumer.queue,
            durable=True,
            arguments=quorum_args(
                **{
                    "x-dead-letter-exchange": "",
                    "x-dead-letter-routing-key": consumer.dead_queue,
                    "x-dead-letter-strategy": "at-least-once",
                    "x-overflow": "reject-publish",
                    "x-delivery-limit": DELIVERY_LIMIT,
                }
            ),
        )
        for key in consumer.bindings:
            channel.queue_bind(consumer.queue, settings.MESSAGING_EXCHANGE, routing_key=key)


def message_properties(
    *, message_id: str, event_type: str, headers: dict | None = None, timestamp: int | None = None
) -> pika.BasicProperties:
    return pika.BasicProperties(
        content_type="application/json",
        delivery_mode=pika.DeliveryMode.Persistent,  # survives a broker restart
        message_id=message_id,
        type=event_type,
        timestamp=timestamp or int(time.time()),
        app_id=APP_ID,
        headers=headers or {},
    )


class EventPublisher:
    """Publishes domain events with publisher confirms (the broker acknowledges each one)."""

    def __init__(self, connection: pika.BlockingConnection):
        self.connection = connection
        self.channel = connection.channel()
        self.channel.confirm_delivery()

    @classmethod
    def connect(cls, url: str | None = None) -> EventPublisher:
        publisher = cls(connect(url))
        declare_topology(publisher.channel)
        return publisher

    def publish(self, routing_key: str, payload: dict, *, message_id: str) -> None:
        # With confirms enabled this blocks until RabbitMQ has the message, and raises
        # (NackError / connection errors) if it does not. mandatory=False: an event nobody
        # subscribes to yet is valid in publish/subscribe and must not block the outbox.
        self.channel.basic_publish(
            exchange=settings.MESSAGING_EXCHANGE,
            routing_key=routing_key,
            body=json.dumps(payload, separators=(",", ":")).encode(),
            properties=message_properties(message_id=message_id, event_type=routing_key),
        )

    def sleep(self, seconds: float) -> None:
        """Wait while still answering broker heartbeats."""
        self.connection.sleep(seconds)

    def close(self) -> None:
        if self.connection.is_open:
            self.connection.close()
