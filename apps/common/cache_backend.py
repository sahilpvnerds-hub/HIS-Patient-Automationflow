"""Valkey cache backend that degrades to "cache miss" instead of failing requests.

A cache is an optimisation, never the source of truth. If Valkey is unreachable, every
operation behaves like a miss (``get`` returns the default, ``set`` does nothing) and the
request is served from PostgreSQL - slower, but correct. A small circuit breaker skips Valkey
for 30 seconds after a failure so an outage does not add a socket timeout to every request.

Consequence to keep in mind: while Valkey is down, cache-backed protections (DRF throttling,
login lockout counters) fail open. That is the deliberate trade-off for a hospital system
(staff must still be able to sign in); it is listed as a decision in
docs/MESSAGING_AND_CACHING.md.
"""

from __future__ import annotations

import logging
import time

from django.core.cache.backends.base import DEFAULT_TIMEOUT
from django.core.cache.backends.redis import RedisCache
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

logger = logging.getLogger("his.cache")

UNAVAILABLE = (RedisConnectionError, RedisTimeoutError)
# While open, Valkey is not contacted at all. 30 s means at most one slow probe (connect /
# DNS timeout) per process per 30 s during an outage; after recovery the cost is at most
# 30 s of cache misses, which is harmless.
CIRCUIT_OPEN_SECONDS = 30.0
WARNING_INTERVAL_SECONDS = 30.0


class ResilientValkeyCache(RedisCache):
    _circuit_open_until = 0.0
    _last_warning = 0.0

    # -- circuit breaker ---------------------------------------------------------------
    @classmethod
    def _circuit_open(cls) -> bool:
        return time.monotonic() < cls._circuit_open_until

    @classmethod
    def _trip(cls, operation: str, exc: Exception) -> None:
        now = time.monotonic()
        cls._circuit_open_until = now + CIRCUIT_OPEN_SECONDS
        if now - cls._last_warning >= WARNING_INTERVAL_SECONDS:
            cls._last_warning = now
            logger.warning(
                "Valkey unavailable during %s (%s); serving without cache for %.0fs",
                operation,
                exc.__class__.__name__,
                CIRCUIT_OPEN_SECONDS,
            )

    @classmethod
    def reset_circuit(cls) -> None:
        cls._circuit_open_until = 0.0

    def _call(self, operation: str, fallback, func, *args, **kwargs):
        if self._circuit_open():
            return fallback
        try:
            return func(*args, **kwargs)
        except UNAVAILABLE as exc:
            self._trip(operation, exc)
            return fallback

    # -- cache API ---------------------------------------------------------------------
    def get(self, key, default=None, version=None):
        return self._call("get", default, super().get, key, default, version)

    def set(self, key, value, timeout=DEFAULT_TIMEOUT, version=None):
        return self._call("set", None, super().set, key, value, timeout, version)

    def add(self, key, value, timeout=DEFAULT_TIMEOUT, version=None):
        return self._call("add", False, super().add, key, value, timeout, version)

    def touch(self, key, timeout=DEFAULT_TIMEOUT, version=None):
        return self._call("touch", False, super().touch, key, timeout, version)

    def delete(self, key, version=None):
        return self._call("delete", False, super().delete, key, version)

    def has_key(self, key, version=None):
        return self._call("has_key", False, super().has_key, key, version)

    def incr(self, key, delta=1, version=None):
        # A missing key still raises ValueError (normal cache semantics); an outage returns 0.
        return self._call("incr", 0, super().incr, key, delta, version)

    def get_many(self, keys, version=None):
        return self._call("get_many", {}, super().get_many, keys, version)

    def set_many(self, data, timeout=DEFAULT_TIMEOUT, version=None):
        return self._call("set_many", list(data), super().set_many, data, timeout, version)

    def delete_many(self, keys, version=None):
        return self._call("delete_many", None, super().delete_many, keys, version)

    def clear(self):
        return self._call("clear", False, super().clear)

    # -- health ------------------------------------------------------------------------
    def ping(self) -> bool:
        """True when Valkey answers PING (bypasses the circuit breaker on purpose)."""
        try:
            return bool(self._cache.get_client(write=True).ping())
        except UNAVAILABLE:
            return False
