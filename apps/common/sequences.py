from django.db import transaction

from apps.common.models import Sequence


def next_value(name: str, start: int = 1) -> int:
    """Atomically increment and return the named sequence."""
    with transaction.atomic():
        Sequence.objects.get_or_create(name=name, defaults={"last_value": start - 1})
        sequence = Sequence.objects.select_for_update().get(name=name)
        sequence.last_value += 1
        sequence.save(update_fields=["last_value"])
        return sequence.last_value


def next_number(prefix: str, start: int = 1001) -> str:
    """Return the next formatted business number, e.g. ``PAT-1001``."""
    return f"{prefix}-{next_value(prefix, start=start)}"
