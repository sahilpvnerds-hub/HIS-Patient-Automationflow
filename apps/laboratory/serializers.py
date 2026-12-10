from rest_framework import serializers

from apps.accounts.models import User
from apps.accounts.serializers import DoctorBriefSerializer
from apps.common.validators import UppercaseCodeMixin
from apps.consultations.models import Consultation
from apps.laboratory.models import LabRequest, LabRequestItem, LabTest
from apps.patients.serializers import PatientBriefSerializer

RESULT_FIELDS = ("result_value", "result_unit", "reference_range", "is_abnormal", "remarks")


class LabTestSerializer(UppercaseCodeMixin, serializers.ModelSerializer):
    class Meta:
        model = LabTest
        fields = [
            "id",
            "code",
            "name",
            "category",
            "sample_type",
            "price",
            "unit",
            "reference_range",
            "turnaround_hours",
            "is_active",
        ]
        read_only_fields = ["id"]


class LabRequestItemSerializer(serializers.ModelSerializer):
    lab_test_id = serializers.IntegerField(source="lab_test.id", read_only=True)
    test_code = serializers.CharField(source="lab_test.code", read_only=True)
    test_name = serializers.CharField(source="lab_test.name", read_only=True)

    class Meta:
        model = LabRequestItem
        fields = [
            "id",
            "lab_test_id",
            "test_code",
            "test_name",
            "price",
            *RESULT_FIELDS,
            "result_entered_at",
        ]
        read_only_fields = fields


class LabRequestSerializer(serializers.ModelSerializer):
    patient = PatientBriefSerializer(read_only=True)
    requested_by = DoctorBriefSerializer(read_only=True)
    consultation_number = serializers.CharField(
        source="consultation.consultation_number", read_only=True
    )
    visit_number = serializers.CharField(source="visit.visit_number", read_only=True)
    items = LabRequestItemSerializer(many=True, read_only=True)
    has_report_file = serializers.SerializerMethodField()

    class Meta:
        model = LabRequest
        fields = [
            "id",
            "request_number",
            "consultation",
            "consultation_number",
            "visit_number",
            "patient",
            "requested_by",
            "priority",
            "clinical_notes",
            "status",
            "items",
            "remarks",
            "has_report_file",
            "sample_collected_at",
            "processing_started_at",
            "completed_at",
            "report_available_at",
            "cancelled_at",
            "created_at",
        ]
        read_only_fields = fields

    def get_has_report_file(self, obj) -> bool:
        return bool(obj.report_file)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get("request")
        user = getattr(request, "user", None)
        # Patients must not see unverified results before the report is released.
        if (
            getattr(user, "role", None) == User.Role.PATIENT
            and instance.status != LabRequest.Status.REPORT_AVAILABLE
        ):
            for item in data["items"]:
                for field in RESULT_FIELDS:
                    item[field] = None
        return data


class LabRequestCreateSerializer(serializers.Serializer):
    consultation = serializers.PrimaryKeyRelatedField(
        queryset=Consultation.objects.select_related("visit", "doctor", "patient")
    )
    priority = serializers.ChoiceField(
        choices=LabRequest.Priority.choices, default=LabRequest.Priority.ROUTINE
    )
    clinical_notes = serializers.CharField(
        max_length=2000, required=False, allow_blank=True, default=""
    )
    tests = serializers.PrimaryKeyRelatedField(
        queryset=LabTest.objects.all(), many=True, required=False, default=list
    )


class AssignTestsSerializer(serializers.Serializer):
    tests = serializers.PrimaryKeyRelatedField(
        queryset=LabTest.objects.all(), many=True, allow_empty=False
    )


class LabStatusSerializer(serializers.Serializer):
    status = serializers.ChoiceField(
        choices=[c for c in LabRequest.Status.choices if c[0] != LabRequest.Status.REQUESTED]
    )
    remarks = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")


class LabResultInputSerializer(serializers.Serializer):
    lab_test = serializers.PrimaryKeyRelatedField(queryset=LabTest.objects.all())
    result_value = serializers.CharField(max_length=255)
    result_unit = serializers.CharField(max_length=30, required=False, allow_blank=True)
    reference_range = serializers.CharField(max_length=100, required=False, allow_blank=True)
    is_abnormal = serializers.BooleanField(required=False, allow_null=True, default=None)
    remarks = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")

    def validate_result_value(self, value: str) -> str:
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Result value cannot be blank.")
        return value


class LabResultsSerializer(serializers.Serializer):
    results = LabResultInputSerializer(many=True, allow_empty=False)

    def validate_results(self, value):
        ids = [r["lab_test"].pk for r in value]
        if len(ids) != len(set(ids)):
            raise serializers.ValidationError("Each test may appear only once.")
        return value


class LabAttachmentSerializer(serializers.Serializer):
    file = serializers.FileField()
