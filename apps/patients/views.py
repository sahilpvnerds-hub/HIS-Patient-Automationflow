from django.db.models import Q
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action

from apps.accounts import roles
from apps.common.permissions import RolePermission
from apps.common.responses import api_response
from apps.patients import services
from apps.patients.history import build_patient_history
from apps.patients.selectors import visible_patients
from apps.patients.serializers import (
    PatientSearchSerializer,
    PatientSerializer,
    PatientStatusSerializer,
    PatientWriteSerializer,
)

Role = roles.Role
PATIENT_READERS = frozenset(
    {Role.ADMIN, Role.RECEPTIONIST, Role.NURSE, Role.BILLING_CLERK, Role.DOCTOR, Role.PATIENT}
)


@extend_schema(tags=["Patients"])
class PatientViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """Patient registration, profile, update, search, list, history and status APIs."""

    lookup_field = "patient_id"
    lookup_value_regex = r"PAT-\d+"
    permission_classes = [RolePermission]
    role_permissions = {
        "list": PATIENT_READERS,
        "retrieve": PATIENT_READERS,
        "search": PATIENT_READERS,
        "history": PATIENT_READERS,
        "create": roles.RECEPTION,
        "update": roles.RECEPTION,
        "partial_update": roles.RECEPTION,
        "change_status": roles.RECEPTION,
    }
    filterset_fields = ["status", "gender", "blood_group", "registration_date"]
    search_fields = ["patient_id", "first_name", "last_name", "mobile", "email"]
    ordering_fields = ["registration_date", "last_name", "patient_id", "created_at"]
    success_messages = {
        "list": "Patients retrieved successfully",
        "retrieve": "Patient profile retrieved successfully",
    }
    failure_messages = {
        "create": "Patient registration failed",
        "update": "Patient update failed",
        "partial_update": "Patient update failed",
        "search": "Patient search failed",
        "change_status": "Patient status update failed",
    }

    def get_queryset(self):
        return visible_patients(self.request.user)

    def get_serializer_class(self):
        if self.action in {"create", "update", "partial_update"}:
            return PatientWriteSerializer
        return PatientSerializer

    @extend_schema(request=PatientWriteSerializer, responses={201: PatientSerializer})
    def create(self, request, *args, **kwargs):
        serializer = PatientWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        patient = services.register_patient(actor=request.user, **serializer.validated_data)
        return api_response(
            PatientSerializer(patient).data,
            "Patient registered successfully",
            status.HTTP_201_CREATED,
        )

    @extend_schema(request=PatientWriteSerializer, responses=PatientSerializer)
    def update(self, request, *args, **kwargs):
        patient = self.get_object()
        partial = kwargs.pop("partial", False)
        serializer = PatientWriteSerializer(patient, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        patient = services.update_patient(
            patient, actor=request.user, data=dict(serializer.validated_data)
        )
        return api_response(PatientSerializer(patient).data, "Patient details updated successfully")

    @extend_schema(
        parameters=[
            OpenApiParameter("q", OpenApiTypes.STR, description="Name / patient id / mobile"),
            OpenApiParameter("mobile", OpenApiTypes.STR),
            OpenApiParameter("date_of_birth", OpenApiTypes.DATE),
            OpenApiParameter("patient_id", OpenApiTypes.STR),
        ],
        responses=PatientSerializer(many=True),
    )
    @action(detail=False, methods=["get"])
    def search(self, request):
        criteria = PatientSearchSerializer(data=request.query_params)
        criteria.is_valid(raise_exception=True)
        params = criteria.validated_data
        queryset = self.get_queryset()
        if "q" in params:
            q = params["q"].strip()
            name_filter = Q()
            for term in q.split()[:3]:
                name_filter &= Q(first_name__icontains=term) | Q(last_name__icontains=term)
            queryset = queryset.filter(
                name_filter | Q(patient_id__iexact=q) | Q(mobile__icontains=q)
            )
        if "mobile" in params:
            queryset = queryset.filter(mobile__icontains=params["mobile"])
        if "date_of_birth" in params:
            queryset = queryset.filter(date_of_birth=params["date_of_birth"])
        if "patient_id" in params:
            queryset = queryset.filter(patient_id__iexact=params["patient_id"])
        page = self.paginate_queryset(queryset.order_by("last_name", "first_name"))
        return self.get_paginated_response(PatientSerializer(page, many=True).data)

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    @action(detail=True, methods=["get"])
    def history(self, request, patient_id=None):
        patient = self.get_object()
        return api_response(
            build_patient_history(patient), "Patient history retrieved successfully"
        )

    @extend_schema(request=PatientStatusSerializer, responses=PatientSerializer)
    @action(detail=True, methods=["post"], url_path="status")
    def change_status(self, request, patient_id=None):
        patient = self.get_object()
        serializer = PatientStatusSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        patient = services.change_status(
            patient,
            status=serializer.validated_data["status"],
            reason=serializer.validated_data["reason"],
            actor=request.user,
        )
        return api_response(PatientSerializer(patient).data, "Patient status updated successfully")
