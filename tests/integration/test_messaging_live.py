"""End-to-end against REAL RabbitMQ and Valkey servers (marker ``broker``).

Runs when RABBITMQ_URL and VALKEY_URL point at running servers (docker compose locally,
service containers in CI). Without them the tests are skipped, unless HIS_REQUIRE_BROKER=1
(set in CI) turns the missing servers into a failure, so CI can never pass by skipping.

Isolation: every test run uses its own exchange, queue prefix and cache key prefix, and
deletes exactly what it created. Nothing is ever flushed, so a shared dev server is safe.
"""

import json
import os
import time
import uuid
from datetime import time as clock
from io import StringIO
from unittest import mock

import pytest
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.test import override_settings

from apps.messaging.broker import ATTEMPT_HEADER, EventPublisher, connect
from apps.messaging.consumers import CONSUMERS
from apps.messaging.handlers import live_stats
from apps.messaging.models import OutboxEvent, ProcessedMessage
from apps.messaging.relay import relay_batch
from apps.messaging.worker import EventWorker
from apps.notifications.models import EmailNotificationLog
from tests.builders import book
from tests.constants import TOMORROW
from tests.helpers import ok

RABBITMQ_URL = os.environ.get("RABBITMQ_URL", "")
VALKEY_URL = os.environ.get("VALKEY_URL", "")
REQUIRED = os.environ.get("HIS_REQUIRE_BROKER") == "1"

pytestmark = [pytest.mark.integration, pytest.mark.broker]

NOTIFY = CONSUMERS["notifications"]
SMTP_DOWN = mock.patch(
    "django.core.mail.backends.locmem.EmailBackend.send_messages",
    side_effect=OSError("SMTP server unreachable"),
)


def _require(name: str, url: str) -> None:
    if url:
        return
    message = f"{name} is not set: start RabbitMQ/Valkey (docker compose up) to run live tests"
    if REQUIRED:
        pytest.fail(message)
    pytest.skip(message)


# --- RabbitMQ ---------------------------------------------------------------------------
@pytest.fixture
def broker(settings):
    _require("RABBITMQ_URL", RABBITMQ_URL)
    run = uuid.uuid4().hex[:8]
    settings.RABBITMQ_URL = RABBITMQ_URL
    settings.MESSAGING_EXCHANGE = f"his-test-{run}.events"
    settings.MESSAGING_QUEUE_PREFIX = f"his-test-{run}"
    settings.MESSAGING_RETRY_DELAY_SECONDS = 1
    settings.MESSAGING_MAX_ATTEMPTS = 2
    publisher = EventPublisher.connect()  # declares the exchange and all queues
    connection = connect()
    channel = connection.channel()
    channel.confirm_delivery()
    try:
        yield channel, publisher
    finally:
        publisher.close()
        if channel.is_closed:
            channel = connection.channel()
        for consumer in CONSUMERS.values():
            for queue in (consumer.queue, consumer.retry_queue, consumer.dead_queue):
                channel.queue_delete(queue)
        channel.exchange_delete(settings.MESSAGING_EXCHANGE)
        connection.close()


def get_one(channel, queue: str, wait: float = 10.0):
    """basic_get with polling (quorum queues and TTL dead-lettering are asynchronous)."""
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        method, props, body = channel.basic_get(queue, auto_ack=False)
        if method is not None:
            return method, props, body
        time.sleep(0.1)
    pytest.fail(f"no message arrived on {queue} within {wait}s")


def depth(channel, queue: str) -> int:
    return channel.queue_declare(queue, passive=True).method.message_count


def handle(channel, consumer, delivery):
    method, props, body = delivery
    with mock.patch("apps.messaging.worker.close_old_connections"):  # test transaction
        EventWorker([consumer]).on_message(consumer, channel, method, props, body)


def test_booking_reaches_patient_via_rabbitmq(broker, patient, doctor, receptionist):
    channel, publisher = broker
    book(patient, doctor, receptionist)

    assert relay_batch(publisher).published == 1
    assert OutboxEvent.objects.get().status == "PUBLISHED"

    # Topic routing: the booking lands in notifications and live_stats, not security.
    delivery = get_one(channel, NOTIFY.queue)
    stats_delivery = get_one(channel, CONSUMERS["live_stats"].queue)
    assert depth(channel, CONSUMERS["security_alerts"].queue) == 0
    payload = json.loads(delivery[2])
    assert payload["event_type"] == "appointment.booked"
    assert delivery[1].message_id == payload["event_id"]
    assert delivery[1].delivery_mode == 2  # persistent

    handle(channel, NOTIFY, delivery)
    handle(channel, CONSUMERS["live_stats"], stats_delivery)

    assert len(mail.outbox) == 1 and mail.outbox[0].to == [patient.email]
    assert ProcessedMessage.objects.count() == 2
    assert depth(channel, NOTIFY.queue) == 0 and depth(channel, NOTIFY.dead_queue) == 0


