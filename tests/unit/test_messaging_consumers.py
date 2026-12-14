"""Worker rules (idempotency, retry, dead-letter) and the three consumers, without a broker."""

import json
import uuid
from types import SimpleNamespace
from unittest import mock

import pika
import pytest
from django.core import mail

from apps.messaging import handlers
from apps.messaging.broker import ATTEMPT_HEADER, ERROR_HEADER
from apps.messaging.consumers import ACK, CONSUMERS, DEAD, RETRY, Consumer, process_delivery
from apps.messaging.events import SECURITY_LOGIN_LOCKED, publish_event
from apps.messaging.models import OutboxEvent, ProcessedMessage
from apps.messaging.worker import EventWorker, attempt_of
from apps.notifications.models import EmailNotificationLog
from tests.builders import book
from tests.helpers import fail, ok

pytestmark = [pytest.mark.unit]

NOTIFY = CONSUMERS["notifications"]
STATS = CONSUMERS["live_stats"]
SECURITY = CONSUMERS["security_alerts"]
SMTP_DOWN = mock.patch(
    "django.core.mail.backends.locmem.EmailBackend.send_messages",
    side_effect=OSError("SMTP server unreachable"),
)


def body_of(event: OutboxEvent) -> bytes:
    return json.dumps(event.payload).encode()


@pytest.fixture
def booked_event(patient, doctor, receptionist):
    book(patient, doctor, receptionist)
    return OutboxEvent.objects.get(routing_key="appointment.booked")


def consumer_with(handler) -> Consumer:
    return Consumer(name="test", bindings=("#",), handler=handler, description="test")


def event_body(**extra) -> bytes:
    return json.dumps(
        {"event_id": str(uuid.uuid4()), "event_type": "patient.updated", **extra}
    ).encode()


# --- process_delivery: the decision table ----------------------------------------------
@pytest.mark.parametrize(
    "body",
    [b"not json", b"[]", b"{}", json.dumps({"event_id": "x", "event_type": "a.b"}).encode()],
)
def test_malformed_message_is_dead_lettered(body):
    outcome = process_delivery(consumer_with(lambda e: None), body, attempt=1)
    assert outcome.action == DEAD and "Malformed" in outcome.reason
    assert not ProcessedMessage.objects.exists()


def test_success_is_recorded_and_redelivery_is_a_no_op():
    calls = []
    consumer = consumer_with(calls.append)
    body = event_body()

    first = process_delivery(consumer, body, attempt=1)
    second = process_delivery(consumer, body, attempt=1)

    assert first.action == ACK and not first.duplicate
    assert second.action == ACK and second.duplicate
    assert len(calls) == 1
    record = ProcessedMessage.objects.get()
    assert (record.consumer, record.routing_key) == ("test", "patient.updated")


def test_same_event_is_processed_once_per_consumer():
    body = event_body()
    process_delivery(consumer_with(lambda e: None), body, attempt=1)
    other = Consumer(name="other", bindings=("#",), handler=lambda e: None, description="")
    assert not process_delivery(other, body, attempt=1).duplicate
    assert ProcessedMessage.objects.count() == 2


def test_transient_failure_retries_then_dead_letters_at_max_attempts():
    def flaky(event):
        raise ConnectionError("database restarting")

    consumer = consumer_with(flaky)
    body = event_body()
    retry = process_delivery(consumer, body, attempt=1, max_attempts=3)
    dead = process_delivery(consumer, body, attempt=3, max_attempts=3)
    assert retry.action == RETRY and "ConnectionError" in retry.reason
    assert dead.action == DEAD
    assert not ProcessedMessage.objects.exists()


def test_permanent_error_is_dead_lettered_immediately():
    def bad(event):
        raise handlers.PermanentError("unknown patient")

    outcome = process_delivery(consumer_with(bad), event_body(), attempt=1)
    assert outcome.action == DEAD and "unknown patient" in outcome.reason


def test_concurrent_duplicate_counts_as_processed():
    body = event_body()
    event_id = json.loads(body)["event_id"]

    def other_worker_finished_first(event):
        ProcessedMessage.objects.create(consumer="test", event_id=event_id, routing_key="x")

    outcome = process_delivery(consumer_with(other_worker_finished_first), body, attempt=1)
    assert outcome.action == ACK and outcome.duplicate


# --- notifications consumer ------------------------------------------------------------
def test_booking_e_mails_the_patient_once(booked_event, patient):
    assert process_delivery(NOTIFY, body_of(booked_event), attempt=1).action == ACK
    assert len(mail.outbox) == 1
    message = mail.outbox[0]
    assert message.to == [patient.email]
    assert message.subject.startswith("Appointment confirmed: APT-")
    assert patient.patient_id in message.body and "09:00" in message.body
    log = EmailNotificationLog.objects.get()
    assert (log.status, log.source, log.event_type) == ("SENT", "WORKER", "PATIENT_NOTIFICATION")
    assert log.fingerprint == f"event:{booked_event.event_id}"

    # Redelivery (e.g. worker crashed after sending, before ack): no second e-mail.
    ProcessedMessage.objects.all().delete()
    assert process_delivery(NOTIFY, body_of(booked_event), attempt=1).action == ACK
    assert len(mail.outbox) == 1


