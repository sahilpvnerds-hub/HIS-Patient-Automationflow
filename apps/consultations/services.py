from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from apps.appointments.models import Appointment
from apps.checkins import services as checkin_services
from apps.common.exceptions import BusinessRuleError, ConflictError, InvalidTransitionError
from apps.common.sequences import next_number
from apps.consultations.models import ClinicalNote, Consultation, Diagnosis
from apps.laboratory.selectors import has_open_lab_requests
from apps.patients.services import ensure_patient_active
from apps.workflow import services as workflow
from apps.workflow.models import ActivityLog, Visit

Stage = Visit.Stage
Action = ActivityLog.Action


def get_doctor_profile(user):
    doctor = getattr(user, "doctor_profile", None)
    if doctor is None:
        raise PermissionDenied("Only registered doctors can manage consultations.")
    return doctor


def ensure_owner(consultation: Consultation, user) -> None:
    if consultation.doctor.user_id != user.id:
        raise PermissionDenied("Only the treating doctor can manage this consultation.")


def ensure_editable(consultation: Consultation) -> None:
    if consultation.status != Consultation.Status.IN_PROGRESS:
        raise InvalidTransitionError(
            "Consultation is completed and can no longer be modified. "
            "Use clinical notes (ADDENDUM) for later observations.",
            errors={"status": [consultation.status]},
        )


@transaction.atomic
def start_consultation(*, visit: Visit, user, data: dict) -> Consultation:
    doctor = get_doctor_profile(user)
    visit = workflow.lock_visit(visit.pk)
    if visit.doctor_id != doctor.pk:
        raise PermissionDenied("You can only start consultations for your own appointments.")
    if Consultation.objects.filter(visit=visit).exists():
        raise ConflictError(
            "A consultation already exists for this visit.", code="duplicate_consultation"
        )
    ensure_patient_active(visit.patient, "start a consultation")
    workflow.require_stage(visit, frozenset({Stage.CHECKED_IN}), "start a consultation")
    in_progress = Consultation.objects.filter(
        doctor=doctor, status=Consultation.Status.IN_PROGRESS
    ).first()
    if in_progress is not None:
        raise ConflictError(
            f"Complete consultation {in_progress.consultation_number} before starting another.",
            code="doctor_busy",
        )
    consultation = Consultation.objects.create(
        consultation_number=next_number("CON"),
        visit=visit,
        patient=visit.patient,
        doctor=doctor,
        started_at=timezone.now(),
        **data,
    )
    checkin_services.mark_in_progress(visit.checkin)
    workflow.transition(
        visit,
        Stage.IN_CONSULTATION,
        actor=user,
        action=Action.CONSULTATION_STARTED,
        message=f"Consultation {consultation.consultation_number} started by {doctor.name}",
    )
    return consultation


@transaction.atomic
def update_consultation(consultation: Consultation, *, user, data: dict) -> Consultation:
    ensure_owner(consultation, user)
    consultation = Consultation.objects.select_for_update().get(pk=consultation.pk)
    ensure_editable(consultation)
    for field, value in data.items():
        setattr(consultation, field, value)
    consultation.save()
    workflow.log_activity(
        patient=consultation.patient,
        visit=consultation.visit,
        action=Action.CONSULTATION_UPDATED,
        message=f"Consultation {consultation.consultation_number} updated",
        actor=user,
        metadata={"fields": sorted(data)},
    )
    return consultation


@transaction.atomic
def add_diagnosis(consultation: Consultation, *, user, data: dict) -> Diagnosis:
    ensure_owner(consultation, user)
    consultation = Consultation.objects.select_for_update().get(pk=consultation.pk)
    ensure_editable(consultation)
    if data.get("is_primary"):
        consultation.diagnoses.filter(is_primary=True).update(is_primary=False)
    elif not consultation.diagnoses.exists():
        data["is_primary"] = True  # the first diagnosis becomes primary
    diagnosis = Diagnosis.objects.create(consultation=consultation, created_by=user, **data)
    workflow.log_activity(
        patient=consultation.patient,
        visit=consultation.visit,
        action=Action.DIAGNOSIS_ADDED,
        message=f"Diagnosis recorded: {diagnosis}",
        actor=user,
    )
    return diagnosis


@transaction.atomic
def add_clinical_note(consultation: Consultation, *, user, data: dict) -> ClinicalNote:
    ensure_owner(consultation, user)
    if consultation.visit.stage in workflow.TERMINAL_STAGES:
        raise InvalidTransitionError(
            "Clinical notes cannot be added after the visit is closed.",
            errors={"visit_stage": [consultation.visit.stage]},
        )
    if consultation.status == Consultation.Status.COMPLETED:
        data["note_type"] = ClinicalNote.Type.ADDENDUM
    note = ClinicalNote.objects.create(consultation=consultation, author=user, **data)
    workflow.log_activity(
        patient=consultation.patient,
        visit=consultation.visit,
        action=Action.CLINICAL_NOTE_ADDED,
        message=f"{note.note_type.title()} clinical note added",
        actor=user,
    )
    return note


@transaction.atomic
def complete_consultation(consultation: Consultation, *, user) -> Consultation:
    ensure_owner(consultation, user)
    consultation = Consultation.objects.select_for_update().get(pk=consultation.pk)
    ensure_editable(consultation)
    if not consultation.diagnoses.exists():
        raise BusinessRuleError(
            "At least one diagnosis is required before completing the consultation.",
            errors={"diagnoses": ["Add a diagnosis first."]},
            code="diagnosis_required",
        )
    consultation.status = Consultation.Status.COMPLETED
    consultation.completed_at = timezone.now()
    consultation.save(update_fields=["status", "completed_at", "updated_at"])

    visit = workflow.lock_visit(consultation.visit_id)
    checkin_services.mark_completed(visit.checkin)
    Appointment.objects.filter(pk=visit.appointment_id).update(
        status=Appointment.Status.COMPLETED, updated_at=timezone.now()
    )
    labs_open = has_open_lab_requests(visit)
    workflow.transition(
        visit,
        Stage.LAB_PENDING if labs_open else Stage.CONSULTATION_COMPLETED,
        actor=user,
        action=Action.CONSULTATION_COMPLETED,
        message=(
            f"Consultation {consultation.consultation_number} completed"
            + (" - awaiting lab results" if labs_open else "")
        ),
    )
    return consultation
