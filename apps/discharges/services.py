from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from apps.accounts.models import User
from apps.billing.models import Invoice
from apps.common.exceptions import BusinessRuleError, ConflictError, InvalidTransitionError
from apps.common.sequences import next_number
from apps.consultations.models import Consultation
from apps.discharges.models import Discharge
from apps.laboratory.selectors import open_lab_requests
from apps.workflow import services as workflow
from apps.workflow.models import ActivityLog, Visit

Stage = Visit.Stage
Action = ActivityLog.Action
Status = Discharge.Status

DISCHARGE_REQUEST_STAGES = frozenset(
    {Stage.CONSULTATION_COMPLETED, Stage.LAB_PENDING, Stage.LAB_COMPLETED, Stage.BILLED, Stage.PAID}
)
SUMMARY_REQUIRED_FIELDS = ("final_diagnosis", "treatment_summary", "condition_at_discharge")


def _ensure_treating_doctor(visit: Visit, user) -> None:
    if user.role == User.Role.DOCTOR and visit.doctor.user_id != user.id:
        raise PermissionDenied("Only the treating doctor can manage this discharge.")


@transaction.atomic
def request_discharge(*, visit: Visit, actor, reason: str = "") -> Discharge:
    visit = workflow.lock_visit(visit.pk)
    _ensure_treating_doctor(visit, actor)
    existing = Discharge.objects.filter(visit=visit).first()
    if existing is not None:
        raise ConflictError(
            "A discharge has already been initiated for this visit.",
            errors={
                "visit": [f"Existing discharge: {existing.discharge_number} ({existing.status})"]
            },
            code="duplicate_discharge",
        )
    workflow.require_stage(visit, DISCHARGE_REQUEST_STAGES, "request discharge")
    primary = (
        Consultation.objects.filter(visit=visit)
        .values_list("diagnoses__description", flat=True)
        .order_by("-diagnoses__is_primary", "diagnoses__id")
        .first()
    )
    try:
        with transaction.atomic():
            discharge = Discharge.objects.create(
                discharge_number=next_number("DIS"),
                visit=visit,
                patient=visit.patient,
                reason=reason,
                requested_by=actor,
                final_diagnosis=primary or "",
            )
    except IntegrityError as exc:
        raise ConflictError(
            "A discharge has already been initiated for this visit.", code="duplicate_discharge"
        ) from exc
    workflow.log_activity(
        patient=visit.patient,
        visit=visit,
        action=Action.DISCHARGE_REQUESTED,
        message=f"Discharge {discharge.discharge_number} requested",
        actor=actor,
    )
    return discharge


@transaction.atomic
def update_summary(discharge: Discharge, *, actor, data: dict) -> Discharge:
    discharge = Discharge.objects.select_for_update().get(pk=discharge.pk)
    _ensure_treating_doctor(discharge.visit, actor)
    if discharge.status == Status.CONFIRMED:
        raise InvalidTransitionError(
            "The discharge summary cannot be changed after the patient is discharged."
        )
    for field, value in data.items():
        setattr(discharge, field, value)
    discharge.summary_updated_by = actor
    discharge.summary_updated_at = timezone.now()
    discharge.save()
    workflow.log_activity(
        patient=discharge.patient,
        visit=discharge.visit,
        action=Action.DISCHARGE_SUMMARY_UPDATED,
        message=f"Discharge summary updated for {discharge.discharge_number}",
        actor=actor,
    )
    return discharge


def billing_checks(discharge: Discharge) -> list[dict]:
    visit = discharge.visit
    consultation = Consultation.objects.filter(visit=visit).first()
    invoice = Invoice.objects.filter(visit=visit).first()
    pending_labs = list(open_lab_requests(visit).values_list("request_number", flat=True))
    checks = [
        {
            "check": "consultation_completed",
            "passed": bool(consultation and consultation.status == Consultation.Status.COMPLETED),
            "message": "Consultation must be completed.",
        },
        {
            "check": "lab_requests_closed",
            "passed": not pending_labs,
            "message": (
                f"Pending lab requests: {', '.join(pending_labs)}"
                if pending_labs
                else "All lab requests are closed."
            ),
        },
        {
            "check": "invoice_generated",
            "passed": invoice is not None,
            "message": (
                "Final invoice must be generated." if invoice is None else invoice.invoice_number
            ),
        },
        {
            "check": "invoice_paid",
            "passed": bool(invoice and invoice.status == Invoice.Status.PAID),
            "message": (
                f"Outstanding balance: {invoice.balance_due}"
                if invoice and invoice.status != Invoice.Status.PAID
                else ("No invoice." if invoice is None else "Invoice fully paid.")
            ),
        },
    ]
    return checks


def _failed(checks: list[dict]) -> dict:
    return {c["check"]: [c["message"]] for c in checks if not c["passed"]}


@transaction.atomic
def validate_final_billing(discharge: Discharge, *, actor) -> tuple[Discharge, list[dict]]:
    discharge = Discharge.objects.select_for_update().get(pk=discharge.pk)
    if discharge.status == Status.CONFIRMED:
        raise ConflictError("Patient has already been discharged.", code="duplicate_discharge")
    checks = billing_checks(discharge)
    failed = _failed(checks)
    if failed:
        raise ConflictError(
            "Final billing validation failed. Clear pending items before discharge.",
            errors=failed,
            code="billing_not_cleared",
        )
    discharge.status = Status.BILLING_CLEARED
    discharge.billing_validated_by = actor
    discharge.billing_validated_at = timezone.now()
    discharge.save()
    workflow.log_activity(
        patient=discharge.patient,
        visit=discharge.visit,
        action=Action.DISCHARGE_BILLING_VALIDATED,
        message=f"Final billing validated for {discharge.discharge_number}",
        actor=actor,
    )
    return discharge, checks


@transaction.atomic
def confirm_discharge(discharge: Discharge, *, actor) -> Discharge:
    discharge = Discharge.objects.select_for_update().get(pk=discharge.pk)
    _ensure_treating_doctor(discharge.visit, actor)
    if discharge.status == Status.CONFIRMED:
        raise ConflictError(
            "Patient has already been discharged for this visit.", code="duplicate_discharge"
        )
    if discharge.status != Status.BILLING_CLEARED:
        raise InvalidTransitionError(
            "Final billing validation must pass before the discharge can be confirmed.",
            errors={"status": [discharge.status]},
        )
    missing = [f for f in SUMMARY_REQUIRED_FIELDS if not getattr(discharge, f)]
    if missing:
        raise BusinessRuleError(
            "Discharge summary is incomplete.",
            errors={field: ["Required before discharge confirmation."] for field in missing},
            code="summary_incomplete",
        )
    failed = _failed(billing_checks(discharge))  # re-check: state may have changed
    if failed:
        raise ConflictError(
            "Final billing validation failed. Clear pending items before discharge.",
            errors=failed,
            code="billing_not_cleared",
        )
    workflow.transition(
        discharge.visit,
        Stage.DISCHARGED,
        actor=actor,
        action=Action.DISCHARGED,
        message=f"Patient discharged ({discharge.discharge_number})",
    )
    discharge.status = Status.CONFIRMED
    discharge.confirmed_by = actor
    discharge.confirmed_at = timezone.now()
    discharge.save()
    return discharge
