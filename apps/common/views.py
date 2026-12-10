from django.db import connection
from django.http import JsonResponse
from django.views import defaults
from django.views.decorators.http import require_GET


@require_GET
def health_check(request):
    """Liveness/readiness probe used by Docker and CI."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        database = "ok"
    except Exception:  # pragma: no cover - only when the DB is down
        database = "unavailable"
    status = 200 if database == "ok" else 503
    return JsonResponse(
        {"success": status == 200, "message": "Service health", "data": {"database": database}},
        status=status,
    )


def _is_api(request) -> bool:
    return request.path.startswith("/api/")


def not_found(request, exception=None):
    """JSON 404 for API paths; Django's default page elsewhere."""
    if _is_api(request):
        return JsonResponse(
            {
                "success": False,
                "message": "The requested resource was not found.",
                "error_code": "not_found",
                "errors": {},
            },
            status=404,
        )
    return defaults.page_not_found(request, exception)


def server_error(request):
    if _is_api(request):
        return JsonResponse(
            {
                "success": False,
                "message": "An unexpected error occurred. Please contact support.",
                "error_code": "server_error",
                "errors": {},
            },
            status=500,
        )
    return defaults.server_error(request)
