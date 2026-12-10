from rest_framework.renderers import JSONRenderer

DEFAULT_SUCCESS_MESSAGES = {
    "GET": "Data retrieved successfully",
    "POST": "Request processed successfully",
    "PUT": "Updated successfully",
    "PATCH": "Updated successfully",
    "DELETE": "Deleted successfully",
}


class EnvelopeJSONRenderer(JSONRenderer):
    """Wraps every successful payload as ``{"success": true, "message": ..., "data": ...}``.

    Payloads that are already enveloped (contain ``success``) are left untouched. A view
    may customise the message per action through ``success_messages``.
    """

    def render(self, data, accepted_media_type=None, renderer_context=None):
        renderer_context = renderer_context or {}
        response = renderer_context.get("response")
        if response is None or response.status_code == 204:
            return super().render(data, accepted_media_type, renderer_context)

        if not (isinstance(data, dict) and "success" in data):
            if response.status_code < 400:
                data = {
                    "success": True,
                    "message": self._message(renderer_context),
                    "data": data,
                }
            else:
                data = {"success": False, "message": "Request failed.", "errors": data}
        return super().render(data, accepted_media_type, renderer_context)

    @staticmethod
    def _message(renderer_context) -> str:
        response = renderer_context.get("response")
        custom = getattr(response, "message", None)
        if custom:
            return custom
        view = renderer_context.get("view")
        action = getattr(view, "action", None)
        messages = getattr(view, "success_messages", None) or {}
        if action in messages:
            return messages[action]
        request = renderer_context.get("request")
        method = getattr(request, "method", "GET")
        return DEFAULT_SUCCESS_MESSAGES.get(method, "Request processed successfully")
