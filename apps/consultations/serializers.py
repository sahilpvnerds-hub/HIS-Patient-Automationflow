from django.utils import timezone
from rest_framework import serializers

from apps.accounts.serializers import DoctorBriefSerializer
from apps.common.validators import UppercaseCodeMixin
from apps.consultations.models import ClinicalNote, Consultation, Diagnosis
from apps.patients.serializers import PatientBriefSerializer
from apps.workflow.models import Visit

CLINICAL_FIELDS = [
    "chief_complaint",
    "history_of_present_illness",
    "examination_findings",
    "blood_pressure",
    "pulse_rate",
    "temperature_c",
    "respiratory_rate",
    "spo2",
    "weight_kg",
    "height_cm",
    "advice",
    "follow_up_date",
]


class DiagnosisSerializer(UppercaseCodeMixin, serializers.ModelSerializer):
    class Meta:
        model = Diagnosis
        fields = ["id", "code", "description", "diagnosis_type", "is_primary", "created_at"]
        read_only_fields = ["id", "created_at"]


class ClinicalNoteSerializer(serializers.ModelSerializer):
    author = serializers.CharField(source="author.full_name", read_only=True, default=None)

    class Meta:
        model = ClinicalNote
        fields = ["id", "note_type", "content", "author", "created_at"]
        read_only_fields = ["id", "author", "created_at"]

    def validate_content(self, value: str) -> str:
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Note content cannot be empty.")
        return value


class ConsultationSerializer(serializers.ModelSerializer):
    patient = PatientBriefSerializer(read_only=True)
    doctor = DoctorBriefSerializer(read_only=True)
    visit_number = serializers.CharField(source="visit.visit_number", read_only=True)
    visit_stage = serializers.CharField(source="visit.stage", read_only=True)
    diagnoses = DiagnosisSerializer(many=True, read_only=True)
    clinical_notes = ClinicalNoteSerializer(many=True, read_only=True)

    class Meta:
        model = Consultation
        fields = [
            "id",
            "consultation_number",
            "visit",
            "visit_number",
            "visit_stage",
            "patient",
            "doctor",
            "status",
            *CLINICAL_FIELDS,
            "diagnoses",
            "clinical_notes",
            "started_at",
            "completed_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class ConsultationWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Consultation
        fields = CLINICAL_FIELDS

    def validate_follow_up_date(self, value):
        if value and value <= timezone.localdate():
            raise serializers.ValidationError("Follow-up date must be in the future.")
        return value


class ConsultationCreateSerializer(ConsultationWriteSerializer):
    visit = serializers.PrimaryKeyRelatedField(queryset=Visit.objects.all())

    class Meta(ConsultationWriteSerializer.Meta):
        fields = ["visit", *CLINICAL_FIELDS]
