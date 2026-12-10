from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from apps.accounts import roles
from apps.accounts.models import DoctorProfile
from apps.appointments.views import appointments_for
from apps.checkins import services
from apps.checkins.models import CheckIn
from apps.checkins.serializers import (
    CallNextSerializer,
    CheckInCreateSerializer,
    CheckInSerializer,
    TokenSerializer,
)
from apps.checkins.services import queue_position
from apps.common.permissions import RolePermission
from apps.common.responses import api_response
from apps.patients.selectors import scope_to_user

Role = roles.Role
QUEUE_ROLES = roles.FRONT_DESK | {Role.DOCTOR}

DOCTOR_DATE_PARAMS = [
    OpenApiParameter("doctor", OpenApiTypes.INT, description="Doctor id (doctors: own queue)"),
    OpenApiParameter("date", OpenApiTypes.DATE, description="Queue date (default: today)"),
]


@extend_schema(tags=["Check-in & Queue"])
class CheckInViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    """Patient check-in, token generation, queue management and waiting list."""

    lookup_value_regex = r"\d+"
    permission_classes = [RolePermission]
    role_permissions = {
        "create": roles.FRONT_DESK,
        "list": roles.EVERYONE,
        "retrieve": roles.EVERYONE,
        "checkin_status": roles.EVERYONE,
        "token": roles.EVERYONE,
        "queue": QUEUE_ROLES,
        "waiting": QUEUE_ROLES,
        "call_next": QUEUE_ROLES,
        "call": QUEUE_ROLES,
    }
    filterset_fields = ["status", "doctor", "queue_date"]
    search_fields = ["token_number", "patient__patient_id"]
    ordering_fields = ["queue_number", "checked_in_at"]
    success_messages = {"list": "Check-ins retrieved successfully"}
    failure_messages = {"create": "Patient check-in failed"}

    def get_queryset(self):
        queryset = CheckIn.objects.select_related("patient", "doctor__user", "appointment", "visit")
        user = self.request.user
        if getattr(user, "role", None) == Role.DOCTOR:
            return queryset.filter(doctor__user=user)
        return scope_to_user(queryset, user)

    def get_serializer_class(self):
        return CheckInCreateSerializer if self.action == "create" else CheckInSerializer

    def _resolve_doctor(self, doctor_id) -> DoctorProfile:
        user = self.request.user
        if user.role == Role.DOCTOR:
            doctor = getattr(user, "doctor_profile", None)
            if doctor is None or (doctor_id and str(doctor.pk) != str(doctor_id)):
                raise PermissionDenied("Doctors can only manage their own queue.")
            return doctor
        if not doctor_id:
            raise ValidationError({"doctor": ["This parameter is required."]})
        doctor = (
            DoctorProfile.objects.filter(pk=doctor_id).first() if str(doctor_id).isdigit() else None
        )
        if doctor is None:
            raise NotFound("Doctor not found.")
        return doctor

    def _queue_date(self):
        raw = self.request.query_params.get("date")
        if not raw:
            return timezone.localdate()
        from datetime import date

        try:
            return date.fromisoformat(raw)
        except ValueError as exc:
            raise ValidationError({"date": ["Use YYYY-MM-DD format."]}) from exc

    @extend_schema(request=CheckInCreateSerializer, responses={201: CheckInSerializer})
    def create(self, request, *args, **kwargs):
        serializer = CheckInCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        appointment = serializer.validated_data["appointment"]
        if not appointments_for(request.user).filter(pk=appointment.pk).exists():
            raise NotFound("Appointment not found.")
        checkin = services.check_in(appointment, actor=request.user)
        checkin = self.get_queryset().get(pk=checkin.pk)
        return api_response(
            CheckInSerializer(checkin).data,
            f"Patient checked in successfully. Queue token {checkin.token_number}",
            status.HTTP_201_CREATED,
        )

    @extend_schema(responses=CheckInSerializer)
    @action(detail=True, methods=["get"], url_path="status")
    def checkin_status(self, request, pk=None):
        checkin = self.get_object()
        data = {
            "token_number": checkin.token_number,
            "status": checkin.status,
            "patients_ahead": queue_position(checkin),
            "visit_stage": checkin.visit.stage,
            "checked_in_at": checkin.checked_in_at,
            "called_at": checkin.called_at,
            "completed_at": checkin.completed_at,
        }
        return api_response(data, "Check-in status retrieved successfully")

    @extend_schema(responses=TokenSerializer)
    @action(detail=True, methods=["get"])
    def token(self, request, pk=None):
        checkin = self.get_object()
        data = {
            "token_number": checkin.token_number,
            "queue_number": checkin.queue_number,
            "queue_date": checkin.queue_date,
            "patient_id": checkin.patient.patient_id,
            "patient_name": checkin.patient.full_name,
            "doctor": checkin.doctor.name,
            "status": checkin.status,
            "patients_ahead": queue_position(checkin),
        }
        return api_response(TokenSerializer(data).data, "Queue token retrieved successfully")

    @extend_schema(parameters=DOCTOR_DATE_PARAMS, responses=CheckInSerializer(many=True))
    @action(detail=False, methods=["get"])
    def queue(self, request):
        doctor = self._resolve_doctor(request.query_params.get("doctor"))
        queue_date = self._queue_date()
        entries = list(
            CheckIn.objects.filter(doctor=doctor, queue_date=queue_date)
            .select_related("patient", "doctor__user", "appointment", "visit")
            .order_by("queue_number")
        )
        data = {
            "doctor_id": doctor.pk,
            "doctor": doctor.name,
            "queue_date": queue_date,
            "summary": {s: sum(1 for e in entries if e.status == s) for s in CheckIn.Status.values},
            "entries": CheckInSerializer(entries, many=True).data,
        }
        return api_response(data, "Queue retrieved successfully")

    @extend_schema(parameters=DOCTOR_DATE_PARAMS, responses=CheckInSerializer(many=True))
    @action(detail=False, methods=["get"])
    def waiting(self, request):
        doctor = self._resolve_doctor(request.query_params.get("doctor"))
        entries = (
            CheckIn.objects.filter(
                doctor=doctor, queue_date=self._queue_date(), status=CheckIn.Status.WAITING
            )
            .select_related("patient", "doctor__user", "appointment", "visit")
            .order_by("queue_number")
        )
        return api_response(
            CheckInSerializer(entries, many=True).data, "Waiting patients retrieved successfully"
        )

    @extend_schema(request=CallNextSerializer, responses=CheckInSerializer)
    @action(detail=False, methods=["post"], url_path="queue/call-next")
    def call_next(self, request):
        doctor_id = request.data.get("doctor")
        doctor = self._resolve_doctor(doctor_id)
        checkin = services.call_next(doctor, actor=request.user)
        return api_response(
            CheckInSerializer(self.get_queryset().get(pk=checkin.pk)).data,
            f"Token {checkin.token_number} called",
        )

    @extend_schema(request=None, responses=CheckInSerializer)
    @action(detail=True, methods=["post"])
    def call(self, request, pk=None):
        checkin = self.get_object()  # doctors only ever see their own queue entries
        checkin = services.call_patient(checkin, actor=request.user)
        return api_response(
            CheckInSerializer(self.get_queryset().get(pk=checkin.pk)).data,
            f"Token {checkin.token_number} called",
        )