def test_patient_without_e_mail_is_logged_as_skipped(booked_event, patient):
    patient.email = ""
    patient.save(update_fields=["email"])
    assert process_delivery(NOTIFY, body_of(booked_event), attempt=1).action == ACK
    assert mail.outbox == []
    assert EmailNotificationLog.objects.get().status == "SKIPPED_NOT_CONFIGURED"


def test_smtp_outage_is_retried_and_logged(booked_event):
    with SMTP_DOWN:
        outcome = process_delivery(NOTIFY, body_of(booked_event), attempt=1)
    assert outcome.action == RETRY and "DeliveryError" in outcome.reason
    log = EmailNotificationLog.objects.get()
    assert log.status == "FAILED" and "unreachable" in log.error_message

    # SMTP back: the retry delivers.
    assert process_delivery(NOTIFY, body_of(booked_event), attempt=2).action == ACK
    assert len(mail.outbox) == 1


def test_unknown_patient_goes_straight_to_dead_letter(booked_event):
    payload = {**booked_event.payload, "patient_id": "PAT-DOES-NOT-EXIST"}
    outcome = process_delivery(NOTIFY, json.dumps(payload).encode(), attempt=1)
    assert outcome.action == DEAD and "Unknown patient" in outcome.reason
    assert mail.outbox == []


def test_events_without_a_patient_message_are_ignored(patient, doctor, receptionist):
    event = publish_event("patient.updated", {"patient_id": patient.patient_id})
    assert process_delivery(NOTIFY, body_of(event), attempt=1).action == ACK
    assert mail.outbox == []


def test_cancellation_message_includes_reason(booked_event, receptionist):
    from apps.appointments import services

    appointment = booked_event.payload
    appt = services.Appointment.objects.get()
    services.cancel_appointment(appt, reason="Doctor unavailable", actor=receptionist)
    event = OutboxEvent.objects.get(routing_key="appointment.cancelled")
    assert appointment["visit_number"] == event.payload["visit_number"]
    process_delivery(NOTIFY, body_of(event), attempt=1)
    assert "Doctor unavailable" in mail.outbox[0].body


# --- live_stats consumer ---------------------------------------------------------------
def test_live_stats_counts_each_event_once(booked_event, reception_client):
    process_delivery(STATS, body_of(booked_event), attempt=1)
    process_delivery(STATS, body_of(booked_event), attempt=1)  # redelivered
    login = publish_event(SECURITY_LOGIN_LOCKED, {"username": "x"})
    process_delivery(STATS, body_of(login), attempt=1)

    data = ok(reception_client.get("/api/v1/messaging/live-stats/", {"date": "2030-01-07"}))
    assert data == {
        "date": "2030-01-07",
        "total": 2,
        "by_event": {"appointment.booked": 1, SECURITY_LOGIN_LOCKED: 1},
    }
    other_day = ok(reception_client.get("/api/v1/messaging/live-stats/", {"date": "2030-01-08"}))
    assert other_day["total"] == 0 and other_day["by_event"] == {}


def test_live_stats_retries_when_valkey_is_down(booked_event):
    with mock.patch("apps.messaging.handlers.cache.incr", return_value=0):
        outcome = process_delivery(STATS, body_of(booked_event), attempt=1)
    assert outcome.action == RETRY and "CacheUnavailable" in outcome.reason
    assert not ProcessedMessage.objects.exists()  # not marked done: the retry will count it
    assert process_delivery(STATS, body_of(booked_event), attempt=2).action == ACK
    assert handlers.live_stats("2030-01-07")["total"] == 1


def test_live_stats_requires_staff(patient_client):
    fail(patient_client.get("/api/v1/messaging/live-stats/"), 403)


# --- security_alerts consumer ------------------------------------------------------------
def test_lockout_event_e_mails_security_team_without_secrets(settings):
    settings.ALERT_EMAIL_TO = ["security-team@example.test"]
    event = publish_event(
        SECURITY_LOGIN_LOCKED,
        {"username": "reception1", "failed_attempts": 5, "lockout_minutes": 15},
    )
    assert process_delivery(SECURITY, body_of(event), attempt=1).action == ACK
    assert process_delivery(NOTIFY, body_of(event), attempt=1).action == ACK  # not its event
    assert len(mail.outbox) == 1
    message = mail.outbox[0]
    assert message.to == ["security-team@example.test"]
    assert message.subject == "[HIS SECURITY] Account locked after 5 failed sign-in attempts"
    assert "reception1" in message.body and "unknown" in message.body
    assert "password" not in message.body.lower().replace("no password", "")
    assert EmailNotificationLog.objects.get().event_type == "SECURITY_ALERT"


