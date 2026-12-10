import os

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from apps.accounts.models import User
from apps.common.exceptions import BusinessRuleError, ConflictError, InvalidTransitionError
from apps.common.sequences import next_number
from apps.consultations.models import Consultation
from apps.laboratory.models import LabRequest, LabRequestItem, LabTest
from apps.laboratory.selectors import has_open_lab_requests
from apps.workflow import services as workflow
from apps.workflow.models import ActivityLog, Visit

Status = LabRequest.Status
Stage = Visit.Stage
Action = ActivityLog.Action

STATUS_FLOW: dict[str, frozenset[str]] = {
    Status.REQUESTED: frozenset({Status.SAMPLE_COLLECTED, Status.CANCELLED}),
    Status.SAMPLE_COLLECTED: frozenset({Status.PROCESSING}),
    Status.PROCESSING: frozenset({Status.COMPLETED}),
    Status.COMPLETED: frozenset({Status.REPORT_AVAILABLE}),
    Status.REPORT_AVAILABLE: frozenset(),
    Status.CANCELLED: frozenset(),
}
TIMESTAMP_FIELDS = {
    Status.SAMPLE_COLLECTED: "sample_collected_at",
    Status.PROCESSING: "processing_started_at",
    Status.COMPLETED: "completed_at",
    Status.REPORT_AVAILABLE: "report_available_at",
    Status.CANCELLED: "cancelled_at",
}
LAB_ORDER_STAGES = frozenset(
    {Stage.IN_CONSULTATION, Stage.CONSULTATION_COMPLETED, Stage.LAB_PENDING, Stage.LAB_COMPLETED}
)
ALLOWED_REPORT_SIGNATURES = {
    ".pdf": [b"%PDF"],
    ".png": [b"\x89PNG\r\n\x1a\n"],
    ".jpg": [b"\xff\xd8\xff"],
    ".jpeg": [b"\xff\xd8\xff"],
}


def _validate_tests(tests: list[LabTest]) -> None:
    ids = [t.pk for t in tests]
    if len(ids) != len(set(ids)):
        raise BusinessRuleError(
            "The same lab test is listed more than once.",
            errors={"tests": ["Duplicate tests."]},
            code="duplicate_lab_test",
        )
    inactive = [t.name for t in tests if not t.is_active]
    if inactive:
        raise BusinessRuleError(
            "Lab request contains discontinued tests.",
            errors={"tests": [f"Inactive test: {name}" for name in inactive]},
        )


def _ensure_requesting_doctor(consultation: Consultation, user) -> None:
    if consultation.doctor.user_id != user.id:
        raise PermissionDenied(
            "Only the treating doctor can order lab tests for this consultation."
        )


def _add_items(lab_request: LabRequest, tests: list[LabTest]) -> None:
    LabRequestItem.objects.bulk_create(
        LabRequestItem(
            lab_request=lab_request,
            lab_test=test,
            price=test.price,
            result_unit=test.unit,
            reference_range=test.reference_range,
        )
        for test in tests
    )


@transaction.atomic
def create_lab_request(
    *,
    consultation: Consultation,
    user,
    tests: list[LabTest],
    priority: str = LabRequest.Priority.ROUTINE,
    clinical_notes: str = "",
) -> LabRequest:
    _ensure_requesting_doctor(consultation, user)
    visit = workflow.lock_visit(consultation.visit_id)
    workflow.require_stage(visit, LAB_ORDER_STAGES, "request lab tests")
    _validate_tests(tests)
    lab_request = LabRequest.objects.create(
        request_number=next_number("LAB"),
        consultation=consultation,
        visit=visit,
        patient=consultation.patient,
        requested_by=consultation.doctor,
        priority=priority,
        clinical_notes=clinical_notes,
    )
    _add_items(lab_request, tests)
    workflow.log_activity(
        patient=consultation.patient,
        visit=visit,
        action=Action.LAB_REQUESTED,
        message=f"Lab request {lab_request.request_number} created ({len(tests)} tests)",
        actor=user,
    )
    if visit.stage in (Stage.CONSULTATION_COMPLETED, Stage.LAB_COMPLETED):
        workflow.transition(
            visit,
            Stage.LAB_PENDING,
            actor=user,
            action=Action.LAB_REQUESTED,
            message=f"Awaiting results for {lab_request.request_number}",
        )
    return lab_request


