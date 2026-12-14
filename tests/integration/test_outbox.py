"""Transactional outbox and relay (no broker needed: the publisher is a fake)."""

from datetime import time, timedelta
from unittest import mock

import pytest

from apps.appointments.models import Appointment
from apps.discharges import services as discharge_services
from apps.messaging.models import OutboxEvent
from apps.messaging.relay import backoff_seconds, relay_batch
from apps.workflow.models import ActivityLog
from tests.builders import book, discharge_ready
from tests.helpers import fail, ok

pytestmark = [pytest.mark.integration, pytest.mark.critical]


class FakePublisher:
    def __init__(self, fail_on: set[str] | None = None):
        self.sent: list[tuple[str, dict, str]] = []
        self.fail_on = fail_on or set()

    def publish(self, routing_key, payload, *, message_id):
        if message_id in self.fail_on:
            raise ConnectionError("broker unreachable")
        self.sent.append((routing_key, payload, message_id))


def test_booking_writes_one_event_without_patient_details(reception_client, patient, doctor):
    data = ok(
        reception_client.post(
            "/api/v1/appointments/",
            {
                "patient": patient.patient_id,
                "doctor": doctor.id,
                "appointment_date": "2030-01-07",
                "start_time": "09:00",
            },
        ),
        201,
    )
    event = OutboxEvent.objects.get()
    assert event.routing_key == "appointment.booked"
    payload = event.payload
    assert payload["patient_id"] == patient.patient_id
    assert payload["visit_number"] == data["visit_number"]
    assert payload["activity_id"] == ActivityLog.objects.get().pk
    flat = str(payload)
    for private in (patient.first_name, patient.last_name, patient.mobile, patient.email):
        assert private not in flat  # identifiers only: no PHI in the broker


def test_event_and_change_commit_together(reception_client, patient, doctor):
    """If the outbox write fails, the booking and its audit row roll back too (AUD-04)."""
    with mock.patch(
        "apps.workflow.services.record_activity_event", side_effect=RuntimeError("db down")
    ):
        fail(
            reception_client.post(
                "/api/v1/appointments/",
                {
                    "patient": patient.patient_id,
                    "doctor": doctor.id,
                    "appointment_date": "2030-01-07",
                    "start_time": "09:00",
                },
            ),
            500,
        )
    assert not Appointment.objects.exists()
    assert not ActivityLog.objects.exists() and not OutboxEvent.objects.exists()


def test_full_journey_emits_one_event_per_activity_in_order(
    patient, doctor, receptionist, billing_clerk
):
    discharge = discharge_ready(patient, doctor, receptionist, billing_clerk)
    discharge_services.confirm_discharge(discharge, actor=doctor.user)

    activities = list(ActivityLog.objects.order_by("id").values_list("pk", flat=True))
    events = list(OutboxEvent.objects.order_by("id"))
    assert [e.payload["activity_id"] for e in events] == activities
    keys = [e.routing_key for e in events]
    assert keys[0] == "appointment.booked" and keys[-1] == "discharge.completed"
    assert keys.index("checkin.created") < keys.index("billing.invoice_generated")
    assert all(not k.startswith("activity.") for k in keys)  # every action is mapped


def test_relay_publishes_in_order_and_only_once(patient, other_patient, doctor, receptionist):
    book(patient, doctor, receptionist)
    book(other_patient, doctor, receptionist, start=time(9, 15))
    publisher = FakePublisher()

    result = relay_batch(publisher)

    assert result.published == 2 and result.failed == 0
    ids = list(OutboxEvent.objects.order_by("id").values_list("event_id", flat=True))
    assert [m for _, _, m in publisher.sent] == [str(i) for i in ids]
    assert set(OutboxEvent.objects.values_list("status", flat=True)) == {"PUBLISHED"}
    assert all(e.published_at for e in OutboxEvent.objects.all())

    assert relay_batch(publisher).published == 0  # nothing pending: no duplicates
    assert len(publisher.sent) == 2


def test_relay_backs_off_and_keeps_order_when_broker_fails(
    patient, other_patient, doctor, receptionist, frozen_clock
):
    book(patient, doctor, receptionist)
    book(other_patient, doctor, receptionist, start=time(9, 15))
    first, second = OutboxEvent.objects.order_by("id")
    publisher = FakePublisher(fail_on={str(first.event_id)})

    result = relay_batch(publisher)

    assert (result.published, result.failed) == (0, 1)
    assert "broker unreachable" in result.error
    assert publisher.sent == []  # the later event waits: order is preserved
    first.refresh_from_db()
    assert first.status == "PENDING" and first.attempts == 1
    assert "ConnectionError" in first.last_error
    assert first.next_attempt_at > first.created_at

    # Not due yet: the failed row is skipped, the next one goes out.
    publisher.fail_on.clear()
    assert relay_batch(publisher).published == 1
    assert publisher.sent[0][2] == str(second.event_id)

    frozen_clock.tick(timedelta(seconds=backoff_seconds(1) + 1))
    assert relay_batch(publisher).published == 1
    first.refresh_from_db()
    assert first.status == "PUBLISHED" and first.last_error == ""


def test_relay_respects_batch_size(patient, other_patient, doctor, receptionist):
    book(patient, doctor, receptionist)
    book(other_patient, doctor, receptionist, start=time(9, 15))
    publisher = FakePublisher()
    assert relay_batch(publisher, batch_size=1).published == 1
    assert OutboxEvent.objects.filter(status="PENDING").count() == 1


def test_backoff_is_exponential_and_capped(settings):
    settings.OUTBOX_MAX_BACKOFF_SECONDS = 60
    assert [backoff_seconds(n) for n in (1, 2, 3, 4)] == [1, 2, 4, 8]
    assert backoff_seconds(30) == 60


def test_relay_once_fails_fast_when_broker_is_unreachable(settings):
    from django.core.management import call_command
    from pika.exceptions import AMQPConnectionError

    settings.RABBITMQ_URL = "amqp://guest:guest@127.0.0.1:1/%2F"
    with mock.patch("signal.signal"), pytest.raises(AMQPConnectionError):
        call_command("run_outbox_relay", "--once")