def test_security_alert_without_recipients_is_skipped(settings):
    settings.ALERT_EMAIL_TO = []
    event = publish_event(SECURITY_LOGIN_LOCKED, {"username": "u", "failed_attempts": 5})
    assert process_delivery(SECURITY, body_of(event), attempt=1).action == ACK
    assert mail.outbox == []
    assert EmailNotificationLog.objects.get().status == "SKIPPED_NOT_CONFIGURED"


# --- worker: applying the decision on a channel -----------------------------------------
class FakeChannel:
    def __init__(self):
        self.published = []
        self.acked = []

    def basic_publish(self, exchange, routing_key, body, properties, mandatory=False):
        self.published.append((exchange, routing_key, body, properties, mandatory))

    def basic_ack(self, delivery_tag):
        self.acked.append(delivery_tag)


def deliver(consumer, body, *, attempt=None):
    channel = FakeChannel()
    headers = {} if attempt is None else {ATTEMPT_HEADER: attempt}
    props = pika.BasicProperties(message_id="m-1", type="patient.updated", headers=headers)
    # The test runs inside a transaction; close_old_connections would close it (Django's test
    # client disconnects the same handler for the same reason).
    with mock.patch("apps.messaging.worker.close_old_connections") as close:
        EventWorker([consumer]).on_message(
            consumer, channel, SimpleNamespace(delivery_tag=7), props, body
        )
    assert close.call_count == 2  # before and after each message in the real worker
    return channel


def test_worker_acks_success_without_republishing():
    channel = deliver(consumer_with(lambda e: None), event_body())
    assert channel.published == [] and channel.acked == [7]


def test_worker_sends_failure_to_retry_queue_with_next_attempt(settings):
    settings.MESSAGING_QUEUE_PREFIX = "his"

    def flaky(event):
        raise ConnectionError("try later")

    channel = deliver(consumer_with(flaky), event_body(), attempt=2)
    ((exchange, queue, _body, props, mandatory),) = channel.published
    assert (exchange, queue, mandatory) == ("", "his.test.retry", True)
    assert props.headers[ATTEMPT_HEADER] == 3
    assert "try later" in props.headers[ERROR_HEADER]
    assert props.message_id == "m-1" and props.delivery_mode == 2
    assert channel.acked == [7]


def test_worker_sends_last_attempt_to_dead_letter_queue(settings):
    settings.MESSAGING_MAX_ATTEMPTS = 2

    def flaky(event):
        raise ConnectionError("still down")

    channel = deliver(consumer_with(flaky), event_body(), attempt=2)
    assert channel.published[0][1].endswith("test.dead")
    assert channel.acked == [7]


@pytest.mark.parametrize(
    "headers,expected",
    [
        (None, 1),
        ({}, 1),
        ({ATTEMPT_HEADER: 4}, 4),
        ({ATTEMPT_HEADER: "x"}, 1),
        ({ATTEMPT_HEADER: 0}, 1),
    ],
)
def test_attempt_header_parsing(headers, expected):
    assert attempt_of(pika.BasicProperties(headers=headers)) == expected


# --- admin status / outbox API -----------------------------------------------------------
def test_status_and_outbox_api(admin_client, booked_event, settings):
    settings.RABBITMQ_URL = ""
    data = ok(admin_client.get("/api/v1/messaging/status/"))
    assert data["outbox"]["pending"] == 1 and data["outbox"]["published"] == 0
    assert data["broker"] == {"configured": False, "reachable": False}
    assert data["cache"]["round_trip"] is True
    assert data["cache"]["backend"] == "LocMemCache" and data["cache"]["shared"] is False
    assert set(data["consumers"]) == set(CONSUMERS)

    rows = ok(admin_client.get("/api/v1/messaging/outbox/", {"status": "PENDING"}))
    assert [r["routing_key"] for r in rows] == ["appointment.booked"]
    detail = ok(admin_client.get(f"/api/v1/messaging/outbox/{rows[0]['id']}/"))
    assert detail["event_id"] == str(booked_event.event_id)


def test_status_reports_unreachable_broker(admin_client, settings):
    settings.RABBITMQ_URL = "amqp://guest:guest@127.0.0.1:1/%2F"
    data = ok(admin_client.get("/api/v1/messaging/status/"))
    assert data["broker"]["configured"] is True and data["broker"]["reachable"] is False


def test_messaging_admin_endpoints_are_admin_only(reception_client):
    fail(reception_client.get("/api/v1/messaging/status/"), 403)
    fail(reception_client.get("/api/v1/messaging/outbox/"), 403)
