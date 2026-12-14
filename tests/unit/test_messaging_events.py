"""Routing keys: every patient-journey action has a stable, well-formed event name."""

import re

import pytest

from apps.messaging.consumers import CONSUMERS
from apps.messaging.events import (
    ACTIVITY_ROUTING_KEYS,
    ALL_ROUTING_KEYS,
    SCHEMA_VERSION,
    publish_event,
    routing_key_for,
)
from apps.workflow.models import ActivityLog

pytestmark = [pytest.mark.unit]

KEY_FORMAT = re.compile(r"^[a-z]+\.[a-z_]+$")


def test_every_activity_action_has_a_routing_key():
    missing = set(ActivityLog.Action.values) - set(ACTIVITY_ROUTING_KEYS)
    assert not missing, f"Add routing keys for: {sorted(missing)}"
    assert not set(ACTIVITY_ROUTING_KEYS) - set(ActivityLog.Action.values)


def test_routing_keys_are_unique_and_well_formed():
    assert len(set(ALL_ROUTING_KEYS)) == len(ALL_ROUTING_KEYS)
    assert all(KEY_FORMAT.match(key) for key in ALL_ROUTING_KEYS), ALL_ROUTING_KEYS


def test_unknown_action_falls_back_to_activity_namespace():
    assert routing_key_for("APPOINTMENT_BOOKED") == "appointment.booked"
    assert routing_key_for("SOMETHING_NEW") == "activity.something_new"


def _matches(pattern: str, key: str) -> bool:
    """AMQP topic matching: '*' = exactly one word, '#' = zero or more words."""
    regex = re.escape(pattern).replace(r"\#", ".*").replace(r"\*", r"[^.]+")
    return re.fullmatch(regex, key) is not None


@pytest.mark.parametrize("consumer", CONSUMERS.values(), ids=lambda c: c.name)
def test_every_consumer_binding_matches_a_known_event(consumer):
    for pattern in consumer.bindings:
        assert any(_matches(pattern, key) for key in ALL_ROUTING_KEYS), pattern


def test_queue_names_use_prefix(settings):
    settings.MESSAGING_QUEUE_PREFIX = "demo"
    consumer = CONSUMERS["notifications"]
    assert (consumer.queue, consumer.retry_queue, consumer.dead_queue) == (
        "demo.notifications",
        "demo.notifications.retry",
        "demo.notifications.dead",
    )


def test_publish_event_builds_envelope():
    event = publish_event("security.login_locked", {"username": "someone"})
    payload = event.payload
    assert payload["schema_version"] == SCHEMA_VERSION
    assert payload["event_id"] == str(event.event_id)
    assert payload["event_type"] == event.routing_key == "security.login_locked"
    assert payload["occurred_at"].startswith("2030-01-07")
    assert event.status == event.Status.PENDING and event.attempts == 0
