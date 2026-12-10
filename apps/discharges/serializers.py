from django.utils import timezone
from rest_framework import serializers

from apps.discharges.models import Discharge
from apps.patients.serializers import PatientBriefSerializer
from apps.workflow.models import Visit

SUMMARY_FIELDS = [
    "final_diagnosis",
    "treatment_summary",
    "medications_on_discharge",
    "condition_at_discharge",
    "follow_up_instructions",
    "follow_up_date",
]


class DischargeSerializer(serializers.ModelSerializer):
    patient = PatientBriefSerializer(read_only=True)
    visit_number = serializers.CharField(source="visit.visit_number", read_only=True)
    visit_stage = serializers.CharField(source="visit.stage", read_only=True)

    class Meta:
        model = Discharge
        fields = [
            "id",
            "discharge_number",
            "visit",
            "visit_number",
            "visit_stage",
            "patient",
            "status",
            "reason",
            *SUMMARY_FIELDS,
            "summary_updated_at",
            "billing_validated_at",
            "confirmed_at",
            "created_at",
        ]
        read_only_fields = fields


class DischargeCreateSerializer(serializers.Serializer):
    visit = serializers.PrimaryKeyRelatedField(queryset=Visit.objects.all())
    reason = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")


class DischargeSummarySerializer(serializers.ModelSerializer):
    class Meta:
        model = Discharge
        fields = SUMMARY_FIELDS

    def validate_follow_up_date(self, value):
        if value and value <= timezone.localdate():
            raise serializers.ValidationError("Follow-up date must be in the future.")
        return value


class BillingCheckSerializer(serializers.Serializer):
    check = serializers.CharField()
    passed = serializers.BooleanField()
    message = serializers.CharField()


class BillingValidationSerializer(serializers.Serializer):
    discharge_number = serializers.CharField()
    is_cleared = serializers.BooleanField()
    checks = BillingCheckSerializer(many=True)
