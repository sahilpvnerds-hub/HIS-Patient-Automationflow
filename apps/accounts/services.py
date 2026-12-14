from django.contrib.auth.password_validation import validate_password
from django.db import IntegrityError, transaction

from apps.accounts.models import DoctorLeave, DoctorProfile, DoctorSchedule, User
from apps.common.exceptions import BusinessRuleError, ConflictError
from apps.common.sequences import next_number


@transaction.atomic
def create_user(*, password: str, patient_id: str | None = None, **fields) -> User:
    user = User(**fields)
    validate_password(password, user)
    user.set_password(password)
    try:
        with transaction.atomic():
            user.save()
    except IntegrityError as exc:
        raise ConflictError("A user with this username already exists.") from exc

    if user.role == User.Role.PATIENT:
        from apps.patients.models import Patient

        if not patient_id:
            raise BusinessRuleError(
                "Patient portal accounts must be linked to a patient.",
                errors={"patient_id": ["This field is required for PATIENT role."]},
            )
        patient = Patient.objects.select_for_update().filter(patient_id=patient_id).first()
        if patient is None:
            raise BusinessRuleError(
                "Patient not found.", errors={"patient_id": ["Unknown patient id."]}
            )
        if patient.user_id:
            raise ConflictError("This patient already has a portal account.")
        patient.user = user
        patient.save(update_fields=["user", "updated_at"])
    return user


def _validate_schedules(schedules: list[dict]) -> None:
    weekdays = [s["weekday"] for s in schedules]
    if len(weekdays) != len(set(weekdays)):
        raise BusinessRuleError(
            "Each weekday may appear only once in a doctor's schedule.",
            errors={"schedules": ["Duplicate weekday entries."]},
        )
    for schedule in schedules:
        if schedule["end_time"] <= schedule["start_time"]:
            raise BusinessRuleError(
                "Schedule end time must be after start time.",
                errors={"schedules": ["end_time must be after start_time."]},
            )


@transaction.atomic
def create_doctor(*, user_data: dict, profile_data: dict, schedules: list[dict]) -> DoctorProfile:
    _validate_schedules(schedules)
    password = user_data.pop("password")
    user = create_user(password=password, role=User.Role.DOCTOR, **user_data)
    if DoctorProfile.objects.filter(license_number=profile_data["license_number"]).exists():
        raise ConflictError("A doctor with this license number already exists.")
    doctor = DoctorProfile.objects.create(
        user=user, doctor_code=next_number("DOC", start=101), **profile_data
    )
    DoctorSchedule.objects.bulk_create(DoctorSchedule(doctor=doctor, **s) for s in schedules)
    return doctor


@transaction.atomic
def replace_schedules(doctor: DoctorProfile, schedules: list[dict]) -> DoctorProfile:
    _validate_schedules(schedules)
    doctor.schedules.all().delete()
    DoctorSchedule.objects.bulk_create(DoctorSchedule(doctor=doctor, **s) for s in schedules)
    # bulk_create sends no post_save signal, so invalidate cached availability explicitly.
    from apps.appointments.cache import invalidate_doctor

    invalidate_doctor(doctor.pk)
    return doctor


def add_leave(doctor: DoctorProfile, *, date, reason: str = "") -> DoctorLeave:
    leave, created = DoctorLeave.objects.get_or_create(
        doctor=doctor, date=date, defaults={"reason": reason}
    )
    if not created:
        raise ConflictError("Leave is already recorded for this date.")
    return leave
