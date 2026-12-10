from rest_framework import status as http_status
from rest_framework.response import Response


def api_response(data=None, message: str = "", status: int = http_status.HTTP_200_OK) -> Response:
    """Build an enveloped success response."""
    return Response(
        {"success": True, "message": message or "Request processed successfully", "data": data},
        status=status,
    )