def test_failed_delivery_is_retried_dead_lettered_and_replayed(
    broker, patient, doctor, receptionist
):
    channel, publisher = broker
    book(patient, doctor, receptionist)
    relay_batch(publisher)

    with SMTP_DOWN:
        handle(channel, NOTIFY, get_one(channel, NOTIFY.queue))  # attempt 1 -> retry queue
        # The retry queue's TTL (1 s) dead-letters the message back to the main queue.
        retried = get_one(channel, NOTIFY.queue)
        assert retried[1].headers[ATTEMPT_HEADER] == 2
        handle(channel, NOTIFY, retried)  # attempt 2 = max -> dead-letter queue

    dead = get_one(channel, NOTIFY.dead_queue)
    assert "SMTP server unreachable" in dead[1].headers["x-his-last-error"]
    channel.basic_nack(dead[0].delivery_tag, requeue=True)
    assert EmailNotificationLog.objects.filter(status="FAILED").count() == 2
    assert mail.outbox == []

    # Operator fixes SMTP, then replays the dead letters.
    call_command("replay_dead_letters", "notifications")
    replayed = get_one(channel, NOTIFY.queue)
    assert replayed[1].headers[ATTEMPT_HEADER] == 1
    assert replayed[1].headers["x-his-replayed"] == 1
    handle(channel, NOTIFY, replayed)
    assert len(mail.outbox) == 1
    assert depth(channel, NOTIFY.dead_queue) == 0


def test_status_reports_live_queue_depths(broker, admin_client, patient, doctor, receptionist):
    _channel, publisher = broker
    book(patient, doctor, receptionist)
    relay_batch(publisher)
    data = ok(admin_client.get("/api/v1/messaging/status/"))
    assert data["broker"]["reachable"] is True
    queues = data["broker"]["queues"]
    assert queues[NOTIFY.queue]["messages"] == 1
    assert queues[NOTIFY.dead_queue]["messages"] == 0


# --- Valkey -----------------------------------------------------------------------------
@pytest.fixture
def valkey():
    _require("VALKEY_URL", VALKEY_URL)
    from apps.common.cache_backend import ResilientValkeyCache

    ResilientValkeyCache.reset_circuit()
    prefix = f"his-test-{uuid.uuid4().hex[:8]}"
    config = {
        "default": {
            "BACKEND": "apps.common.cache_backend.ResilientValkeyCache",
            "LOCATION": VALKEY_URL,
            "KEY_PREFIX": prefix,
            "TIMEOUT": 300,
        }
    }
    with override_settings(CACHES=config):
        assert cache.ping(), "Valkey did not answer PING"
        try:
            yield cache
        finally:
            client = cache._cache.get_client(write=True)
            keys = list(client.scan_iter(match=f"{prefix}:*"))
            if keys:
                client.delete(*keys)  # only this run's keys; never FLUSHDB


def test_availability_is_shared_through_valkey(
    valkey, reception_client, patient, doctor, receptionist
):
    url = "/api/v1/appointments/doctor-availability/"
    params = {"doctor": doctor.id, "date": TOMORROW.isoformat()}
    assert reception_client.get(url, params)["X-Cache"] == "MISS"
    assert reception_client.get(url, params)["X-Cache"] == "HIT"
    client = valkey._cache.get_client()
    assert any(b"availability" in key for key in client.scan_iter(match=f"{valkey.key_prefix}:*"))

    book(patient, doctor, receptionist, on=TOMORROW, start=clock(9, 0))
    response = reception_client.get(url, params)
    assert response["X-Cache"] == "MISS"
    assert response.json()["data"]["available_slots"] == 31


def test_status_reports_shared_valkey_cache(valkey, admin_client, settings):
    settings.RABBITMQ_URL = ""
    data = ok(admin_client.get("/api/v1/messaging/status/"))["cache"]
    assert data == {
        "backend": "ResilientValkeyCache",
        "shared": True,
        "round_trip": True,
        "ping": True,
    }


def test_lockout_and_live_stats_counters_in_valkey(valkey, anon_client, receptionist):
    for _ in range(5):
        anon_client.post(
            "/api/v1/auth/login/", {"username": receptionist.username, "password": "wrong"}
        )
    event = OutboxEvent.objects.get(routing_key="security.login_locked")

    from apps.messaging.handlers import count_event

    count_event(event.payload)
    count_event(event.payload)
    stats = live_stats("2030-01-07")
    assert stats["by_event"]["security.login_locked"] == 2 and stats["total"] == 2


# --- the long-running commands, end to end -----------------------------------------------
def test_relay_and_worker_commands(broker, patient, doctor, receptionist):
    channel, _publisher = broker
    book(patient, doctor, receptionist)
    out = StringIO()
    with (
        mock.patch("apps.messaging.management.commands.run_outbox_relay.close_old_connections"),
        mock.patch("signal.signal"),  # keep pytest's own Ctrl+C handler
    ):
        call_command("run_outbox_relay", "--once", stdout=out)
    assert "Published 1 event(s)" in out.getvalue()
    assert depth(channel, NOTIFY.queue) == 1

    original = EventWorker.on_message

    def handle_one_then_stop(self, *args):
        original(self, *args)
        self.stop()

    out = StringIO()
    with (
        mock.patch.object(EventWorker, "on_message", handle_one_then_stop),
        mock.patch("apps.messaging.worker.close_old_connections"),
        mock.patch("signal.signal"),
    ):
        call_command("run_event_worker", "--consumer", "notifications", stdout=out)
    assert "stopped after 1 message(s)" in out.getvalue()
    assert len(mail.outbox) == 1 and depth(channel, NOTIFY.queue) == 0


def test_messaging_status_command_declares_topology(broker):
    channel, _publisher = broker
    channel.queue_delete(NOTIFY.dead_queue)
    out = StringIO()
    call_command("messaging_status", "--setup", stdout=out)
    text = out.getvalue()
    assert "exchange and queues declared" in text
    status = json.loads(text[text.index("{") :])
    assert status["broker"]["reachable"] is True
    assert status["broker"]["queues"][NOTIFY.dead_queue]["messages"] == 0
