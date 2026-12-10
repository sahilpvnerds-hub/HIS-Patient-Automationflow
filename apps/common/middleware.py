import logging
import time
import uuid

logger = logging.getLogger("his.requests")


class RequestLogMiddleware:
    """Logs method, path, status and latency for every request.

    Request/response bodies are never logged because they may contain patient data.
    A request id is propagated through the ``X-Request-ID`` header for tracing.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
        request.request_id = request_id[:64]
        started = time.perf_counter()
        response = self.get_response(request)
        duration_ms = (time.perf_counter() - started) * 1000
        user = getattr(request, "user", None)
        user_id = user.pk if user is not None and user.is_authenticated else None
        level = logging.WARNING if response.status_code >= 500 else logging.INFO
        logger.log(
            level,
            "request_id=%s method=%s path=%s status=%s duration_ms=%.1f user_id=%s",
            request.request_id,
            request.method,
            request.path,
            response.status_code,
            duration_ms,
            user_id,
        )
        response["X-Request-ID"] = request.request_id
        return response
