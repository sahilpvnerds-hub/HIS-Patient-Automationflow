import re
from datetime import date

from django.utils import timezone
from rest_framework import serializers

from apps.common.validators import validate_mobile, validate_person_name
from apps.patients.models import Patient


class PatientSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(read_only=True)
    age = serializers.IntegerField(read_only=True)
    has_portal_account = serializers.SerializerMethodField()

    class Meta:
        model = Patient
        fields = [
            "id",
            "patient_id",
            "first_name",
            "last_name",
            "full_name",
            "date_of_birth",
            "age",
            "gender",
            "mobile",
            "email",
            "address",
            "blood_group",
            "registration_date",
            "status",
            "status_reason",
            "has_portal_account",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def get_has_portal_account(self, obj) -> bool:
        return obj.user_id is not None


class PatientBriefSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(read_only=True)

    class Meta:
        model = Patient
        fields = ["patient_id", "full_name", "gender", "date_of_birth", "mobile", "status"]


class PatientWriteSerializer(serializers.ModelSerializer):
    """Input for registration and updates.

    Uniqueness is enforced by the service layer (which answers 409 Conflict), so the
    automatic ``UniqueValidator`` on ``mobile`` is replaced by a format validator.
    """

    class Meta:
        model = Patient
        fields = [
            "first_name",
            "last_name",
            "date_of_birth",
            "gender",
            "mobile",
            "email",
            "address",
            "blood_group",
        ]
        extra_kwargs = {
            "mobile": {"validators": [validate_mobile]},
            "first_name": {"validators": [validate_person_name]},
            "last_name": {"validators": [validate_person_name]},
        }

    def to_internal_value(self, data):
        if hasattr(data, "copy"):
            data = data.copy()
        mobile = data.get("mobile") if hasattr(data, "get") else None
        if isinstance(mobile, str):
            data["mobile"] = re.sub(r"[\s\-()]", "", mobile)
        return super().to_internal_value(data)

    def validate_first_name(self, value: str) -> str:
        return value.strip()

    def validate_last_name(self, value: str) -> str:
        return value.strip()

    def validate_email(self, value: str) -> str:
        return value.strip().lower()

    def validate_date_of_birth(self, value: date) -> date:
        today = timezone.localdate()
        if value > today:
            raise serializers.ValidationError("Date of birth cannot be in the future.")
        if today.year - value.year > 130:
            raise serializers.ValidationError("Date of birth is not plausible (over 130 years).")
        return value


class PatientStatusSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=Patient.Status.choices)
    reason = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")


class PatientSearchSerializer(serializers.Serializer):
    q = serializers.CharField(required=False, min_length=2, max_length=100)
    mobile = serializers.CharField(required=False, max_length=16)
    date_of_birth = serializers.DateField(required=False)
    patient_id = serializers.CharField(required=False, max_length=20)

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError(
                "Provide at least one search criterion: q, mobile, date_of_birth or patient_id."
            )
        return attrs
