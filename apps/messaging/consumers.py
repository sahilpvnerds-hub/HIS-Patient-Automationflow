"""Consumer registry and the broker-independent delivery decision.

``process_delivery`` contains every rule (idempotency, retry, dead-letter) and has no pika
code, so it is unit-tested without RabbitMQ; ``worker.EventWorker`` only applies its decision.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from django.conf import settings
from django.db import IntegrityError, transaction

from apps.messaging import handlers
from apps.messaging.models import ProcessedMessage

logger = logging.getLogger("his.messaging")

ACK, RETRY, DEAD = "ack", "retry", "dead"


@dataclass(frozen=True)
class Consumer:
    name: str
    bindings: tuple[str, ...]
    handler: Callable[[dict], None]
    description: str

    @property
    def queue(self) -> str:
        return f"{settings.MESSAGING_QUEUE_PREFIX}.{self.name}"

    @property
    def retry_queue(self) -> str:
        return f"{self.queue}.retry"

    @property
    def dead_queue(self) -> str:
        return f"{self.queue}.dead"


CONSUMERS: dict[str, Consumer] = {
    consumer.name: consumer
    for consumer in (
        Consumer(
            name="notifications",
            bindings=tuple(handlers.PATIENT_MESSAGES),
            handler=handlers.notify_patient,
            description="E-mails patients about bookings, changes, lab results, invoices.",
        ),
        Consumer(
            name="live_stats",
            bindings=("#",),
            handler=handlers.count_event,
            description="Counts every event per day in Valkey for the live dashboard.",
        ),
        Consumer(
            name="security_alerts",
            bindings=("security.#",),
            handler=handlers.alert_security_team,
            description="E-mails the security/QA team when an account is locked (AUD-09).",
        ),
    )
}


@dataclass(frozen=True)
class Outcome:
    action: str
    reason: str = ""
    duplicate: bool = False


def process_delivery(
    consumer: Consumer, body: bytes, *, attempt: int, max_attempts: int | None = None
) -> Outcome:
    max_attempts = max_attempts or settings.MESSAGING_MAX_ATTEMPTS
    try:
        event = json.loads(body)
        event_id = uuid.UUID(str(event["event_id"]))
        event_type = str(event["event_type"])
    except (ValueError, KeyError, TypeError) as exc:
        return Outcome(DEAD, f"Malformed message ({exc.__class__.__name__}).")

    if ProcessedMessage.objects.filter(consumer=consumer.name, event_id=event_id).exists():
        return Outcome(ACK, "Already processed.", duplicate=True)

    try:
        consumer.handler(event)
    except handlers.PermanentError as exc:
        logger.error("%s: permanent failure on %s %s: %s", consumer.name, event_type, event_id, exc)
        return Outcome(DEAD, f"PermanentError: {exc}"[:500])
    except Exception as exc:  # transient by default: DB blip, SMTP outage, ...
        reason = f"{exc.__class__.__name__}: {exc}"[:500]
        logger.warning(
            "%s: attempt %s/%s failed on %s %s: %s",
            consumer.name,
            attempt,
            max_attempts,
            event_type,
            event_id,
            reason,
        )
        return Outcome(DEAD if attempt >= max_attempts else RETRY, reason)

    try:
        with transaction.atomic():
            ProcessedMessage.objects.create(
                consumer=consumer.name, event_id=event_id, routing_key=event_type
            )
    except IntegrityError:
        return Outcome(ACK, "Processed concurrently by another worker.", duplicate=True)
    return Outcome(ACK)
