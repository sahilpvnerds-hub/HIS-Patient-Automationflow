import re

from django.core.exceptions import ValidationError

NAME_RE = re.compile(r"^[A-Za-z][A-Za-z .'\-]{0,99}$")
MOBILE_RE = re.compile(r"^\+?[1-9]\d{9,14}$")


def validate_person_name(value: str) -> None:
    if not NAME_RE.match(value or ""):
        raise ValidationError(
            "Name must start with a letter and contain only letters, spaces, apostrophes, "
            "periods or hyphens."
        )


def validate_mobile(value: str) -> None:
    if not MOBILE_RE.match(value or ""):
        raise ValidationError(
            "Enter a valid mobile number with 10-15 digits (optionally prefixed with '+')."
        )


class UppercaseCodeMixin:
    """Serializer mixin: upper-case ``code`` *before* field/unique validators run."""

    def to_internal_value(self, data):
        if hasattr(data, "get") and isinstance(data.get("code"), str):
            data = data.copy()
            data["code"] = data["code"].strip().upper()
        return super().to_internal_value(data)
