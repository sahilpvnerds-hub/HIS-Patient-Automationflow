from django.db import transaction
from rest_framework.exceptions import PermissionDenied

from apps.common.exceptions import BusinessRuleError, InvalidTransitionError
from apps.common.sequences import next_number
from apps.consultations.models import Consultation
from apps.prescriptions.models import Medicine, Prescription, PrescriptionItem
from apps.workflow import services as workflow
from apps.workflow.models import ActivityLog

MAX_ITEMS = 20


def _validate_items(items: list[dict]) -> None:
    if not items:
        raise BusinessRuleError(
            "A prescription must contain at least one medicine.",
            errors={"items": ["At least one item is required."]},
        )
    if len(items) > MAX_ITEMS:
        raise BusinessRuleError(
            f"A prescription can contain at most {MAX_ITEMS} medicines.",
            errors={"items": [f"Maximum {MAX_ITEMS} items."]},
        )
    medicine_ids = [item["medicine"].pk for item in items]
    if len(medicine_ids) != len(set(medicine_ids)):
        raise BusinessRuleError(
            "The same medicine is listed more than once.",
            errors={"items": ["Duplicate medicine entries."]},
            code="duplicate_medicine",
        )
    inactive = [item["medicine"].name for item in items if not item["medicine"].is_active]
    if inactive:
        raise BusinessRuleError(
            "Prescription contains discontinued medicines.",
            errors={"items": [f"Inactive medicine: {name}" for name in inactive]},
            code="invalid_medicine",
        )


def _ensure_prescriber(consultation: Consultation, user) -> None:
    if consultation.doctor.user_id != user.id:
        raise PermissionDenied("Only the treating doctor can prescribe for this consultation.")


def _ensure_orderable(consultation: Consultation, operation: str) -> None:
    workflow.require_stage(consultation.visit, workflow.ORDERABLE_STAGES, operation)


def _create_items(prescription: Prescription, items: list[dict]) -> None:
    PrescriptionItem.objects.bulk_create(
        PrescriptionItem(
            prescription=prescription,
            unit_price=item["medicine"].unit_price,
            **item,
        )
        for item in items
    )


@transaction.atomic
def create_prescription(
    *, consultation: Consultation, user, items: list[dict], notes: str = ""
) -> Prescription:
    _ensure_prescriber(consultation, user)
    consultation.visit = workflow.lock_visit(consultation.visit_id)
    _ensure_orderable(consultation, "create a prescription")
    _validate_items(items)
    prescription = Prescription.objects.create(
        prescription_number=next_number("RX"),
        consultation=consultation,
        patient=consultation.patient,
        doctor=consultation.doctor,
        notes=notes,
        created_by=user,
    )
    _create_items(prescription, items)
    workflow.log_activity(
        patient=consultation.patient,
        visit=consultation.visit,
        action=ActivityLog.Action.PRESCRIPTION_CREATED,
        message=f"Prescription {prescription.prescription_number} created ({len(items)} items)",
        actor=user,
    )
    return prescription


@transaction.atomic
def update_prescription(
    prescription: Prescription, *, user, items: list[dict] | None = None, notes: str | None = None
) -> Prescription:
    prescription = Prescription.objects.select_for_update().get(pk=prescription.pk)
    if prescription.doctor.user_id != user.id:
        raise PermissionDenied("Only the prescribing doctor can modify this prescription.")
    if prescription.status != Prescription.Status.ACTIVE:
        raise InvalidTransitionError("Cancelled prescriptions cannot be modified.")
    consultation = prescription.consultation
    consultation.visit = workflow.lock_visit(consultation.visit_id)
    _ensure_orderable(consultation, "modify a prescription")
    if items is not None:
        _validate_items(items)
        prescription.items.all().delete()
        _create_items(prescription, items)
    if notes is not None:
        prescription.notes = notes
    prescription.save()
    workflow.log_activity(
        patient=prescription.patient,
        visit=consultation.visit,
        action=ActivityLog.Action.PRESCRIPTION_UPDATED,
        message=f"Prescription {prescription.prescription_number} updated",
        actor=user,
    )
    return prescription


def active_medicines():
    return Medicine.objects.filter(is_active=True)