@transaction.atomic
def assign_tests(lab_request: LabRequest, *, user, tests: list[LabTest]) -> LabRequest:
    lab_request = LabRequest.objects.select_for_update().get(pk=lab_request.pk)
    _ensure_requesting_doctor(lab_request.consultation, user)
    if lab_request.status != Status.REQUESTED:
        raise InvalidTransitionError(
            "Tests can only be assigned while the request is in REQUESTED status.",
            errors={"status": [lab_request.status]},
        )
    if not tests:
        raise BusinessRuleError("Provide at least one test.", errors={"tests": ["Required."]})
    _validate_tests(tests)
    existing = set(lab_request.items.values_list("lab_test_id", flat=True))
    duplicates = [t.name for t in tests if t.pk in existing]
    if duplicates:
        raise ConflictError(
            "Some tests are already assigned to this request.",
            errors={"tests": [f"Already assigned: {name}" for name in duplicates]},
            code="duplicate_lab_test",
        )
    _add_items(lab_request, tests)
    workflow.log_activity(
        patient=lab_request.patient,
        visit=lab_request.visit,
        action=Action.LAB_TESTS_ASSIGNED,
        message=f"{len(tests)} test(s) assigned to {lab_request.request_number}",
        actor=user,
    )
    return lab_request


def _sync_visit_lab_stage(visit: Visit, user) -> None:
    visit = workflow.lock_visit(visit.pk)
    if visit.stage == Stage.LAB_PENDING and not has_open_lab_requests(visit):
        workflow.transition(
            visit,
            Stage.LAB_COMPLETED,
            actor=user,
            action=Action.LAB_COMPLETED,
            message="All lab requests for this visit are closed",
        )


@transaction.atomic
def update_status(
    lab_request: LabRequest, *, user, new_status: str, remarks: str = ""
) -> LabRequest:
    lab_request = LabRequest.objects.select_for_update().get(pk=lab_request.pk)
    current = lab_request.status

    if new_status == Status.CANCELLED:
        is_owner = lab_request.requested_by.user_id == user.id
        if user.role != User.Role.ADMIN and not is_owner:
            raise PermissionDenied("Only the requesting doctor or an administrator can cancel.")
    elif user.role == User.Role.DOCTOR:
        raise PermissionDenied(
            "Doctors may only cancel lab requests; processing is done by the lab."
        )

    if new_status not in STATUS_FLOW[current]:
        raise InvalidTransitionError(
            f"Invalid lab status transition from {current} to {new_status}.",
            errors={
                "status": [f"{current} -> {new_status} is not permitted."],
                "allowed_next_statuses": sorted(STATUS_FLOW[current]),
            },
        )
    items = list(lab_request.items.all())
    if new_status == Status.SAMPLE_COLLECTED and not items:
        raise BusinessRuleError(
            "Assign at least one lab test before collecting the sample.",
            errors={"tests": ["No tests assigned."]},
        )
    if new_status == Status.COMPLETED:
        missing = [item.lab_test.name for item in items if not item.has_result]
        if missing:
            raise BusinessRuleError(
                "Results must be uploaded for every test before completion.",
                errors={"results": [f"Missing result: {name}" for name in missing]},
                code="results_missing",
            )
    if new_status == Status.REPORT_AVAILABLE:
        lab_request.verified_by = user

    lab_request.status = new_status
    setattr(lab_request, TIMESTAMP_FIELDS[new_status], timezone.now())
    lab_request.status_updated_by = user
    if remarks:
        lab_request.remarks = remarks
    lab_request.save()
    workflow.log_activity(
        patient=lab_request.patient,
        visit=lab_request.visit,
        action=Action.LAB_STATUS_CHANGED,
        message=f"Lab request {lab_request.request_number}: {current} -> {new_status}",
        actor=user,
    )
    if new_status in (Status.REPORT_AVAILABLE, Status.CANCELLED):
        _sync_visit_lab_stage(lab_request.visit, user)
    return lab_request


