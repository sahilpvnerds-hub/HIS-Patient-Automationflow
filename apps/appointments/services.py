from datetime import date, datetime, time, timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounts.models import DoctorProfile, DoctorSchedule
from apps.appointments.models import INACTIVE_STATUSES, Appointment
from apps.common.exceptions import BusinessRuleError, ConflictError, InvalidTransitionError
from apps.common.sequences import next_number
from apps.patients.models import Patient
from apps.patients.services import ensure_patient_active
from apps.workflow import services as workflow
from apps.workflow.models import ActivityLog, Visit

Status = Appointment.Status


def _minutes(value: time) -> int:
    return value.hour * 60 + value.minute


def _add_minutes(value: time, minutes: int) -> time:
    return (datetime.combine(date.min, value) + timedelta(minutes=minutes)).time()


def active_appointments():
    return Appointment.objects.exclude(status__in=INACTIVE_STATUSES)


def get_schedule(doctor: DoctorProfile, on_date: date) -> DoctorSchedule | None:
    return doctor.schedules.filter(weekday=on_date.weekday(), is_active=True).first()


def unavailability_reason(doctor: DoctorProfile, on_date: date) -> str | None:
    if not doctor.user.is_active or not doctor.is_accepting_appointments:
        return "Doctor is not accepting appointments."
    if doctor.leaves.filter(date=on_date).exists():
        return f"Doctor is on leave on {on_date.isoformat()}."
    if get_schedule(doctor, on_date) is None:
        return f"Doctor does not consult on {on_date.strftime('%A')}s."
    return None


def doctor_availability(doctor: DoctorProfile, on_date: date) -> dict:
    reason = unavailability_reason(doctor, on_date)
    slots: list[dict] = []
    if reason is None:
        schedule = get_schedule(doctor, on_date)
        booked = set(
            active_appointments()
            .filter(doctor=doctor, appointment_date=on_date)
            .values_list("start_time", flat=True)
        )
        now = timezone.localtime()
        is_today = on_date == now.date()
        cursor = schedule.start_time
        while _minutes(cursor) + schedule.slot_minutes <= _minutes(schedule.end_time):
            end = _add_minutes(cursor, schedule.slot_minutes)
            is_past = on_date < now.date() or (is_today and cursor <= now.time())
            slots.append(
                {
                    "start_time": cursor.strftime("%H:%M"),
                    "end_time": end.strftime("%H:%M"),
                    "is_available": cursor not in booked and not is_past,
                }
            )
            cursor = end
    available = [s for s in slots if s["is_available"]]
    return {
        "doctor_id": doctor.id,
        "doctor": doctor.name,
        "date": on_date.isoformat(),
        "is_available": bool(available),
        "reason": reason or ("" if available else "No free slots on this date."),
        "total_slots": len(slots),
        "available_slots": len(available),
        "slots": slots,
    }


def validate_booking(
    *,
    patient: Patient,
    doctor: DoctorProfile,
    appointment_date: date,
    start_time: time,
    exclude_pk: int | None = None,
) -> time:
    """Validate every booking rule and return the computed slot end time."""
    ensure_patient_active(patient, "book an appointment")
    today = timezone.localdate()
    if appointment_date < today:
        raise BusinessRuleError(
            "Appointment date cannot be in the past.",
            errors={"appointment_date": ["Choose today or a future date."]},
            code="invalid_appointment_date",
        )
    max_date = today + timedelta(days=settings.MAX_ADVANCE_BOOKING_DAYS)
    if appointment_date > max_date:
        raise BusinessRuleError(
            f"Appointments can be booked at most {settings.MAX_ADVANCE_BOOKING_DAYS} days ahead.",
            errors={"appointment_date": [f"Latest bookable date is {max_date.isoformat()}."]},
            code="invalid_appointment_date",
        )
    reason = unavailability_reason(doctor, appointment_date)
    if reason:
        raise BusinessRuleError(reason, errors={"doctor": [reason]}, code="doctor_unavailable")

    schedule = get_schedule(doctor, appointment_date)
    start_m, sched_start, sched_end = (
        _minutes(start_time),
        _minutes(schedule.start_time),
        _minutes(schedule.end_time),
    )
    if (
        start_time.second
        or start_m < sched_start
        or start_m + schedule.slot_minutes > sched_end
        or (start_m - sched_start) % schedule.slot_minutes
    ):
        message = (
            f"Start time must be a {schedule.slot_minutes}-minute slot between "
            f"{schedule.start_time:%H:%M} and {schedule.end_time:%H:%M}."
        )
        raise BusinessRuleError(
            "Requested time is outside the doctor's consultation slots.",
            errors={"start_time": [message]},
            code="invalid_slot",
        )
    if appointment_date == today and start_time <= timezone.localtime().time():
        raise BusinessRuleError(
            "Appointment time has already passed.",
            errors={"start_time": ["Choose a future time slot."]},
            code="invalid_appointment_date",
        )

    others = active_appointments().filter(appointment_date=appointment_date)
    if exclude_pk:
        others = others.exclude(pk=exclude_pk)
    if others.filter(doctor=doctor, start_time=start_time).exists():
        raise ConflictError(
            "Doctor already has an appointment in this time slot.",
            errors={"start_time": ["This slot is already booked. Choose another slot."]},
            code="slot_unavailable",
        )
    if others.filter(patient=patient, start_time=start_time).exists():
        raise ConflictError(
            "Patient already has another appointment at this time.",
            errors={"start_time": ["Patient is already booked in this slot."]},
            code="duplicate_appointment",
        )
    if others.filter(patient=patient, doctor=doctor, status=Status.SCHEDULED).exists():
        raise ConflictError(
            "Patient already has an appointment with this doctor on this date.",
            errors={"appointment_date": ["Duplicate booking for the same doctor and day."]},
            code="duplicate_appointment",
        )
    return _add_minutes(start_time, schedule.slot_minutes)


