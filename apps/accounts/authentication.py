"""JWT authentication with a short-lived Valkey cache of the user row.

Without it every API request runs ``SELECT ... FROM accounts_user`` to rebuild
``request.user``. The cached copy lives at most AUTH_USER_CACHE_SECONDS and is deleted the
moment the user row changes (role, deactivation, block - see apps/accounts/signals.py), which
is what FRD MAP-08 / "Urgent access removal" requires: the next protected request after
disabling an account must fail, not the next request after the cache expires.
"""

from __future__ import annotations

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import InvalidToken
from rest_framework_simplejwt.settings import api_settings


def user_cache_key(user_id) -> str:
    return f"auth-user:{user_id}"


def forget_user(user_id) -> None:
    """Remove the cached user now and once more when the current transaction commits."""
    key = user_cache_key(user_id)
    cache.delete(key)
    transaction.on_commit(lambda: cache.delete(key))


class CachedJWTAuthentication(JWTAuthentication):
    def get_user(self, validated_token):
        if api_settings.CHECK_REVOKE_TOKEN:
            # Token revocation compares against the live password hash: never use a copy.
            return super().get_user(validated_token)
        try:
            user_id = validated_token[api_settings.USER_ID_CLAIM]
        except KeyError as exc:
            raise InvalidToken("Token contained no recognizable user identification") from exc
        key = user_cache_key(user_id)
        user = cache.get(key)
        if user is None:
            # Raises AuthenticationFailed for unknown or inactive users: those are never cached.
            user = super().get_user(validated_token)
            if settings.AUTH_USER_CACHE_SECONDS > 0:
                cache.set(key, user, settings.AUTH_USER_CACHE_SECONDS)
        return user
