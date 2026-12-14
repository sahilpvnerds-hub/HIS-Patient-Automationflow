import django_filters
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError

from apps.accounts import roles
from apps.appointments import cache as availability_cache
from apps.appointments import services
from apps.appointments.models import Appointment
from apps.appointments.serializers import (
    AppointmentCancelSerializer,
    AppointmentCreateSerializer,
    AppointmentSerializer,
    AppointmentUpdateSerializer,
    AvailabilityQuerySerializer,
    AvailabilitySerializer,
)
from apps.common.permissions import RolePermission
from apps.common.responses import api_response
from apps.patients.selectors import scope_to_user, visible_patients

Role = roles.Role


class AppointmentFilter(django_filters.FilterSet):
    patient = django_filters.CharFilter(field_name="patient__patient_id", lookup_expr="iexact")
    date_from = django_filters.DateFilter(field_name="appointment_date", lookup_expr="gte")
    date_to = django_filters.DateFilter(field_name="appointment_date", lookup_expr="lte")

    class Meta:
        model = Appointment
        fields = ["doctor", "status", "appointment_date", "appointment_type"]


def appointments_for(user):
    queryset = Appointment.objects.select_related("patient", "doctor__user", "visit")
    if getattr(user, "role", None) == Role.DOCTOR:
        return queryset.filter(doctor__user=user)
    return scope_to_user(queryset, user)


@extend_schema(tags=["Appointments"])
class AppointmentViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """Create / update / cancel / list appointments, doctor availability and history."""

    lookup_value_regex = r"\d+"
    permission_classes = [RolePermission]
    role_permissions = {
        "list": roles.EVERYONE,
        "retrieve": roles.EVERYONE,
        "history": roles.EVERYONE,
        "doctor_availability": roles.EVERYONE,
        "create": roles.RECEPTION | {Role.PATIENT},
        "partial_update": roles.RECEPTION,
        "cancel": roles.RECEPTION | {Role.PATIENT},
    }
    filterset_class = AppointmentFilter
    search_fields = ["appointment_number", "patient__first_name", "patient__last_name"]
    ordering_fields = ["appointment_date", "start_time", "created_at"]
    http_method_names = ["get", "post", "patch", "head", "options"]
    success_messages = {"list": "Appointments retrieved successfully"}
    failure_messages = {
        "create": "Appointment booking failed",
        "partial_update": "Appointment update failed",
        "cancel": "Appointment cancellation failed",
        "doctor_availability": "Doctor availability lookup failed",
    }

    def get_queryset(self):
        return appointments_for(self.request.user)

    def get_serializer_class(self):
        if self.action == "create":
            return AppointmentCreateSerializer
        if self.action == "partial_update":
            return AppointmentUpdateSerializer
        return AppointmentSerializer

    @extend_schema(request=AppointmentCreateSerializer, responses={201: AppointmentSerializer})
    def create(self, request, *args, **kwargs):
        serializer = AppointmentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        if not visible_patients(request.user).filter(pk=data["patient"].pk).exists():
            raise NotFound("Patient not found.")
        appointment = services.book_appointment(actor=request.user, **data)
        appointment = self.get_queryset().get(pk=appointment.pk)
        return api_response(
            AppointmentSerializer(appointment).data,
            "Appointment booked successfully",
            status.HTTP_201_CREATED,
        )

    @extend_schema(request=AppointmentUpdateSerializer, responses=AppointmentSerializer)
    def partial_update(self, request, *args, **kwargs):
        appointment = self.get_object()
        serializer = AppointmentUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.reschedule_appointment(
            appointment, actor=request.user, **serializer.validated_data
        )
        appointment = self.get_queryset().get(pk=appointment.pk)
        return api_response(
            AppointmentSerializer(appointment).data, "Appointment updated successfully"
        )

    @extend_schema(request=AppointmentCancelSerializer, responses=AppointmentSerializer)
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        appointment = self.get_object()
        serializer = AppointmentCancelSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.cancel_appointment(
            appointment, reason=serializer.validated_data["reason"], actor=request.user
        )
        appointment = self.get_queryset().get(pk=appointment.pk)
        return api_response(
            AppointmentSerializer(appointment).data, "Appointment cancelled successfully"
        )

    @extend_schema(
        parameters=[
            OpenApiParameter("doctor", OpenApiTypes.INT, required=True),
            OpenApiParameter("date", OpenApiTypes.DATE, required=True),
        ],
        responses=AvailabilitySerializer,
    )
    @action(detail=False, methods=["get"], url_path="doctor-availability")
    def doctor_availability(self, request):
        query = AvailabilityQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        doctor, on_date = query.validated_data["doctor"], query.validated_data["date"]
        data, hit = availability_cache.get_or_compute(
            doctor.pk, on_date, lambda: services.doctor_availability(doctor, on_date)
        )
        response = api_response(data, "Doctor availability retrieved successfully")
        response["X-Cache"] = "HIT" if hit else "MISS"
        return response

    @extend_schema(
        parameters=[OpenApiParameter("patient", OpenApiTypes.STR, description="Patient id")],
        responses=AppointmentSerializer(many=True),
    )
    @action(detail=False, methods=["get"])
    def history(self, request):
        patient_id = request.query_params.get("patient")
        user = request.user
        if user.role == Role.PATIENT:
            patient = visible_patients(user).first()
            if patient is None:
                raise NotFound("No patient record is linked to this account.")
        else:
            if not patient_id:
                raise ValidationError({"patient": ["This query parameter is required."]})
            patient = visible_patients(user).filter(patient_id=patient_id).first()
            if patient is None:
                raise NotFound("Patient not found.")
        queryset = (
            Appointment.objects.filter(patient=patient)
            .select_related("patient", "doctor__user", "visit")
            .order_by("-appointment_date", "-start_time")
        )
        page = self.paginate_queryset(queryset)
        return self.get_paginated_response(AppointmentSerializer(page, many=True).data)
