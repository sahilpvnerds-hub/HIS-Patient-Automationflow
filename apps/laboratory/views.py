import django_filters
from django.http import FileResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.parsers import MultiPartParser

from apps.accounts import roles
from apps.common.exceptions import ConflictError
from apps.common.permissions import RolePermission
from apps.common.responses import api_response
from apps.consultations.models import Consultation
from apps.laboratory import services
from apps.laboratory.models import LabRequest, LabTest
from apps.laboratory.serializers import (
    AssignTestsSerializer,
    LabAttachmentSerializer,
    LabRequestCreateSerializer,
    LabRequestSerializer,
    LabResultsSerializer,
    LabStatusSerializer,
    LabTestSerializer,
)
from apps.patients.selectors import scope_to_user

Role = roles.Role
LAB_READERS = roles.CLINICAL | roles.LAB | {Role.PATIENT, Role.BILLING_CLERK}


@extend_schema(tags=["Laboratory"])
class LabTestViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """Lab test catalogue."""

    lookup_value_regex = r"\d+"
    queryset = LabTest.objects.all()
    serializer_class = LabTestSerializer
    permission_classes = [RolePermission]
    role_permissions = {
        "list": roles.STAFF,
        "retrieve": roles.STAFF,
        "create": roles.ADMIN,
        "partial_update": roles.ADMIN,
    }
    filterset_fields = ["category", "sample_type", "is_active"]
    search_fields = ["code", "name"]
    http_method_names = ["get", "post", "patch", "head", "options"]
    success_messages = {"list": "Lab tests retrieved successfully", "create": "Lab test added"}


class LabRequestFilter(django_filters.FilterSet):
    patient = django_filters.CharFilter(field_name="patient__patient_id", lookup_expr="iexact")

    class Meta:
        model = LabRequest
        fields = ["status", "priority", "consultation", "visit"]


@extend_schema(tags=["Laboratory"])
class LabRequestViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    """Lab request lifecycle: Requested -> Sample Collected -> Processing -> Completed ->
    Report Available."""

    lookup_value_regex = r"\d+"
    permission_classes = [RolePermission]
    role_permissions = {
        "list": LAB_READERS,
        "retrieve": LAB_READERS,
        "report": LAB_READERS,
        "report_file": LAB_READERS,
        "create": roles.DOCTORS,
        "assign_tests": roles.DOCTORS,
        "update_status": roles.LAB | roles.DOCTORS,
        "upload_results": roles.LAB,
        "attachment": roles.LAB,
    }
    filterset_class = LabRequestFilter
    search_fields = ["request_number", "patient__patient_id"]
    ordering_fields = ["created_at", "priority"]
    success_messages = {"list": "Lab requests retrieved successfully"}
    failure_messages = {
        "create": "Lab request creation failed",
        "assign_tests": "Lab test assignment failed",
        "update_status": "Lab status update failed",
        "upload_results": "Lab result upload failed",
        "attachment": "Lab report upload failed",
    }

    def get_queryset(self):
        queryset = LabRequest.objects.select_related(
            "patient", "requested_by__user", "consultation", "visit"
        ).prefetch_related("items__lab_test")
        return scope_to_user(
            queryset, self.request.user, full_access_roles=frozenset({Role.LAB_TECHNICIAN})
        )

    def get_serializer_class(self):
        return LabRequestCreateSerializer if self.action == "create" else LabRequestSerializer

    def _respond(self, lab_request, message, code=status.HTTP_200_OK):
        lab_request = self.get_queryset().get(pk=lab_request.pk)
        data = LabRequestSerializer(lab_request, context={"request": self.request}).data
        return api_response(data, message, code)

    @extend_schema(request=LabRequestCreateSerializer, responses={201: LabRequestSerializer})
    def create(self, request, *args, **kwargs):
        serializer = LabRequestCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        consultation = data["consultation"]
        if (
            not scope_to_user(Consultation.objects.all(), request.user)
            .filter(pk=consultation.pk)
            .exists()
        ):
            raise NotFound("Consultation not found.")
        lab_request = services.create_lab_request(
            consultation=consultation,
            user=request.user,
            tests=list(data["tests"]),
            priority=data["priority"],
            clinical_notes=data["clinical_notes"],
        )
        return self._respond(
            lab_request, "Lab request created successfully", status.HTTP_201_CREATED
        )

    @extend_schema(request=AssignTestsSerializer, responses=LabRequestSerializer)
    @action(detail=True, methods=["post"], url_path="tests")
    def assign_tests(self, request, pk=None):
        lab_request = self.get_object()
        serializer = AssignTestsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.assign_tests(
            lab_request, user=request.user, tests=list(serializer.validated_data["tests"])
        )
        return self._respond(lab_request, "Lab tests assigned successfully")

    @extend_schema(request=LabStatusSerializer, responses=LabRequestSerializer)
    @action(detail=True, methods=["post"], url_path="status")
    def update_status(self, request, pk=None):
        lab_request = self.get_object()
        serializer = LabStatusSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.update_status(
            lab_request,
            user=request.user,
            new_status=serializer.validated_data["status"],
            remarks=serializer.validated_data["remarks"],
        )
        return self._respond(lab_request, "Lab request status updated successfully")

    @extend_schema(request=LabResultsSerializer, responses=LabRequestSerializer)
    @action(detail=True, methods=["post"], url_path="results")
    def upload_results(self, request, pk=None):
        lab_request = self.get_object()
        serializer = LabResultsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.record_results(
            lab_request,
            user=request.user,
            results=[dict(r) for r in serializer.validated_data["results"]],
        )
        return self._respond(lab_request, "Lab results uploaded successfully")

    @extend_schema(
        request={"multipart/form-data": LabAttachmentSerializer}, responses=LabRequestSerializer
    )
    @action(detail=True, methods=["post"], parser_classes=[MultiPartParser])
    def attachment(self, request, pk=None):
        lab_request = self.get_object()
        serializer = LabAttachmentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.attach_report(
            lab_request, user=request.user, uploaded=serializer.validated_data["file"]
        )
        return self._respond(lab_request, "Lab report document uploaded successfully")

    def _available_report(self) -> LabRequest:
        lab_request = self.get_object()
        if lab_request.status != LabRequest.Status.REPORT_AVAILABLE:
            raise ConflictError(
                "Lab report is not available yet.",
                errors={"status": [lab_request.status]},
                code="report_not_available",
            )
        return lab_request

    @extend_schema(responses=LabRequestSerializer)
    @action(detail=True, methods=["get"])
    def report(self, request, pk=None):
        lab_request = self._available_report()
        data = LabRequestSerializer(lab_request, context={"request": request}).data
        data["verified_by"] = lab_request.verified_by.full_name if lab_request.verified_by else None
        return api_response(data, "Lab report retrieved successfully")

    @extend_schema(responses={(200, "application/octet-stream"): OpenApiTypes.BINARY})
    @action(detail=True, methods=["get"], url_path="report/file")
    def report_file(self, request, pk=None):
        lab_request = self._available_report()
        if not lab_request.report_file:
            raise NotFound("No report document was uploaded for this request.")
        return FileResponse(
            lab_request.report_file.open("rb"),
            as_attachment=True,
            filename=lab_request.report_file.name.rsplit("/", 1)[-1],
        )