@transaction.atomic
def record_results(lab_request: LabRequest, *, user, results: list[dict]) -> LabRequest:
    lab_request = LabRequest.objects.select_for_update().get(pk=lab_request.pk)
    if lab_request.status != Status.PROCESSING:
        raise InvalidTransitionError(
            "Results can only be uploaded while the request is PROCESSING.",
            errors={"status": [lab_request.status]},
        )
    items = {item.lab_test_id: item for item in lab_request.items.select_related("lab_test")}
    unknown = [r["lab_test"].pk for r in results if r["lab_test"].pk not in items]
    if unknown:
        raise BusinessRuleError(
            "Results were submitted for tests that are not part of this request.",
            errors={"results": [f"Unknown lab_test id: {pk}" for pk in unknown]},
        )
    now = timezone.now()
    for result in results:
        item = items[result["lab_test"].pk]
        item.result_value = result["result_value"]
        item.result_unit = result.get("result_unit") or item.result_unit
        item.reference_range = result.get("reference_range") or item.reference_range
        item.is_abnormal = result.get("is_abnormal")
        item.remarks = result.get("remarks", "")
        item.result_entered_by = user
        item.result_entered_at = now
        item.save()
    workflow.log_activity(
        patient=lab_request.patient,
        visit=lab_request.visit,
        action=Action.LAB_RESULTS_UPLOADED,
        message=f"Results uploaded for {len(results)} test(s) on {lab_request.request_number}",
        actor=user,
    )
    return lab_request


def validate_report_file(uploaded) -> None:
    ext = os.path.splitext(uploaded.name or "")[1].lower()
    if ext not in ALLOWED_REPORT_SIGNATURES:
        raise BusinessRuleError(
            "Unsupported file type.", errors={"file": ["Allowed types: PDF, PNG, JPG."]}
        )
    max_bytes = settings.LAB_REPORT_MAX_UPLOAD_MB * 1024 * 1024
    if uploaded.size > max_bytes:
        raise BusinessRuleError(
            "File is too large.",
            errors={"file": [f"Maximum size is {settings.LAB_REPORT_MAX_UPLOAD_MB} MB."]},
        )
    head = uploaded.read(16)
    uploaded.seek(0)
    if not any(head.startswith(sig) for sig in ALLOWED_REPORT_SIGNATURES[ext]):
        raise BusinessRuleError(
            "File content does not match its extension.",
            errors={"file": ["The uploaded file appears to be corrupted or disguised."]},
        )


@transaction.atomic
def attach_report(lab_request: LabRequest, *, user, uploaded) -> LabRequest:
    lab_request = LabRequest.objects.select_for_update().get(pk=lab_request.pk)
    if lab_request.status not in (Status.PROCESSING, Status.COMPLETED):
        raise InvalidTransitionError(
            "Report files can be attached only while PROCESSING or COMPLETED.",
            errors={"status": [lab_request.status]},
        )
    validate_report_file(uploaded)
    if lab_request.report_file:
        lab_request.report_file.delete(save=False)
    lab_request.report_file.save(f"{lab_request.request_number}{_ext(uploaded.name)}", uploaded)
    workflow.log_activity(
        patient=lab_request.patient,
        visit=lab_request.visit,
        action=Action.LAB_RESULTS_UPLOADED,
        message=f"Report document attached to {lab_request.request_number}",
        actor=user,
    )
    return lab_request


def _ext(name: str) -> str:
    return os.path.splitext(name)[1].lower()
