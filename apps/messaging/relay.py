"""Outbox relay: moves committed events from PostgreSQL to RabbitMQ.

Delivery is *at least once*: if the relay publishes an event and then crashes before marking
it published, the event is published again on restart. Consumers are idempotent (inbox table),
so a duplicate is harmless; a lost event is not possible.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.messaging.models import OutboxEvent

logger = logging.getLogger("his.messaging")


@dataclass
class RelayResult:
    published: int = 0
    failed: int = 0
    error: str = ""


def backoff_seconds(attempts: int) -> int:
    """1, 2, 4, 8 ... seconds, capped (OUTBOX_MAX_BACKOFF_SECONDS)."""
    return min(2 ** max(attempts - 1, 0), settings.OUTBOX_MAX_BACKOFF_SECONDS)


def relay_batch(publisher, *, batch_size: int | None = None) -> RelayResult:
    """Publish due PENDING events in id order; stop at the first broker failure.

    Rows are locked with ``SELECT ... FOR UPDATE SKIP LOCKED`` so several relay processes can
    run side by side (high availability) without publishing the same row concurrently.
    """
    batch_size = batch_size or settings.OUTBOX_RELAY_BATCH_SIZE
    result = RelayResult()
    now = timezone.now()
    with transaction.atomic():
        due = list(
            OutboxEvent.objects.select_for_update(skip_locked=True)
            .filter(status=OutboxEvent.Status.PENDING, next_attempt_at__lte=now)
            .order_by("id")[:batch_size]
        )
        published_ids = []
        for event in due:
            try:
                publisher.publish(event.routing_key, event.payload, message_id=str(event.event_id))
            except Exception as exc:  # any broker/network failure: retry this row later
                event.attempts += 1
                event.last_error = f"{exc.__class__.__name__}: {exc}"[:2000]
                event.next_attempt_at = now + timedelta(seconds=backoff_seconds(event.attempts))
                event.save(update_fields=["attempts", "last_error", "next_attempt_at"])
                result.failed = 1
                result.error = event.last_error
                logger.warning(
                    "Outbox publish failed for %s (attempt %s): %s",
                    event.event_id,
                    event.attempts,
                    event.last_error,
                )
                break  # keep order; the caller reconnects before trying again
            published_ids.append(event.pk)
        if published_ids:
            OutboxEvent.objects.filter(pk__in=published_ids).update(
                status=OutboxEvent.Status.PUBLISHED, published_at=timezone.now(), last_error=""
            )
            result.published = len(published_ids)
    if result.published:
        logger.info("Outbox relay published %s event(s)", result.published)
    return result
