import django_filters
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError

from apps.accounts import roles
from apps.common.permissions import RolePermission
from apps.common.responses import api_response
from apps.discharges import services
from apps.discharges.models import Discharge
from apps.discharges.serializers import (
    BillingValidationSerializer,
    DischargeCreateSerializer,
    DischargeSerializer,
    DischargeSummarySerializer,
)
from apps.patients.selectors import scope_to_user, visible_patients
from apps.workflow.models import Visit

Role = roles.Role
DISCHARGE_STAFF = roles.CLINICAL | {Role.RECEPTIONIST}
DISCHARGE_READERS = DISCHARGE_STAFF | {Role.BILLING_CLERK, Role.PATIENT}


class DischargeFilter(django_filters.FilterSet):
    patient = django_filters.CharFilter(field_name="patient__patient_id", lookup_expr="iexact")

    class Meta:
        model = Discharge
        fields = ["status", "visit"]


@extend_schema(tags=["Discharge"])
class DischargeViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    """Discharge request, summary, final billing validation, confirmation and history."""

    lookup_value_regex = r"\d+"
    permission_classes = [RolePermission]
    role_permissions = {
        "list": DISCHARGE_READERS,
        "retrieve": DISCHARGE_READERS,
        "history": DISCHARGE_READERS,
        "summary": DISCHARGE_READERS,
        "create": DISCHARGE_STAFF,
        "update_summary": frozenset({Role.ADMIN, Role.DOCTOR}),
        "billing_validation": DISCHARGE_STAFF | roles.BILLING,
        "run_billing_validation": roles.BILLING,
        "confirm": frozenset({Role.ADMIN, Role.DOCTOR, Role.NURSE}),
    }
    filterset_class = DischargeFilter
    search_fields = ["discharge_number", "patient__patient_id"]
    ordering_fields = ["created_at", "confirmed_at"]
    success_messages = {"list": "Discharge records retrieved successfully"}
    failure_messages = {
        "create": "Discharge request failed",
        "update_summary": "Discharge summary update failed",
        "run_billing_validation": "Final billing validation failed",
        "confirm": "Discharge confirmation failed",
    }

    def get_queryset(self):
        queryset = Discharge.objects.select_related("patient", "visit__doctor")
        return scope_to_user(queryset, self.request.user)

    def get_serializer_class(self):
        return DischargeCreateSerializer if self.action == "create" else DischargeSerializer

    def _respond(self, discharge, message, code=status.HTTP_200_OK):
        discharge = self.get_queryset().get(pk=discharge.pk)
        return api_response(DischargeSerializer(discharge).data, message, code)

    @extend_schema(request=DischargeCreateSerializer, responses={201: DischargeSerializer})
    def create(self, request, *args, **kwargs):
        serializer = DischargeCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        visit = serializer.validated_data["visit"]
        if not scope_to_user(Visit.objects.all(), request.user).filter(pk=visit.pk).exists():
            raise NotFound("Visit not found.")
        discharge = services.request_discharge(
            visit=visit, actor=request.user, reason=serializer.validated_data["reason"]
        )
        return self._respond(discharge, "Discharge requested successfully", status.HTTP_201_CREATED)

    @extend_schema(responses=DischargeSummarySerializer)
    @action(detail=True, methods=["get"])
    def summary(self, request, pk=None):
        discharge = self.get_object()
        data = DischargeSummarySerializer(discharge).data
        data.update(
            {
                "discharge_number": discharge.discharge_number,
                "patient_id": discharge.patient.patient_id,
                "patient_name": discharge.patient.full_name,
                "status": discharge.status,
            }
        )
        return api_response(data, "Discharge summary retrieved successfully")

    @extend_schema(request=DischargeSummarySerializer, responses=DischargeSerializer)
    @summary.mapping.put
    def update_summary(self, request, pk=None):
        discharge = self.get_object()
        serializer = DischargeSummarySerializer(discharge, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        services.update_summary(discharge, actor=request.user, data=dict(serializer.validated_data))
        return self._respond(discharge, "Discharge summary updated successfully")

    @extend_schema(responses=BillingValidationSerializer)
    @action(detail=True, methods=["get"], url_path="billing-validation")
    def billing_validation(self, request, pk=None):
        discharge = self.get_object()
        checks = services.billing_checks(discharge)
        data = {
            "discharge_number": discharge.discharge_number,
            "is_cleared": all(c["passed"] for c in checks),
            "checks": checks,
        }
        return api_response(data, "Final billing validation report")

    @extend_schema(request=None, responses=BillingValidationSerializer)
    @billing_validation.mapping.post
    def run_billing_validation(self, request, pk=None):
        discharge = self.get_object()
        discharge, checks = services.validate_final_billing(discharge, actor=request.user)
        data = {
            "discharge_number": discharge.discharge_number,
            "is_cleared": True,
            "checks": checks,
        }
        return api_response(data, "Final billing validated. Patient may be discharged.")

    @extend_schema(request=None, responses=DischargeSerializer)
    @action(detail=True, methods=["post"])
    def confirm(self, request, pk=None):
        discharge = self.get_object()
        services.confirm_discharge(discharge, actor=request.user)
        return self._respond(discharge, "Patient discharged successfully")

    @extend_schema(
        parameters=[OpenApiParameter("patient", OpenApiTypes.STR, required=False)],
        responses=DischargeSerializer(many=True),
    )
    @action(detail=False, methods=["get"])
    def history(self, request):
        patients = visible_patients(request.user)
        patient_id = request.query_params.get("patient")
        if patient_id:
            patients = patients.filter(patient_id=patient_id)
        elif request.user.role != Role.PATIENT:
            raise ValidationError({"patient": ["This query parameter is required."]})
        patient = patients.first()
        if patient is None:
            raise NotFound("Patient not found.")
        queryset = self.get_queryset().filter(patient=patient).order_by("-created_at")
        page = self.paginate_queryset(queryset)
        return self.get_paginated_response(DischargeSerializer(page, many=True).data)
