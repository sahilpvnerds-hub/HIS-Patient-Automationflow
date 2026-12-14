"""Account lockout after repeated failed sign-ins (FRD LOG-05), counted in Valkey.

The counter is shared by every gunicorn worker and every app server, so an attacker cannot
get five tries per process. It complements the per-IP DRF throttle (which stops one client
hammering the endpoint) by stopping many clients guessing one account.

Messages stay generic (FRD LOG-01): a locked account gets exactly the same response as a wrong
password, so lockout cannot be used to discover which login identifiers exist.
"""

from __future__ import annotations

import hashlib

from django.conf import settings
from django.core.cache import cache


def _key(username: str) -> str:
    # Hash the normalised identifier: safe key characters, no raw usernames in Valkey.
    digest = hashlib.sha256(username.strip().lower().encode()).hexdigest()[:32]
    return f"login-failures:{digest}"


def lockout_seconds() -> int:
    return settings.LOGIN_LOCKOUT_MINUTES * 60


def failures(username: str) -> int:
    return int(cache.get(_key(username), 0) or 0)


def is_locked(username: str) -> bool:
    return failures(username) >= settings.LOGIN_LOCKOUT_THRESHOLD


def register_failure(username: str) -> int:
    """Count one failed attempt and return the new total."""
    key = _key(username)
    cache.add(key, 0, lockout_seconds())
    try:
        count = cache.incr(key)
    except ValueError:  # expired between add() and incr()
        cache.set(key, 1, lockout_seconds())
        count = 1
    if count == settings.LOGIN_LOCKOUT_THRESHOLD:
        cache.touch(key, lockout_seconds())  # the full lockout starts at the Nth failure
    return count


def reset(username: str) -> None:
    cache.delete(_key(username))
