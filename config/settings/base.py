"""Base settings shared by every environment.

All secrets and environment-specific values come from environment variables
(optionally loaded from a local ``.env`` file). Nothing sensitive is hardcoded.
"""

import os
from datetime import timedelta
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent.parent
load_dotenv(BASE_DIR / ".env")


def env(name: str, default: str | None = None, required: bool = False) -> str | None:
    value = os.environ.get(name, default)
    if required and not value:
        raise ImproperlyConfigured(f"Environment variable {name} is required.")
    return value


def env_bool(name: str, default: bool = False) -> bool:
    return str(os.environ.get(name, str(default))).strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


SECRET_KEY = env("DJANGO_SECRET_KEY")
DEBUG = env_bool("DJANGO_DEBUG", False)
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")

PROJECT_NAME = "HIS Patient Flow"

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # third party
    "rest_framework",
    "rest_framework_simplejwt.token_blacklist",
    "django_filters",
    "drf_spectacular",
    # local
    "apps.common",
    "apps.accounts",
    "apps.patients",
    "apps.workflow",
    "apps.appointments",
    "apps.checkins",
    "apps.consultations",
    "apps.prescriptions",
    "apps.laboratory",
    "apps.billing",
    "apps.discharges",
    "apps.notifications",
    "apps.messaging",
    "apps.qa_dashboard",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "apps.common.middleware.RequestLogMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# --- Database -------------------------------------------------------------
# PostgreSQL is the supported database. DB_ENGINE=sqlite exists only as an
# escape hatch for quick experiments without a database server.
DB_ENGINE = env("DB_ENGINE", "postgres")
if DB_ENGINE == "sqlite":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / env("SQLITE_NAME", "db.sqlite3"),
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": env("POSTGRES_DB", "his_patient_flow"),
            "USER": env("POSTGRES_USER", "his_user"),
            "PASSWORD": env("POSTGRES_PASSWORD", ""),
            "HOST": env("POSTGRES_HOST", "localhost"),
            "PORT": env("POSTGRES_PORT", "5432"),
            "CONN_MAX_AGE": int(env("POSTGRES_CONN_MAX_AGE", "60")),
            "ATOMIC_REQUESTS": False,
        }
    }

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_USER_MODEL = "accounts.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = env("TIME_ZONE", "UTC")
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / env("MEDIA_DIR", "media")
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}
DATA_UPLOAD_MAX_MEMORY_SIZE = 6 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 6 * 1024 * 1024

LOGIN_URL = "/admin/login/"

# --- Django REST Framework ------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        # JWT authentication with a short-lived, invalidated-on-change user cache (Valkey).
        "apps.accounts.authentication.CachedJWTAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["apps.common.renderers.EnvelopeJSONRenderer"],
    "DEFAULT_PARSER_CLASSES": [
        "rest_framework.parsers.JSONParser",
        "rest_framework.parsers.MultiPartParser",
        "rest_framework.parsers.FormParser",
    ],
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ],
    "DEFAULT_PAGINATION_CLASS": "apps.common.pagination.StandardPagination",
    "PAGE_SIZE": 20,
    "EXCEPTION_HANDLER": "apps.common.exceptions.api_exception_handler",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_THROTTLE_CLASSES": [
        "apps.common.throttling.AnonThrottle",
        "apps.common.throttling.UserThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": env("THROTTLE_ANON", "60/min"),
        "user": env("THROTTLE_USER", "600/min"),
        "login": env("THROTTLE_LOGIN", "10/min"),
    },
    "TEST_REQUEST_DEFAULT_FORMAT": "json",
    "DATE_INPUT_FORMATS": ["%Y-%m-%d"],
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=int(env("JWT_ACCESS_MINUTES", "30"))),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=int(env("JWT_REFRESH_DAYS", "1"))),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "UPDATE_LAST_LOGIN": True,
    "ALGORITHM": "HS256",
    "SIGNING_KEY": env("JWT_SIGNING_KEY") or SECRET_KEY,
    "AUTH_HEADER_TYPES": ("Bearer",),
}

SPECTACULAR_SETTINGS = {
    "TITLE": "HIS Patient Flow API",
    "DESCRIPTION": (
        "Hospital Patient Flow Management REST API. Every response uses the envelope "
        "`{success, message, data}` (or `{success, message, errors}` on failure). "
        "Authenticate with `POST /api/v1/auth/login/` and send `Authorization: Bearer <access>`."
    ),
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "SCHEMA_PATH_PREFIX": r"/api/v1",
    "ENUM_NAME_OVERRIDES": {
        "PatientStatusEnum": "apps.patients.models.Patient.Status",
        "AppointmentStatusEnum": "apps.appointments.models.Appointment.Status",
        "CheckInStatusEnum": "apps.checkins.models.CheckIn.Status",
        "ConsultationStatusEnum": "apps.consultations.models.Consultation.Status",
        "PrescriptionStatusEnum": "apps.prescriptions.models.Prescription.Status",
        "LabRequestStatusEnum": "apps.laboratory.models.LabRequest.Status",
        "InvoiceStatusEnum": "apps.billing.models.Invoice.Status",
        "PaymentStatusEnum": "apps.billing.models.Payment.Status",
        "DischargeStatusEnum": "apps.discharges.models.Discharge.Status",
        "TestRunStatusEnum": "apps.qa_dashboard.models.TestRun.Status",
        "EmailNotificationStatusEnum": "apps.notifications.models.EmailNotificationLog.Status",
        "VisitStageEnum": "apps.workflow.models.Visit.Stage",
    },
    "SECURITY": [{"jwtAuth": []}],
}

