"""Centralised patient-journey workflow service.

Every module changes a visit's stage exclusively through :func:`transition`, which
locks the visit row, validates the move against :data:`ALLOWED_TRANSITIONS` and
writes an :class:`ActivityLog` entry in the same database transaction.
"""

import logging

from django.db import transaction
from django.utils import timezone

from apps.common.exceptions import InvalidTransitionError
from apps.common.sequences import next_number
from apps.messaging.events import record_activity_event
from apps.workflow.models import ActivityLog, Visit

logger = logging.getLogger("his.workflow")

Stage = Visit.Stage
Action = ActivityLog.Action

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    Stage.SCHEDULED: frozenset({Stage.CHECKED_IN, Stage.CANCELLED}),
    Stage.CHECKED_IN: frozenset({Stage.IN_CONSULTATION, Stage.CANCELLED}),
    Stage.IN_CONSULTATION: frozenset({Stage.CONSULTATION_COMPLETED, Stage.LAB_PENDING}),
    Stage.CONSULTATION_COMPLETED: frozenset({Stage.LAB_PENDING, Stage.BILLED}),
    Stage.LAB_PENDING: frozenset({Stage.LAB_COMPLETED}),
    Stage.LAB_COMPLETED: frozenset({Stage.LAB_PENDING, Stage.BILLED}),
    Stage.BILLED: frozenset({Stage.PAID}),
    Stage.PAID: frozenset({Stage.DISCHARGED}),
    Stage.DISCHARGED: frozenset(),
    Stage.CANCELLED: frozenset(),
}
TERMINAL_STAGES = frozenset({Stage.DISCHARGED, Stage.CANCELLED})

# Stages in which clinical orders (prescriptions / lab requests) may still be placed.
ORDERABLE_STAGES = frozenset(
    {Stage.IN_CONSULTATION, Stage.CONSULTATION_COMPLETED, Stage.LAB_PENDING, Stage.LAB_COMPLETED}
)
# Stages from which billing may start (consultation done, no labs outstanding).
BILLABLE_STAGES = frozenset({Stage.CONSULTATION_COMPLETED, Stage.LAB_COMPLETED})


def can_transition(from_stage: str, to_stage: str) -> bool:
    return to_stage in ALLOWED_TRANSITIONS.get(from_stage, frozenset())


def log_activity(
    *,
    patient,
    action: str,
    message: str,
    actor=None,
    visit: Visit | None = None,
    from_stage: str = "",
    to_stage: str = "",
    metadata: dict | None = None,
) -> ActivityLog:
    with transaction.atomic():
        activity = ActivityLog.objects.create(
            patient=patient,
            visit=visit,
            action=action,
            message=message[:255],
            from_stage=from_stage,
            to_stage=to_stage,
            performed_by=actor if actor is not None and actor.is_authenticated else None,
            metadata=metadata or {},
        )
        # Transactional outbox: the event commits (or rolls back) together with the change.
        record_activity_event(activity)
    return activity


def require_stage(visit: Visit, allowed: frozenset | set, operation: str) -> None:
    """Raise a 409 if ``visit`` is not in one of the ``allowed`` stages."""
    if visit.stage not in allowed:
        raise InvalidTransitionError(
            f"Cannot {operation} while the visit is in {visit.stage} stage.",
            errors={
                "visit_stage": [visit.stage],
                "allowed_stages": sorted(str(s) for s in allowed),
            },
        )


@transaction.atomic
def start_visit(*, appointment, actor) -> Visit:
    visit = Visit.objects.create(
        visit_number=next_number("VIS"),
        patient=appointment.patient,
        appointment=appointment,
        doctor=appointment.doctor,
        stage=Stage.SCHEDULED,
    )
    log_activity(
        patient=appointment.patient,
        visit=visit,
        action=Action.APPOINTMENT_BOOKED,
        message=(
            f"Appointment {appointment.appointment_number} booked with {appointment.doctor.name}"
        ),
        actor=actor,
        to_stage=Stage.SCHEDULED,
        metadata={"appointment": appointment.appointment_number},
    )
    return visit


@transaction.atomic
def transition(
    visit: Visit,
    to_stage: str,
    *,
    actor,
    action: str,
    message: str,
    metadata: dict | None = None,
) -> Visit:
    locked = Visit.objects.select_for_update().get(pk=visit.pk)
    from_stage = locked.stage
    if not can_transition(from_stage, to_stage):
        logger.warning(
            "Rejected workflow transition visit=%s %s->%s",
            locked.visit_number,
            from_stage,
            to_stage,
        )
        raise InvalidTransitionError(
            f"Invalid workflow transition from {from_stage} to {to_stage}.",
            errors={
                "stage": [f"{from_stage} -> {to_stage} is not permitted."],
                "allowed_next_stages": sorted(ALLOWED_TRANSITIONS.get(from_stage, [])),
            },
        )
    locked.stage = to_stage
    if to_stage in TERMINAL_STAGES:
        locked.closed_at = timezone.now()
    locked.save(update_fields=["stage", "closed_at", "updated_at"])
    visit.stage = locked.stage
    visit.closed_at = locked.closed_at
    log_activity(
        patient=locked.patient,
        visit=locked,
        action=action,
        message=message,
        actor=actor,
        from_stage=from_stage,
        to_stage=to_stage,
        metadata=metadata,
    )
    logger.info("Visit %s moved %s -> %s", locked.visit_number, from_stage, to_stage)
    return locked


def lock_visit(visit_id: int) -> Visit:
    return (
        Visit.objects.select_for_update(of=("self",))
        .select_related("patient", "doctor")
        .get(pk=visit_id)
    )
