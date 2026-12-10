from drf_spectacular.utils import extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from apps.accounts import roles, services
from apps.accounts.models import DoctorProfile, User
from apps.accounts.serializers import (
    DoctorCreateSerializer,
    DoctorLeaveSerializer,
    DoctorSerializer,
    DoctorUpdateSerializer,
    LoginSerializer,
    LogoutSerializer,
    ScheduleReplaceSerializer,
    UserCreateSerializer,
    UserSerializer,
    UserUpdateSerializer,
)
from apps.common.exceptions import BusinessRuleError
from apps.common.permissions import RolePermission
from apps.common.responses import api_response
from apps.common.throttling import LoginThrottle


@extend_schema(tags=["Authentication"])
class LoginView(TokenObtainPairView):
    serializer_class = LoginSerializer
    throttle_classes = [LoginThrottle]
    throttle_scope = "login"
    success_messages = {None: "Login successful"}

    def post(self, request, *args, **kwargs):
        response = super().post(request, *args, **kwargs)
        response.message = "Login successful"
        return response


@extend_schema(tags=["Authentication"])
class RefreshView(TokenRefreshView):
    def post(self, request, *args, **kwargs):
        response = super().post(request, *args, **kwargs)
        response.message = "Token refreshed successfully"
        return response


@extend_schema(tags=["Authentication"], request=LogoutSerializer, responses={200: None})
class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = LogoutSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            token = RefreshToken(serializer.validated_data["refresh"])
            if str(token.get("user_id")) != str(request.user.pk):
                raise BusinessRuleError("Refresh token does not belong to the current user.")
            token.blacklist()
        except TokenError as exc:
            raise BusinessRuleError("Invalid or expired refresh token.") from exc
        return api_response(None, "Logged out successfully")


@extend_schema(tags=["Authentication"], responses=UserSerializer)
class MeView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return api_response(UserSerializer(request.user).data, "Current user profile")


@extend_schema(tags=["Accounts"])
class UserViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """Administrator management of staff and patient-portal users (no hard deletes)."""

    queryset = User.objects.select_related("doctor_profile", "patient_record").order_by("id")
    lookup_value_regex = r"\d+"
    permission_classes = [RolePermission]
    role_permissions = {"*": roles.ADMIN}
    filterset_fields = ["role", "is_active"]
    search_fields = ["username", "first_name", "last_name", "email"]
    http_method_names = ["get", "post", "patch", "head", "options"]
    success_messages = {"create": "User created successfully", "partial_update": "User updated"}
    failure_messages = {"create": "User creation failed"}

    def get_serializer_class(self):
        if self.action == "create":
            return UserCreateSerializer
        if self.action == "partial_update":
            return UserUpdateSerializer
        return UserSerializer

    @extend_schema(request=UserCreateSerializer, responses={201: UserSerializer})
    def create(self, request, *args, **kwargs):
        serializer = UserCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        user = services.create_user(
            password=data.pop("password"), patient_id=data.pop("patient_id", None) or None, **data
        )
        return api_response(
            UserSerializer(user).data, "User created successfully", status.HTTP_201_CREATED
        )

    def partial_update(self, request, *args, **kwargs):
        user = self.get_object()
        serializer = UserUpdateSerializer(user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return api_response(UserSerializer(user).data, "User updated")


@extend_schema(tags=["Doctors"])
class DoctorViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    queryset = (
        DoctorProfile.objects.select_related("user").prefetch_related("schedules").order_by("id")
    )
    lookup_value_regex = r"\d+"
    permission_classes = [RolePermission]
    role_permissions = {
        "list": roles.EVERYONE,
        "retrieve": roles.EVERYONE,
        "create": roles.ADMIN,
        "partial_update": roles.ADMIN,
        "schedules": roles.ADMIN,
        "leaves": roles.EVERYONE,
        "add_leave": roles.ADMIN,
    }
    filterset_fields = ["department", "specialization", "is_accepting_appointments"]
    search_fields = ["doctor_code", "user__first_name", "user__last_name", "specialization"]
    http_method_names = ["get", "post", "patch", "put", "head", "options"]
    success_messages = {"list": "Doctors retrieved successfully"}
    failure_messages = {"create": "Doctor registration failed"}

    def get_serializer_class(self):
        if self.action == "create":
            return DoctorCreateSerializer
        if self.action == "partial_update":
            return DoctorUpdateSerializer
        return DoctorSerializer

    @extend_schema(request=DoctorCreateSerializer, responses={201: DoctorSerializer})
    def create(self, request, *args, **kwargs):
        serializer = DoctorCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        schedules = [dict(s) for s in data.pop("schedules")]
        user_fields = ["username", "password", "first_name", "last_name", "email"]
        user_data = {k: data.pop(k) for k in user_fields if k in data}
        doctor = services.create_doctor(user_data=user_data, profile_data=data, schedules=schedules)
        return api_response(
            DoctorSerializer(doctor).data, "Doctor registered successfully", status.HTTP_201_CREATED
        )

    def partial_update(self, request, *args, **kwargs):
        doctor = self.get_object()
        serializer = DoctorUpdateSerializer(doctor, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return api_response(DoctorSerializer(doctor).data, "Doctor updated")

    @extend_schema(request=ScheduleReplaceSerializer, responses=DoctorSerializer)
    @action(detail=True, methods=["put"])
    def schedules(self, request, pk=None):
        doctor = self.get_object()
        serializer = ScheduleReplaceSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.replace_schedules(
            doctor, [dict(s) for s in serializer.validated_data["schedules"]]
        )
        doctor = self.get_queryset().get(pk=doctor.pk)
        return api_response(DoctorSerializer(doctor).data, "Doctor schedule updated")

    @extend_schema(responses=DoctorLeaveSerializer(many=True))
    @action(detail=True, methods=["get"])
    def leaves(self, request, pk=None):
        doctor = self.get_object()
        data = DoctorLeaveSerializer(doctor.leaves.all(), many=True).data
        return api_response(data, "Doctor leave days")

    @extend_schema(request=DoctorLeaveSerializer, responses={201: DoctorLeaveSerializer})
    @leaves.mapping.post
    def add_leave(self, request, pk=None):
        doctor = self.get_object()
        serializer = DoctorLeaveSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        leave = services.add_leave(doctor, **serializer.validated_data)
        return api_response(
            DoctorLeaveSerializer(leave).data, "Doctor leave recorded", status.HTTP_201_CREATED
        )