# --- Email / alerting -----------------------------------------------------
EMAIL_BACKEND = env("EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
EMAIL_HOST = env("SMTP_HOST", "localhost")
EMAIL_PORT = int(env("SMTP_PORT", "1025"))
EMAIL_HOST_USER = env("SMTP_USERNAME", "")
EMAIL_HOST_PASSWORD = env("SMTP_PASSWORD", "")
EMAIL_USE_TLS = env_bool("SMTP_USE_TLS", False)
EMAIL_USE_SSL = env_bool("SMTP_USE_SSL", False)
EMAIL_TIMEOUT = int(env("SMTP_TIMEOUT", "20"))
DEFAULT_FROM_EMAIL = env("ALERT_EMAIL_FROM", "his-qa-alerts@example.com")
ALERT_EMAIL_TO = env_list("ALERT_EMAIL_TO")
ALERT_DEDUP_WINDOW_HOURS = int(env("ALERT_DEDUP_WINDOW_HOURS", "24"))
ALERT_SEND_SUCCESS = env_bool("ALERT_SEND_SUCCESS", False)

# --- Cache: Valkey ----------------------------------------------------------
# Valkey speaks the Redis protocol, so Django's built-in Redis backend works unchanged. The
# resilient subclass turns an unreachable Valkey into cache misses instead of HTTP 500s.
# Without VALKEY_URL a per-process memory cache is used (fine for one dev process only:
# throttling and login lockout are then NOT shared between gunicorn workers).
VALKEY_URL = env("VALKEY_URL", "")
if VALKEY_URL:
    CACHES = {
        "default": {
            "BACKEND": "apps.common.cache_backend.ResilientValkeyCache",
            "LOCATION": VALKEY_URL,
            "KEY_PREFIX": env("CACHE_KEY_PREFIX", "his"),
            "TIMEOUT": 300,
            "OPTIONS": {
                "socket_connect_timeout": float(env("VALKEY_CONNECT_TIMEOUT", "0.5")),
                "socket_timeout": float(env("VALKEY_SOCKET_TIMEOUT", "0.5")),
                "health_check_interval": 30,
            },
        }
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "his-local",
        }
    }
AVAILABILITY_CACHE_SECONDS = int(env("AVAILABILITY_CACHE_SECONDS", "300"))
AUTH_USER_CACHE_SECONDS = int(env("AUTH_USER_CACHE_SECONDS", "60"))
# FRD LOG-05: proposed five consecutive failures -> 15 minute lockout (business approval pending).
LOGIN_LOCKOUT_THRESHOLD = int(env("LOGIN_LOCKOUT_THRESHOLD", "5"))
LOGIN_LOCKOUT_MINUTES = int(env("LOGIN_LOCKOUT_MINUTES", "15"))

# --- Messaging: RabbitMQ ----------------------------------------------------
# Domain events are written to the outbox table in the same DB transaction as the change;
# `manage.py run_outbox_relay` publishes them and `manage.py run_event_worker` consumes them.
RABBITMQ_URL = env("RABBITMQ_URL", "")
MESSAGING_EXCHANGE = env("MESSAGING_EXCHANGE", "his.events")
MESSAGING_QUEUE_PREFIX = env("MESSAGING_QUEUE_PREFIX", "his")  # queues: his.notifications ...
MESSAGING_MAX_ATTEMPTS = int(env("MESSAGING_MAX_ATTEMPTS", "5"))
MESSAGING_RETRY_DELAY_SECONDS = int(env("MESSAGING_RETRY_DELAY_SECONDS", "10"))
MESSAGING_PREFETCH = int(env("MESSAGING_PREFETCH", "10"))
OUTBOX_RELAY_BATCH_SIZE = int(env("OUTBOX_RELAY_BATCH_SIZE", "100"))
OUTBOX_RELAY_POLL_SECONDS = float(env("OUTBOX_RELAY_POLL_SECONDS", "1.0"))
OUTBOX_MAX_BACKOFF_SECONDS = int(env("OUTBOX_MAX_BACKOFF_SECONDS", "300"))

# --- Business configuration -----------------------------------------------
MAX_ADVANCE_BOOKING_DAYS = int(env("MAX_ADVANCE_BOOKING_DAYS", "90"))
BILLING_TAX_RATE = env("BILLING_TAX_RATE", "0.00")  # fraction, e.g. "0.05" for 5%
LAB_REPORT_MAX_UPLOAD_MB = int(env("LAB_REPORT_MAX_UPLOAD_MB", "5"))

# --- QA dashboard ---------------------------------------------------------
GITHUB_REPOSITORY = env("GITHUB_REPOSITORY", "")
GITHUB_TOKEN = env("GITHUB_TOKEN", "")
GITHUB_WORKFLOW_FILE = env("GITHUB_WORKFLOW_FILE", "django-ci.yml")
QA_INGEST_TOKEN = env("QA_INGEST_TOKEN", "")

# --- Logging --------------------------------------------------------------
LOG_LEVEL = env("LOG_LEVEL", "INFO")
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "standard": {
            "format": "%(asctime)s %(levelname)s %(name)s %(message)s",
        },
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "standard"},
    },
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
    "loggers": {
        "django.db.backends": {"level": "WARNING"},
        # pika logs every failed reconnect as ERROR with a traceback; the relay and worker
        # already log each outage once per retry (his.messaging), so keep pika quiet.
        "pika": {"level": "CRITICAL"},
        "his": {"handlers": ["console"], "level": LOG_LEVEL, "propagate": False},
    },
}
