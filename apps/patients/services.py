from django.db import IntegrityError, transaction

from apps.common.exceptions import BusinessRuleError, ConflictError, InvalidTransitionError
from apps.common.sequences import next_number
from apps.patients.models import Patient
from apps.workflow.models import ActivityLog, Visit
from apps.workflow.services import TERMINAL_STAGES, log_activity

Status = Patient.Status

ALLOWED_STATUS_TRANSITIONS = {
    Status.ACTIVE: frozenset({Status.INACTIVE, Status.DECEASED}),
    Status.INACTIVE: frozenset({Status.ACTIVE, Status.DECEASED}),
    Status.DECEASED: frozenset(),
}


def _duplicate_errors(data: dict, exclude_pk: int | None = None) -> dict:
    queryset = Patient.objects.all()
    if exclude_pk:
        queryset = queryset.exclude(pk=exclude_pk)
    errors: dict[str, list[str]] = {}
    mobile = data.get("mobile")
    if mobile and queryset.filter(mobile=mobile).exists():
        errors["mobile"] = ["A patient with this mobile number is already registered."]
    first, last, dob = data.get("first_name"), data.get("last_name"), data.get("date_of_birth")
    if (
        first
        and last
        and dob
        and queryset.filter(
            first_name__iexact=first, last_name__iexact=last, date_of_birth=dob
        ).exists()
    ):
        errors["non_field_errors"] = [
            "A patient with the same name and date of birth is already registered."
        ]
    return errors


@transaction.atomic
def register_patient(*, actor, **data) -> Patient:
    errors = _duplicate_errors(data)
    if errors:
        raise ConflictError(
            "Patient registration failed: duplicate patient detected.",
            errors=errors,
            code="duplicate_patient",
        )
    patient = Patient(patient_id=next_number("PAT"), registered_by=actor, **data)
    try:
        with transaction.atomic():
            patient.save()
    except IntegrityError as exc:  # concurrent registration with the same mobile
        raise ConflictError(
            "Patient registration failed: duplicate patient detected.",
            errors={"mobile": ["A patient with this mobile number is already registered."]},
            code="duplicate_patient",
        ) from exc
    log_activity(
        patient=patient,
        action=ActivityLog.Action.PATIENT_REGISTERED,
        message=f"Patient {patient.patient_id} registered",
        actor=actor,
    )
    return patient


@transaction.atomic
def update_patient(patient: Patient, *, actor, data: dict) -> Patient:
    if patient.status == Status.DECEASED:
        raise ConflictError("Records of deceased patients cannot be modified.")
    merged = {
        "first_name": data.get("first_name", patient.first_name),
        "last_name": data.get("last_name", patient.last_name),
        "date_of_birth": data.get("date_of_birth", patient.date_of_birth),
        "mobile": data.get("mobile"),
    }
    errors = _duplicate_errors(merged, exclude_pk=patient.pk)
    if errors:
        raise ConflictError(
            "Patient update failed: duplicate patient detected.",
            errors=errors,
            code="duplicate_patient",
        )
    changed = [field for field, value in data.items() if getattr(patient, field) != value]
    for field, value in data.items():
        setattr(patient, field, value)
    try:
        with transaction.atomic():
            patient.save()
    except IntegrityError as exc:
        raise ConflictError(
            "Patient update failed: duplicate patient detected.",
            errors={"mobile": ["A patient with this mobile number is already registered."]},
        ) from exc
    if changed:
        log_activity(
            patient=patient,
            action=ActivityLog.Action.PATIENT_UPDATED,
            message=f"Patient details updated ({', '.join(sorted(changed))})",
            actor=actor,
            metadata={"fields": sorted(changed)},  # field names only, never values (PHI)
        )
    return patient


@transaction.atomic
def change_status(patient: Patient, *, status: str, reason: str, actor) -> Patient:
    patient = Patient.objects.select_for_update().get(pk=patient.pk)
    if patient.status == status:
        raise ConflictError(f"Patient is already {status}.")
    if status not in ALLOWED_STATUS_TRANSITIONS[patient.status]:
        raise InvalidTransitionError(
            f"Patient status cannot change from {patient.status} to {status}.",
            errors={"status": [f"{patient.status} -> {status} is not permitted."]},
        )
    if status in (Status.INACTIVE, Status.DECEASED) and not reason:
        raise BusinessRuleError(
            "A reason is required for this status change.",
            errors={"reason": ["This field is required."]},
        )
    if (
        status == Status.INACTIVE
        and Visit.objects.filter(patient=patient).exclude(stage__in=TERMINAL_STAGES).exists()
    ):
        raise ConflictError(
            "Patient has an active visit and cannot be deactivated.",
            errors={"status": ["Complete or cancel the active visit first."]},
        )
    previous = patient.status
    patient.status = status
    patient.status_reason = reason
    patient.save(update_fields=["status", "status_reason", "updated_at"])
    log_activity(
        patient=patient,
        action=ActivityLog.Action.PATIENT_STATUS_CHANGED,
        message=f"Patient status changed {previous} -> {status}",
        actor=actor,
        metadata={"from": previous, "to": status},
    )
    return patient


def ensure_patient_active(patient: Patient, operation: str) -> None:
    if patient.status != Status.ACTIVE:
        raise BusinessRuleError(
            f"Cannot {operation}: patient {patient.patient_id} is {patient.status}.",
            errors={"patient": [f"Patient status is {patient.status}; ACTIVE is required."]},
            code="patient_not_active",
        )
