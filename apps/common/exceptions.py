"""Domain exceptions and the global DRF exception handler.

Every error leaves the API as::

    {"success": false, "message": "...", "error_code": "...", "errors": {...}}
"""

import logging

from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import Http404
from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.serializers import as_serializer_error
from rest_framework.views import exception_handler as drf_exception_handler

logger = logging.getLogger("his.errors")


class BusinessRuleError(exceptions.APIException):
    """A request that is well-formed but violates a business rule."""

    status_code = status.HTTP_400_BAD_REQUEST
    default_detail = "Business rule violation."
    default_code = "business_rule_violation"

    def __init__(
        self, message: str | None = None, errors: dict | None = None, code: str | None = None
    ):
        self.message = message or self.default_detail
        self.errors = errors or {}
        self.error_code = code or self.default_code
        super().__init__(detail=self.message, code=self.error_code)


class ConflictError(BusinessRuleError):
    """The request conflicts with the current state (duplicates, double processing)."""

    status_code = status.HTTP_409_CONFLICT
    default_detail = "The request conflicts with the current state of the resource."
    default_code = "conflict"


class InvalidTransitionError(ConflictError):
    default_detail = "This status transition is not allowed."
    default_code = "invalid_transition"


DEFAULT_ERROR_MESSAGES = {
    status.HTTP_400_BAD_REQUEST: "Validation failed.",
    status.HTTP_401_UNAUTHORIZED: "Authentication credentials were not provided or are invalid.",
    status.HTTP_403_FORBIDDEN: "You do not have permission to perform this action.",
    status.HTTP_404_NOT_FOUND: "The requested resource was not found.",
    status.HTTP_405_METHOD_NOT_ALLOWED: "Method not allowed.",
    status.HTTP_409_CONFLICT: "Request conflicts with the current state.",
    status.HTTP_429_TOO_MANY_REQUESTS: "Too many requests. Please retry later.",
}


def _failure_message(context: dict, fallback: str) -> str:
    view = context.get("view") if context else None
    action = getattr(view, "action", None)
    messages = getattr(view, "failure_messages", None) or {}
    return messages.get(action) or fallback


def _normalise_errors(data) -> dict:
    if isinstance(data, dict):
        if set(data.keys()) <= {"detail", "code", "messages"} and "detail" in data:
            return {"detail": [str(data["detail"])]}
        return data
    if isinstance(data, list):
        return {"non_field_errors": data}
    return {"detail": [str(data)]}


def api_exception_handler(exc, context):
    if isinstance(exc, DjangoValidationError):
        exc = exceptions.ValidationError(detail=as_serializer_error(exc))
    elif isinstance(exc, Http404):
        exc = exceptions.NotFound()
    elif isinstance(exc, DjangoPermissionDenied):
        exc = exceptions.PermissionDenied()

    response = drf_exception_handler(exc, context)
    if response is None:
        logger.exception("Unhandled error while processing request", exc_info=exc)
        return Response(
            {
                "success": False,
                "message": "An unexpected error occurred. Please contact support.",
                "error_code": "server_error",
                "errors": {},
            },
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    if isinstance(exc, BusinessRuleError):
        message = exc.message
        errors = exc.errors
        error_code = exc.error_code
    elif isinstance(exc, exceptions.ValidationError):
        message = _failure_message(context, DEFAULT_ERROR_MESSAGES[status.HTTP_400_BAD_REQUEST])
        errors = _normalise_errors(response.data)
        error_code = "validation_error"
    else:
        detail = getattr(exc, "detail", None)
        if isinstance(detail, dict):
            message = str(detail.get("detail", DEFAULT_ERROR_MESSAGES.get(response.status_code)))
        elif detail is not None:
            message = str(detail)
        else:
            message = DEFAULT_ERROR_MESSAGES.get(response.status_code, "Request failed.")
        errors = _normalise_errors(response.data)
        codes = exc.get_codes() if hasattr(exc, "get_codes") else None
        error_code = codes if isinstance(codes, str) else getattr(exc, "default_code", "error")

    if response.status_code >= 500:
        logger.error("Server error: %s", message)
    else:
        logger.info("Request rejected status=%s code=%s", response.status_code, error_code)

    response.data = {
        "success": False,
        "message": message,
        "error_code": error_code,
        "errors": errors,
    }
    return response
