from datetime import date

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import NotFound

from apps.accounts.models import DoctorProfile
from apps.appointments.models import Appointment
from apps.checkins.models import CheckIn
from apps.common.exceptions import BusinessRuleError, ConflictError, InvalidTransitionError
from apps.common.sequences import next_value
from apps.patients.services import ensure_patient_active
from apps.workflow import services as workflow
from apps.workflow.models import ActivityLog, Visit

Status = CheckIn.Status


def generate_token(doctor: DoctorProfile, queue_date: date) -> tuple[int, str]:
    """Return the next ``(queue_number, token_number)`` for a doctor's daily queue."""
    queue_number = next_value(f"QUEUE-{doctor.pk}-{queue_date:%Y%m%d}")
    token = f"TKN-{queue_date:%Y%m%d}-{doctor.doctor_code}-{queue_number:03d}"
    return queue_number, token


@transaction.atomic
def check_in(appointment: Appointment, *, actor) -> CheckIn:
    appointment = (
        Appointment.objects.select_for_update(of=("self",))
        .select_related("patient", "doctor")
        .get(pk=appointment.pk)
    )
    existing = CheckIn.objects.filter(appointment=appointment).first()
    if existing is not None:
        raise ConflictError(
            "Patient is already checked in for this appointment.",
            errors={"appointment": [f"Existing token: {existing.token_number}"]},
            code="duplicate_checkin",
        )
    ensure_patient_active(appointment.patient, "check in")
    if appointment.status != Appointment.Status.SCHEDULED:
        raise InvalidTransitionError(
            f"Only SCHEDULED appointments can be checked in (current: {appointment.status}).",
            errors={"appointment": [f"Appointment status is {appointment.status}."]},
        )
    today = timezone.localdate()
    if appointment.appointment_date != today:
        raise BusinessRuleError(
            "Check-in is only allowed on the appointment date.",
            errors={
                "appointment": [f"Appointment is scheduled for {appointment.appointment_date}."]
            },
            code="invalid_checkin_date",
        )
    visit = workflow.lock_visit(appointment.visit.pk)
    queue_number, token = generate_token(appointment.doctor, today)
    try:
        with transaction.atomic():
            checkin = CheckIn.objects.create(
                appointment=appointment,
                visit=visit,
                patient=appointment.patient,
                doctor=appointment.doctor,
                queue_date=today,
                queue_number=queue_number,
                token_number=token,
                checked_in_by=actor,
            )
    except IntegrityError as exc:
        raise ConflictError(
            "Patient is already checked in for this appointment.", code="duplicate_checkin"
        ) from exc
    appointment.status = Appointment.Status.CHECKED_IN
    appointment.save(update_fields=["status", "updated_at"])
    workflow.transition(
        visit,
        Visit.Stage.CHECKED_IN,
        actor=actor,
        action=ActivityLog.Action.CHECKED_IN,
        message=f"Checked in with queue token {token}",
        metadata={"token": token, "queue_number": queue_number},
    )
    return checkin


def queue_position(checkin: CheckIn) -> int:
    """Number of patients ahead of this one in the waiting queue (0 = next)."""
    if checkin.status != Status.WAITING:
        return 0
    return CheckIn.objects.filter(
        doctor=checkin.doctor,
        queue_date=checkin.queue_date,
        status=Status.WAITING,
        queue_number__lt=checkin.queue_number,
    ).count()


@transaction.atomic
def call_patient(checkin: CheckIn, *, actor) -> CheckIn:
    checkin = CheckIn.objects.select_for_update().get(pk=checkin.pk)
    if checkin.status != Status.WAITING:
        raise InvalidTransitionError(
            f"Only WAITING patients can be called (current: {checkin.status}).",
            errors={"status": [checkin.status]},
        )
    busy = CheckIn.objects.filter(
        doctor=checkin.doctor, queue_date=checkin.queue_date, status=Status.IN_PROGRESS
    ).exclude(pk=checkin.pk)
    if busy.exists():
        raise ConflictError(
            "Doctor already has a patient in progress. Complete it before calling the next one.",
            errors={"queue": [f"In progress: {busy.first().token_number}"]},
            code="doctor_busy",
        )
    checkin.status = Status.IN_PROGRESS
    checkin.called_at = timezone.now()
    checkin.save(update_fields=["status", "called_at", "updated_at"])
    workflow.log_activity(
        patient=checkin.patient,
        visit=checkin.visit,
        action=ActivityLog.Action.QUEUE_CALLED,
        message=f"Token {checkin.token_number} called for consultation",
        actor=actor,
    )
    return checkin


def call_next(doctor: DoctorProfile, *, actor) -> CheckIn:
    nxt = (
        CheckIn.objects.filter(
            doctor=doctor, queue_date=timezone.localdate(), status=Status.WAITING
        )
        .order_by("queue_number")
        .first()
    )
    if nxt is None:
        raise NotFound("No patients are waiting in this doctor's queue.")
    return call_patient(nxt, actor=actor)


def mark_in_progress(checkin: CheckIn) -> None:
    if checkin.status == Status.WAITING:
        checkin.status = Status.IN_PROGRESS
        checkin.called_at = timezone.now()
        checkin.save(update_fields=["status", "called_at", "updated_at"])


def mark_completed(checkin: CheckIn) -> None:
    checkin.status = Status.COMPLETED
    checkin.completed_at = timezone.now()
    checkin.save(update_fields=["status", "completed_at", "updated_at"])
