from rest_framework.permissions import BasePermission


class RolePermission(BasePermission):
    """Action-level role check.

    Views declare ``role_permissions = {"list": {...roles}, "create": {...}, "*": {...}}``.
    ``"*"`` is the fallback for actions not listed. A missing mapping denies access.
    Object/row level restrictions are enforced by role-scoped querysets (selectors).
    """

    message = "Your role is not permitted to perform this action."

    def has_permission(self, request, view) -> bool:
        user = request.user
        if not user or not user.is_authenticated:
            return False
        if getattr(view, "action_map", None) is not None and view.action is None:
            # HTTP method not routed on this viewset: let DRF answer 405 Method Not Allowed.
            return True
        mapping = getattr(view, "role_permissions", None)
        if mapping is None:
            return False
        action = getattr(view, "action", None) or request.method.lower()
        allowed = mapping.get(action, mapping.get("*"))
        if allowed is None:
            return False
        return getattr(user, "role", None) in allowed
