import django_filters
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError

from apps.accounts import roles
from apps.common.permissions import RolePermission
from apps.common.responses import api_response
from apps.consultations.models import Consultation
from apps.patients.selectors import scope_to_user, visible_patients
from apps.prescriptions import services
from apps.prescriptions.models import Medicine, Prescription
from apps.prescriptions.serializers import (
    MedicineSerializer,
    PrescriptionCreateSerializer,
    PrescriptionSerializer,
    PrescriptionUpdateSerializer,
)

Role = roles.Role
RX_READERS = roles.CLINICAL | {Role.PATIENT, Role.BILLING_CLERK}


@extend_schema(tags=["Prescriptions"])
class MedicineViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """Medicine List API (catalogue). Administrators maintain the catalogue."""

    lookup_value_regex = r"\d+"
    queryset = Medicine.objects.all()
    serializer_class = MedicineSerializer
    permission_classes = [RolePermission]
    role_permissions = {
        "list": roles.STAFF,
        "retrieve": roles.STAFF,
        "create": roles.ADMIN,
        "partial_update": roles.ADMIN,
    }
    filterset_fields = ["form", "is_active"]
    search_fields = ["code", "name", "generic_name"]
    ordering_fields = ["name", "unit_price"]
    http_method_names = ["get", "post", "patch", "head", "options"]
    success_messages = {
        "list": "Medicines retrieved successfully",
        "create": "Medicine added successfully",
        "partial_update": "Medicine updated successfully",
    }
    failure_messages = {"create": "Medicine could not be added"}


class PrescriptionFilter(django_filters.FilterSet):
    patient = django_filters.CharFilter(field_name="patient__patient_id", lookup_expr="iexact")

    class Meta:
        model = Prescription
        fields = ["status", "consultation", "doctor"]


@extend_schema(tags=["Prescriptions"])
class PrescriptionViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    lookup_value_regex = r"\d+"
    permission_classes = [RolePermission]
    role_permissions = {
        "list": RX_READERS,
        "retrieve": RX_READERS,
        "history": RX_READERS,
        "create": roles.DOCTORS,
        "update": roles.DOCTORS,
        "partial_update": roles.DOCTORS,
    }
    filterset_class = PrescriptionFilter
    search_fields = ["prescription_number", "items__medicine__name"]
    http_method_names = ["get", "post", "put", "patch", "head", "options"]
    success_messages = {"list": "Prescriptions retrieved successfully"}
    failure_messages = {
        "create": "Prescription creation failed",
        "update": "Prescription update failed",
        "partial_update": "Prescription update failed",
    }

    def get_queryset(self):
        queryset = Prescription.objects.select_related(
            "patient", "doctor__user", "consultation"
        ).prefetch_related("items__medicine")
        return scope_to_user(queryset, self.request.user)

    def get_serializer_class(self):
        if self.action == "create":
            return PrescriptionCreateSerializer
        if self.action in {"update", "partial_update"}:
            return PrescriptionUpdateSerializer
        return PrescriptionSerializer

    def _respond(self, prescription, message, code=status.HTTP_200_OK):
        prescription = self.get_queryset().get(pk=prescription.pk)
        return api_response(PrescriptionSerializer(prescription).data, message, code)

    @extend_schema(request=PrescriptionCreateSerializer, responses={201: PrescriptionSerializer})
    def create(self, request, *args, **kwargs):
        serializer = PrescriptionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        consultation = data["consultation"]
        if (
            not scope_to_user(Consultation.objects.all(), request.user)
            .filter(pk=consultation.pk)
            .exists()
        ):
            raise NotFound("Consultation not found.")
        prescription = services.create_prescription(
            consultation=consultation,
            user=request.user,
            items=[dict(item) for item in data["items"]],
            notes=data["notes"],
        )
        return self._respond(
            prescription, "Prescription created successfully", status.HTTP_201_CREATED
        )

    @extend_schema(request=PrescriptionUpdateSerializer, responses=PrescriptionSerializer)
    def update(self, request, *args, **kwargs):
        prescription = self.get_object()
        serializer = PrescriptionUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        items = data.get("items")
        services.update_prescription(
            prescription,
            user=request.user,
            items=[dict(item) for item in items] if items is not None else None,
            notes=data.get("notes"),
        )
        return self._respond(prescription, "Prescription updated successfully")

    @extend_schema(
        parameters=[OpenApiParameter("patient", OpenApiTypes.STR, required=False)],
        responses=PrescriptionSerializer(many=True),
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
        return self.get_paginated_response(PrescriptionSerializer(page, many=True).data)
