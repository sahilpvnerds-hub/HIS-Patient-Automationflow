"""ResilientValkeyCache: an unreachable Valkey behaves like an empty cache, never an error."""

import time

import pytest

from apps.common.cache_backend import ResilientValkeyCache

pytestmark = [pytest.mark.unit]

# Port 1 on localhost: connection refused immediately, no server needed.
UNREACHABLE = "redis://127.0.0.1:1/0"


@pytest.fixture
def down_cache():
    ResilientValkeyCache.reset_circuit()
    cache = ResilientValkeyCache(
        UNREACHABLE,
        {"KEY_PREFIX": "test", "OPTIONS": {"socket_connect_timeout": 0.2, "socket_timeout": 0.2}},
    )
    yield cache
    ResilientValkeyCache.reset_circuit()


def test_every_operation_degrades_to_a_miss(down_cache):
    assert down_cache.get("k", "default") == "default"
    ResilientValkeyCache.reset_circuit()
    assert down_cache.set("k", 1) is None
    assert down_cache.add("k", 1) is False
    assert down_cache.touch("k") is False
    assert down_cache.delete("k") is False
    assert down_cache.has_key("k") is False
    assert down_cache.incr("k") == 0
    assert down_cache.get_many(["a", "b"]) == {}
    assert down_cache.set_many({"a": 1}) == ["a"]
    assert down_cache.delete_many(["a"]) is None
    assert down_cache.clear() is False


def test_circuit_breaker_skips_valkey_after_a_failure(down_cache, monkeypatch):
    down_cache.get("k")
    assert ResilientValkeyCache._circuit_open()

    def must_not_run(*args, **kwargs):
        raise AssertionError("Valkey was called while the circuit was open")

    monkeypatch.setattr("django.core.cache.backends.redis.RedisCache.get", must_not_run)
    started = time.monotonic()
    assert down_cache.get("k", "fallback") == "fallback"
    assert time.monotonic() - started < 0.05


def test_ping_reports_unavailable(down_cache):
    assert down_cache.ping() is False


def test_missing_key_still_raises_value_error_on_incr(monkeypatch, down_cache):
    def missing(*args, **kwargs):
        raise ValueError("Key 'k' not found.")

    monkeypatch.setattr("django.core.cache.backends.redis.RedisCache.incr", missing)
    with pytest.raises(ValueError):
        down_cache.incr("k")
