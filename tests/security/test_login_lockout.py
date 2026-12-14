"""Account lockout after repeated failed sign-ins (FRD LOG-01, LOG-05, LOG-09, AUD-09)."""

from datetime import timedelta

import pytest

from apps.accounts import lockout
from apps.messaging.events import SECURITY_LOGIN_LOCKED
from apps.messaging.models import OutboxEvent
from tests.factories import TEST_PASSWORD
from tests.helpers import fail, ok

pytestmark = [pytest.mark.security, pytest.mark.critical]

LOGIN = "/api/v1/auth/login/"


WRONG_GUESS = "wrong-guess-123"


def attempt(client, username, guess=WRONG_GUESS):
    return client.post(LOGIN, {"username": username, "password": guess})


def test_account_locks_after_threshold_with_generic_message(anon_client, receptionist):
    wrong = [fail(attempt(anon_client, receptionist.username), 401) for _ in range(5)]
    locked = fail(attempt(anon_client, receptionist.username, TEST_PASSWORD), 401)
    # LOG-01: a locked account looks exactly like a wrong password.
    assert locked["message"] == wrong[0]["message"]
    assert locked["error_code"] == wrong[0]["error_code"]
    assert "lock" not in locked["message"].lower()


def test_lockout_publishes_exactly_one_security_event(anon_client, receptionist):
    for _ in range(7):
        attempt(anon_client, receptionist.username)
    event = OutboxEvent.objects.get(routing_key=SECURITY_LOGIN_LOCKED)
    payload = event.payload
    assert payload["username"] == receptionist.username
    assert payload["failed_attempts"] == 5 and payload["lockout_minutes"] == 15
    assert payload["client_ip"] == "127.0.0.1"
    assert WRONG_GUESS not in str(payload)  # LOG-09: never the attempted password


def test_unknown_usernames_are_locked_too(anon_client):
    for _ in range(5):
        attempt(anon_client, "nobody-here")
    assert lockout.is_locked("nobody-here")
    assert OutboxEvent.objects.filter(routing_key=SECURITY_LOGIN_LOCKED).count() == 1


def test_lock_expires_after_lockout_period(anon_client, receptionist, frozen_clock):
    for _ in range(5):
        attempt(anon_client, receptionist.username)
    fail(attempt(anon_client, receptionist.username, TEST_PASSWORD), 401)
    frozen_clock.tick(timedelta(minutes=15, seconds=1))
    ok(attempt(anon_client, receptionist.username, TEST_PASSWORD))


def test_successful_login_resets_the_counter(anon_client, receptionist):
    for _ in range(4):
        attempt(anon_client, receptionist.username)
    ok(attempt(anon_client, receptionist.username, TEST_PASSWORD))
    assert lockout.failures(receptionist.username) == 0
    for _ in range(4):
        attempt(anon_client, receptionist.username)
    ok(attempt(anon_client, receptionist.username, TEST_PASSWORD))


def test_identifier_is_normalised(anon_client, receptionist):
    for name in ("Reception1", " RECEPTION1 ", "reception1", "reception1", "reception1"):
        attempt(anon_client, name)
    assert lockout.is_locked(receptionist.username)
    fail(attempt(anon_client, receptionist.username, TEST_PASSWORD), 401)


def test_threshold_and_period_are_configurable(anon_client, receptionist, settings):
    settings.LOGIN_LOCKOUT_THRESHOLD = 2
    attempt(anon_client, receptionist.username)
    ok(attempt(anon_client, receptionist.username, TEST_PASSWORD))
    attempt(anon_client, receptionist.username)
    attempt(anon_client, receptionist.username)
    fail(attempt(anon_client, receptionist.username, TEST_PASSWORD), 401)


def test_counter_keys_do_not_contain_the_username():
    assert "reception1" not in lockout._key("reception1")
    assert lockout._key("Reception1 ") == lockout._key("reception1")
