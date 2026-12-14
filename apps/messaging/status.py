"""One place that reports the health of outbox, RabbitMQ queues and the Valkey cache."""

from __future__ import annotations

import uuid

from django.conf import settings
from django.core.cache import caches
from django.db.models import Min
from django.utils import timezone
from pika.exceptions import AMQPError, ChannelClosedByBroker

from apps.messaging.broker import connect
from apps.messaging.consumers import CONSUMERS
from apps.messaging.models import OutboxEvent, ProcessedMessage

Status = OutboxEvent.Status


def outbox_summary() -> dict:
    pending = OutboxEvent.objects.filter(status=Status.PENDING)
    oldest = pending.aggregate(oldest=Min("created_at"))["oldest"]
    return {
        "pending": pending.count(),
        "pending_with_errors": pending.exclude(last_error="").count(),
        "published": OutboxEvent.objects.filter(status=Status.PUBLISHED).count(),
        "oldest_pending_seconds": (
            round((timezone.now() - oldest).total_seconds(), 1) if oldest else None
        ),
        "processed_by_consumer": {
            name: ProcessedMessage.objects.filter(consumer=name).count() for name in CONSUMERS
        },
    }


def _queue_depth(connection, name: str) -> dict:
    channel = connection.channel()
    try:
        frame = channel.queue_declare(name, passive=True)
        return {
            "messages": frame.method.message_count,
            "consumers": frame.method.consumer_count,
        }
    except ChannelClosedByBroker:
        return {"messages": None, "consumers": None, "missing": True}
    finally:
        if channel.is_open:
            channel.close()


def broker_summary(timeout: float = 3.0) -> dict:
    if not settings.RABBITMQ_URL:
        return {"configured": False, "reachable": False}
    try:
        connection = connect(timeout=timeout)
    except (AMQPError, OSError) as exc:
        return {"configured": True, "reachable": False, "error": exc.__class__.__name__}
    try:
        queues = {}
        for consumer in CONSUMERS.values():
            for name in (consumer.queue, consumer.retry_queue, consumer.dead_queue):
                queues[name] = _queue_depth(connection, name)
        return {
            "configured": True,
            "reachable": True,
            "exchange": settings.MESSAGING_EXCHANGE,
            "queues": queues,
        }
    finally:
        if connection.is_open:
            connection.close()


def cache_summary() -> dict:
    cache = caches["default"]  # the backend itself, not the module-level proxy
    backend = cache.__class__.__name__
    probe_key = f"status-probe:{uuid.uuid4().hex}"
    cache.set(probe_key, "ok", 10)
    round_trip = cache.get(probe_key) == "ok"
    cache.delete(probe_key)
    summary = {"backend": backend, "shared": backend != "LocMemCache", "round_trip": round_trip}
    if hasattr(cache, "ping"):
        summary["ping"] = cache.ping()
    return summary


def full_status() -> dict:
    return {
        "checked_at": timezone.now().isoformat(),
        "outbox": outbox_summary(),
        "broker": broker_summary(),
        "cache": cache_summary(),
        "consumers": {
            name: {"queue": c.queue, "bindings": list(c.bindings), "description": c.description}
            for name, c in CONSUMERS.items()
        },
    }
