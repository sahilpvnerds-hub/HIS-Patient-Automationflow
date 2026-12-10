import django_filters
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound

from apps.accounts import roles
from apps.accounts.models import DoctorProfile
from apps.accounts.serializers import DoctorSerializer
from apps.common.permissions import RolePermission
from apps.common.responses import api_response
from apps.consultations import services
from apps.consultations.models import Consultation
from apps.consultations.serializers import (
    ClinicalNoteSerializer,
    ConsultationCreateSerializer,
    ConsultationSerializer,
    ConsultationWriteSerializer,
    DiagnosisSerializer,
)
from apps.patients.selectors import scope_to_user, visible_patients
from apps.workflow.models import Visit

Role = roles.Role
CLINICAL_READERS = roles.CLINICAL | {Role.PATIENT}


class ConsultationFilter(django_filters.FilterSet):
    patient = django_filters.CharFilter(field_name="patient__patient_id", lookup_expr="iexact")

    class Meta:
        model = Consultation
        fields = ["status", "doctor"]


@extend_schema(tags=["Consultations"])
class DoctorListViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """Doctor List API."""

    queryset = (
        DoctorProfile.objects.select_related("user")
        .prefetch_related("schedules")
        .filter(user__is_active=True)
        .order_by("id")
    )
    serializer_class = DoctorSerializer
    permission_classes = [RolePermission]
    role_permissions = {"list": roles.EVERYONE}
    filterset_fields = ["department", "specialization", "is_accepting_appointments"]
    search_fields = ["doctor_code", "user__first_name", "user__last_name", "specialization"]
    success_messages = {"list": "Doctors retrieved successfully"}


@extend_schema(tags=["Consultations"])
class ConsultationViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """Consultation create/update, diagnosis, clinical notes, completion and history."""

    lookup_value_regex = r"\d+"
    permission_classes = [RolePermission]
    role_permissions = {
        "list": CLINICAL_READERS,
        "retrieve": CLINICAL_READERS,
        "history": CLINICAL_READERS,
        "diagnoses": CLINICAL_READERS,
        "notes": roles.CLINICAL,
        "create": roles.DOCTORS,
        "partial_update": roles.DOCTORS,
        "add_diagnosis": roles.DOCTORS,
        "add_note": roles.DOCTORS,
        "complete": roles.DOCTORS,
    }
    filterset_class = ConsultationFilter
    search_fields = ["consultation_number", "chief_complaint", "diagnoses__description"]
    ordering_fields = ["started_at", "completed_at"]
    http_method_names = ["get", "post", "patch", "head", "options"]
    success_messages = {"list": "Consultations retrieved successfully"}
    failure_messages = {
        "create": "Consultation could not be started",
        "partial_update": "Consultation update failed",
        "add_diagnosis": "Diagnosis could not be recorded",
        "add_note": "Clinical note could not be added",
        "complete": "Consultation could not be completed",
    }

    def get_queryset(self):
        queryset = Consultation.objects.select_related(
            "patient", "doctor__user", "visit"
        ).prefetch_related("diagnoses", "clinical_notes__author")
        return scope_to_user(queryset, self.request.user)

    def get_serializer_class(self):
        if self.action == "create":
            return ConsultationCreateSerializer
        if self.action == "partial_update":
            return ConsultationWriteSerializer
        return ConsultationSerializer

    def _respond(self, consultation, message, code=status.HTTP_200_OK):
        consultation = self.get_queryset().get(pk=consultation.pk)
        return api_response(ConsultationSerializer(consultation).data, message, code)

    @extend_schema(request=ConsultationCreateSerializer, responses={201: ConsultationSerializer})
    def create(self, request, *args, **kwargs):
        serializer = ConsultationCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        visit = data.pop("visit")
        if not scope_to_user(Visit.objects.all(), request.user).filter(pk=visit.pk).exists():
            raise NotFound("Visit not found.")
        consultation = services.start_consultation(visit=visit, user=request.user, data=data)
        return self._respond(
            consultation, "Consultation started successfully", status.HTTP_201_CREATED
        )

    @extend_schema(request=ConsultationWriteSerializer, responses=ConsultationSerializer)
    def partial_update(self, request, *args, **kwargs):
        consultation = self.get_object()
        serializer = ConsultationWriteSerializer(consultation, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        services.update_consultation(
            consultation, user=request.user, data=dict(serializer.validated_data)
        )
        return self._respond(consultation, "Consultation updated successfully")

    @extend_schema(responses=DiagnosisSerializer(many=True))
    @action(detail=True, methods=["get"])
    def diagnoses(self, request, pk=None):
        consultation = self.get_object()
        return api_response(
            DiagnosisSerializer(consultation.diagnoses.all(), many=True).data,
            "Diagnoses retrieved successfully",
        )

    @extend_schema(request=DiagnosisSerializer, responses={201: DiagnosisSerializer})
    @diagnoses.mapping.post
    def add_diagnosis(self, request, pk=None):
        consultation = self.get_object()
        serializer = DiagnosisSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        diagnosis = services.add_diagnosis(
            consultation, user=request.user, data=dict(serializer.validated_data)
        )
        return api_response(
            DiagnosisSerializer(diagnosis).data,
            "Diagnosis recorded successfully",
            status.HTTP_201_CREATED,
        )

    @extend_schema(responses=ClinicalNoteSerializer(many=True))
    @action(detail=True, methods=["get"])
    def notes(self, request, pk=None):
        consultation = self.get_object()
        return api_response(
            ClinicalNoteSerializer(consultation.clinical_notes.all(), many=True).data,
            "Clinical notes retrieved successfully",
        )

    @extend_schema(request=ClinicalNoteSerializer, responses={201: ClinicalNoteSerializer})
    @notes.mapping.post
    def add_note(self, request, pk=None):
        consultation = self.get_object()
        serializer = ClinicalNoteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        note = services.add_clinical_note(
            consultation, user=request.user, data=dict(serializer.validated_data)
        )
        return api_response(
            ClinicalNoteSerializer(note).data,
            "Clinical note added successfully",
            status.HTTP_201_CREATED,
        )

    @extend_schema(request=None, responses=ConsultationSerializer)
    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        consultation = self.get_object()
        services.complete_consultation(consultation, user=request.user)
        return self._respond(consultation, "Consultation completed successfully")

    @extend_schema(
        parameters=[OpenApiParameter("patient", OpenApiTypes.STR, required=False)],
        responses=ConsultationSerializer(many=True),
    )
    @action(detail=False, methods=["get"])
    def history(self, request):
        patients = visible_patients(request.user)
        patient_id = request.query_params.get("patient")
        if patient_id:
            patients = patients.filter(patient_id=patient_id)
        elif request.user.role != Role.PATIENT:
            from rest_framework.exceptions import ValidationError

            raise ValidationError({"patient": ["This query parameter is required."]})
        patient = patients.first()
        if patient is None:
            raise NotFound("Patient not found.")
        queryset = self.get_queryset().filter(patient=patient).order_by("-started_at")
        page = self.paginate_queryset(queryset)
        return self.get_paginated_response(ConsultationSerializer(page, many=True).data)
