"""Valkey cache for the doctor-availability lookup (the most frequently read booking screen).

Invalidation uses a *version token per doctor*: every cached day of a doctor lives under
``availability:<doctor>:<token>:<date>``. Any change that can alter that doctor's slots
(booking, cancellation, reschedule, leave, schedule, profile) replaces the token, so all old
entries become unreachable at once and simply expire. A token is random and never reused,
so even an evicted token cannot resurrect stale data.

Only future dates are cached: for today, slots expire as the clock moves, and the past is
never booked. Bookings always re-check the database under a row lock, so a cached screen
can never cause a double booking - the worst case of a stale entry is a 409 on submit.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import date

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

VERSION_KEY = "availability:token:{doctor_id}"


def _new_token() -> str:
    return uuid.uuid4().hex[:12]


def _token(doctor_id: int) -> str:
    key = VERSION_KEY.format(doctor_id=doctor_id)
    token = cache.get(key)
    if token is None:
        cache.add(key, _new_token(), None)
        token = cache.get(key) or _new_token()  # cache unavailable: use a throw-away token
    return token


def entry_key(doctor_id: int, on_date: date) -> str:
    return f"availability:{doctor_id}:{_token(doctor_id)}:{on_date.isoformat()}"


def cacheable(on_date: date) -> bool:
    return settings.AVAILABILITY_CACHE_SECONDS > 0 and on_date > timezone.localdate()


def get_or_compute(doctor_id: int, on_date: date, compute: Callable[[], dict]) -> tuple[dict, bool]:
    """Return ``(availability, cache_hit)``."""
    if not cacheable(on_date):
        return compute(), False
    key = entry_key(doctor_id, on_date)
    cached = cache.get(key)
    if cached is not None:
        return cached, True
    data = compute()
    cache.set(key, data, settings.AVAILABILITY_CACHE_SECONDS)
    return data, False


def _rotate(doctor_id: int) -> None:
    cache.set(VERSION_KEY.format(doctor_id=doctor_id), _new_token(), None)


def invalidate_doctor(doctor_id: int | None) -> None:
    """Drop every cached day for this doctor, now and again when the transaction commits.

    The second rotation covers a reader that recomputed from not-yet-committed data in
    between; the first one makes the change visible immediately to this same request/test.
    """
    if not doctor_id:
        return
    _rotate(doctor_id)
    transaction.on_commit(lambda: _rotate(doctor_id))
