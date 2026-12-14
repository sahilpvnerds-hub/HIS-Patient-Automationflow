"""OpenAPI description for the cached JWT authentication (same "jwtAuth" scheme as before)."""

from drf_spectacular.contrib.rest_framework_simplejwt import SimpleJWTScheme


class CachedJWTScheme(SimpleJWTScheme):
    target_class = "apps.accounts.authentication.CachedJWTAuthentication"
