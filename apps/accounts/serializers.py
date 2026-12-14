from django.conf import settings
from rest_framework import exceptions, serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from apps.accounts import lockout
from apps.accounts.models import DoctorLeave, DoctorProfile, DoctorSchedule, User
from apps.messaging.events import SECURITY_LOGIN_LOCKED, publish_event


class UserSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(read_only=True)
    patient_id = serializers.SerializerMethodField()
    doctor_id = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "first_name",
            "last_name",
            "full_name",
            "email",
            "phone",
            "role",
            "is_active",
            "patient_id",
            "doctor_id",
            "date_joined",
            "last_login",
        ]
        read_only_fields = ["id", "username", "date_joined", "last_login"]

    def get_patient_id(self, obj) -> str | None:
        patient = getattr(obj, "patient_record", None)
        return patient.patient_id if patient else None

    def get_doctor_id(self, obj) -> int | None:
        doctor = getattr(obj, "doctor_profile", None)
        return doctor.id if doctor else None


class UserCreateSerializer(serializers.Serializer):
    username = serializers.RegexField(r"^[\w.@+-]{3,150}$")
    password = serializers.CharField(
        write_only=True, min_length=8, style={"input_type": "password"}
    )
    first_name = serializers.CharField(max_length=150)
    last_name = serializers.CharField(max_length=150)
    email = serializers.EmailField(required=False, allow_blank=True)
    phone = serializers.CharField(max_length=20, required=False, allow_blank=True)
    role = serializers.ChoiceField(choices=[r for r in User.Role.choices if r[0] != "DOCTOR"])
    patient_id = serializers.CharField(required=False, allow_blank=True)


class UserUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["first_name", "last_name", "email", "phone", "is_active"]


class LoginSerializer(TokenObtainPairSerializer):
    def _generic_failure(self) -> exceptions.AuthenticationFailed:
        # FRD LOG-01: one generic message for wrong password, unknown, inactive or locked.
        return exceptions.AuthenticationFailed(
            self.error_messages["no_active_account"], "no_active_account"
        )

    def validate(self, attrs):
        username = str(attrs.get(self.username_field, "")).strip()
        if lockout.is_locked(username):
            raise self._generic_failure()
        try:
            data = super().validate(attrs)
        except exceptions.AuthenticationFailed:
            count = lockout.register_failure(username)
            if count == settings.LOGIN_LOCKOUT_THRESHOLD:
                request = self.context.get("request")
                publish_event(
                    SECURITY_LOGIN_LOCKED,
                    {
                        "source": "login",
                        "username": username[:150],
                        "failed_attempts": count,
                        "lockout_minutes": settings.LOGIN_LOCKOUT_MINUTES,
                        "client_ip": request.META.get("REMOTE_ADDR", "") if request else "",
                    },
                )
            raise self._generic_failure() from None
        lockout.reset(username)
        data["user"] = UserSerializer(self.user).data
        return data


class LogoutSerializer(serializers.Serializer):
    refresh = serializers.CharField()


class DoctorScheduleSerializer(serializers.ModelSerializer):
    weekday_name = serializers.CharField(source="get_weekday_display", read_only=True)

    class Meta:
        model = DoctorSchedule
        fields = [
            "id",
            "weekday",
            "weekday_name",
            "start_time",
            "end_time",
            "slot_minutes",
            "is_active",
        ]
        read_only_fields = ["id"]


class DoctorLeaveSerializer(serializers.ModelSerializer):
    class Meta:
        model = DoctorLeave
        fields = ["id", "date", "reason", "created_at"]
        read_only_fields = ["id", "created_at"]


class DoctorSerializer(serializers.ModelSerializer):
    name = serializers.CharField(read_only=True)
    user_id = serializers.IntegerField(source="user.id", read_only=True)
    email = serializers.EmailField(source="user.email", read_only=True)
    is_active = serializers.BooleanField(read_only=True)
    schedules = DoctorScheduleSerializer(many=True, read_only=True)

    class Meta:
        model = DoctorProfile
        fields = [
            "id",
            "doctor_code",
            "user_id",
            "name",
            "email",
            "specialization",
            "department",
            "license_number",
            "qualification",
            "consultation_fee",
            "is_accepting_appointments",
            "is_active",
            "schedules",
        ]


class DoctorBriefSerializer(serializers.ModelSerializer):
    name = serializers.CharField(read_only=True)

    class Meta:
        model = DoctorProfile
        fields = ["id", "doctor_code", "name", "specialization", "department"]


class DoctorCreateSerializer(serializers.Serializer):
    username = serializers.RegexField(r"^[\w.@+-]{3,150}$")
    password = serializers.CharField(
        write_only=True, min_length=8, style={"input_type": "password"}
    )
    first_name = serializers.CharField(max_length=150)
    last_name = serializers.CharField(max_length=150)
    email = serializers.EmailField(required=False, allow_blank=True)
    specialization = serializers.CharField(max_length=100)
    department = serializers.CharField(max_length=100)
    license_number = serializers.CharField(max_length=50)
    qualification = serializers.CharField(max_length=150, required=False, allow_blank=True)
    consultation_fee = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=0)
    schedules = DoctorScheduleSerializer(many=True)


class DoctorUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = DoctorProfile
        fields = [
            "specialization",
            "department",
            "qualification",
            "consultation_fee",
            "is_accepting_appointments",
        ]


class ScheduleReplaceSerializer(serializers.Serializer):
    schedules = DoctorScheduleSerializer(many=True)
