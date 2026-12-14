"""Settings for the automated test suite (local and GitHub Actions)."""

import tempfile

from .base import *  # noqa: F403
from .base import env

DEBUG = False
SECRET_KEY = env("DJANGO_SECRET_KEY") or "test-only-secret-key-not-for-production"
SIMPLE_JWT["SIGNING_KEY"] = SECRET_KEY  # noqa: F405

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]  # fast hashing in tests
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
ALERT_EMAIL_TO = ["qa-team@example.com"]
MEDIA_ROOT = tempfile.mkdtemp(prefix="his-test-media-")
STORAGES["staticfiles"] = {  # noqa: F405
    "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
}
REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"] = {  # noqa: F405
    "anon": "10000/min",
    "user": "10000/min",
    "login": "10000/min",
}
# The default suite uses an in-process cache (cleared before every test) and never needs a
# running broker. tests/integration/test_messaging_live.py exercises real RabbitMQ and Valkey
# through RABBITMQ_URL / VALKEY_URL when those services are available (always in CI).
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "his-tests",
    }
}
GITHUB_REPOSITORY = ""
GITHUB_TOKEN = ""  # nosec B105 - empty: GitHub API disabled in tests
LOGGING["root"]["level"] = "WARNING"  # noqa: F405
LOGGING["loggers"]["his"]["level"] = "WARNING"  # noqa: F405

# Static files are served by runserver / not needed in tests.
MIDDLEWARE = [m for m in MIDDLEWARE if "whitenoise" not in m]  # noqa: F405