@transaction.atomic
def book_appointment(
    *,
    patient: Patient,
    doctor: DoctorProfile,
    appointment_date: date,
    start_time: time,
    actor,
    reason: str = "",
    appointment_type: str = Appointment.Type.NEW,
) -> Appointment:
    # Serialise bookings per doctor so two concurrent requests cannot pass validation together.
    doctor = (
        DoctorProfile.objects.select_for_update(of=("self",))
        .select_related("user")
        .get(pk=doctor.pk)
    )
    end_time = validate_booking(
        patient=patient, doctor=doctor, appointment_date=appointment_date, start_time=start_time
    )
    appointment = Appointment(
        appointment_number=next_number("APT"),
        patient=patient,
        doctor=doctor,
        appointment_date=appointment_date,
        start_time=start_time,
        end_time=end_time,
        reason=reason,
        appointment_type=appointment_type,
        booked_by=actor,
    )
    try:
        with transaction.atomic():
            appointment.save()
    except IntegrityError as exc:
        raise ConflictError(
            "This time slot was just booked by another request.",
            errors={"start_time": ["This slot is already booked. Choose another slot."]},
            code="slot_unavailable",
        ) from exc
    workflow.start_visit(appointment=appointment, actor=actor)
    return appointment


@transaction.atomic
def reschedule_appointment(
    appointment: Appointment,
    *,
    actor,
    appointment_date: date | None = None,
    start_time: time | None = None,
    reason: str | None = None,
) -> Appointment:
    appointment = Appointment.objects.select_for_update().get(pk=appointment.pk)
    if appointment.status != Status.SCHEDULED:
        raise InvalidTransitionError(
            f"Only SCHEDULED appointments can be updated (current status: {appointment.status}).",
            errors={"status": [appointment.status]},
        )
    new_date = appointment_date or appointment.appointment_date
    new_start = start_time or appointment.start_time
    old = (appointment.appointment_date, appointment.start_time)
    if (new_date, new_start) != old:
        DoctorProfile.objects.select_for_update().filter(pk=appointment.doctor_id).first()
        appointment.end_time = validate_booking(
            patient=appointment.patient,
            doctor=appointment.doctor,
            appointment_date=new_date,
            start_time=new_start,
            exclude_pk=appointment.pk,
        )
        appointment.appointment_date, appointment.start_time = new_date, new_start
    if reason is not None:
        appointment.reason = reason
    try:
        with transaction.atomic():
            appointment.save()
    except IntegrityError as exc:
        raise ConflictError(
            "This time slot was just booked by another request.", code="slot_unavailable"
        ) from exc
    workflow.log_activity(
        patient=appointment.patient,
        visit=getattr(appointment, "visit", None),
        action=ActivityLog.Action.APPOINTMENT_RESCHEDULED,
        message=(
            f"Appointment {appointment.appointment_number} updated to "
            f"{appointment.appointment_date} {appointment.start_time:%H:%M}"
        ),
        actor=actor,
    )
    return appointment


@transaction.atomic
def cancel_appointment(appointment: Appointment, *, reason: str, actor) -> Appointment:
    appointment = Appointment.objects.select_for_update().get(pk=appointment.pk)
    if appointment.status != Status.SCHEDULED:
        raise InvalidTransitionError(
            f"Appointment cannot be cancelled in status {appointment.status}.",
            errors={"status": ["Only SCHEDULED appointments can be cancelled."]},
        )
    appointment.status = Status.CANCELLED
    appointment.cancellation_reason = reason
    appointment.cancelled_at = timezone.now()
    appointment.cancelled_by = actor
    appointment.save()
    visit = Visit.objects.get(appointment=appointment)
    workflow.transition(
        visit,
        Visit.Stage.CANCELLED,
        actor=actor,
        action=ActivityLog.Action.APPOINTMENT_CANCELLED,
        message=f"Appointment {appointment.appointment_number} cancelled: {reason}",
    )
    return appointment
