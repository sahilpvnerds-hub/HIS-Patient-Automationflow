from rest_framework import serializers

from apps.accounts.serializers import DoctorBriefSerializer
from apps.common.validators import UppercaseCodeMixin
from apps.consultations.models import Consultation
from apps.patients.serializers import PatientBriefSerializer
from apps.prescriptions.models import Medicine, Prescription, PrescriptionItem


class MedicineSerializer(UppercaseCodeMixin, serializers.ModelSerializer):
    class Meta:
        model = Medicine
        fields = [
            "id",
            "code",
            "name",
            "generic_name",
            "form",
            "strength",
            "manufacturer",
            "unit_price",
            "is_active",
        ]
        read_only_fields = ["id"]


class PrescriptionItemSerializer(serializers.ModelSerializer):
    medicine_name = serializers.CharField(source="medicine.__str__", read_only=True)
    line_total = serializers.SerializerMethodField()

    class Meta:
        model = PrescriptionItem
        fields = [
            "id",
            "medicine",
            "medicine_name",
            "dosage",
            "frequency",
            "route",
            "duration_days",
            "quantity",
            "unit_price",
            "line_total",
            "instructions",
        ]
        read_only_fields = ["id", "unit_price", "medicine_name", "line_total"]

    def get_line_total(self, obj) -> str:
        return str(obj.unit_price * obj.quantity)


class PrescriptionItemInputSerializer(serializers.ModelSerializer):
    medicine = serializers.PrimaryKeyRelatedField(queryset=Medicine.objects.all())

    class Meta:
        model = PrescriptionItem
        fields = [
            "medicine",
            "dosage",
            "frequency",
            "route",
            "duration_days",
            "quantity",
            "instructions",
        ]

    def validate_dosage(self, value: str) -> str:
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Dosage is required.")
        return value


class PrescriptionSerializer(serializers.ModelSerializer):
    patient = PatientBriefSerializer(read_only=True)
    doctor = DoctorBriefSerializer(read_only=True)
    consultation_number = serializers.CharField(
        source="consultation.consultation_number", read_only=True
    )
    items = PrescriptionItemSerializer(many=True, read_only=True)

    class Meta:
        model = Prescription
        fields = [
            "id",
            "prescription_number",
            "consultation",
            "consultation_number",
            "patient",
            "doctor",
            "status",
            "notes",
            "items",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class PrescriptionCreateSerializer(serializers.Serializer):
    consultation = serializers.PrimaryKeyRelatedField(
        queryset=Consultation.objects.select_related("visit", "doctor", "patient")
    )
    notes = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")
    items = PrescriptionItemInputSerializer(many=True, allow_empty=False)


class PrescriptionUpdateSerializer(serializers.Serializer):
    notes = serializers.CharField(max_length=2000, required=False, allow_blank=True)
    items = PrescriptionItemInputSerializer(many=True, required=False, allow_empty=False)

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError("Provide notes and/or items to update.")
        return attrs
