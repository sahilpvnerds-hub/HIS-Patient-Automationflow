from rest_framework import serializers

from apps.accounts.serializers import DoctorBriefSerializer
from apps.patients.serializers import PatientBriefSerializer
from apps.workflow.models import ActivityLog, Visit
from apps.workflow.services import ALLOWED_TRANSITIONS


class ActivityLogSerializer(serializers.ModelSerializer):
    patient_id = serializers.CharField(source="patient.patient_id", read_only=True)
    visit_number = serializers.CharField(source="visit.visit_number", read_only=True, default=None)
    performed_by = serializers.CharField(
        source="performed_by.full_name", read_only=True, default=None
    )

    class Meta:
        model = ActivityLog
        fields = [
            "id",
            "patient_id",
            "visit_number",
            "action",
            "message",
            "from_stage",
            "to_stage",
            "performed_by",
            "metadata",
            "created_at",
        ]
        read_only_fields = fields


class VisitSerializer(serializers.ModelSerializer):
    patient = PatientBriefSerializer(read_only=True)
    doctor = DoctorBriefSerializer(read_only=True)
    appointment_number = serializers.CharField(
        source="appointment.appointment_number", read_only=True
    )
    allowed_next_stages = serializers.SerializerMethodField()

    class Meta:
        model = Visit
        fields = [
            "id",
            "visit_number",
            "patient",
            "doctor",
            "appointment",
            "appointment_number",
            "stage",
            "allowed_next_stages",
            "created_at",
            "updated_at",
            "closed_at",
        ]
        read_only_fields = fields

    def get_allowed_next_stages(self, obj) -> list[str]:
        return sorted(ALLOWED_TRANSITIONS.get(obj.stage, []))
