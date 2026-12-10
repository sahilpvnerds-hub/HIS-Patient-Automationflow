from rest_framework import serializers

from apps.accounts.models import DoctorProfile
from apps.accounts.serializers import DoctorBriefSerializer
from apps.appointments.models import Appointment
from apps.patients.models import Patient
from apps.patients.serializers import PatientBriefSerializer


class AppointmentSerializer(serializers.ModelSerializer):
    patient = PatientBriefSerializer(read_only=True)
    doctor = DoctorBriefSerializer(read_only=True)
    visit_id = serializers.IntegerField(source="visit.id", read_only=True, default=None)
    visit_number = serializers.CharField(source="visit.visit_number", read_only=True, default=None)
    visit_stage = serializers.CharField(source="visit.stage", read_only=True, default=None)

    class Meta:
        model = Appointment
        fields = [
            "id",
            "appointment_number",
            "patient",
            "doctor",
            "appointment_date",
            "start_time",
            "end_time",
            "appointment_type",
            "reason",
            "status",
            "cancellation_reason",
            "cancelled_at",
            "visit_id",
            "visit_number",
            "visit_stage",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class AppointmentCreateSerializer(serializers.Serializer):
    patient = serializers.SlugRelatedField(slug_field="patient_id", queryset=Patient.objects.all())
    doctor = serializers.PrimaryKeyRelatedField(
        queryset=DoctorProfile.objects.select_related("user")
    )
    appointment_date = serializers.DateField()
    start_time = serializers.TimeField(input_formats=["%H:%M", "%H:%M:%S"])
    appointment_type = serializers.ChoiceField(
        choices=Appointment.Type.choices, default=Appointment.Type.NEW
    )
    reason = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")


class AppointmentUpdateSerializer(serializers.Serializer):
    appointment_date = serializers.DateField(required=False)
    start_time = serializers.TimeField(required=False, input_formats=["%H:%M", "%H:%M:%S"])
    reason = serializers.CharField(max_length=255, required=False, allow_blank=True)

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError("Provide at least one field to update.")
        return attrs


class AppointmentCancelSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=255)


class AvailabilityQuerySerializer(serializers.Serializer):
    doctor = serializers.PrimaryKeyRelatedField(
        queryset=DoctorProfile.objects.select_related("user")
    )
    date = serializers.DateField()


class AvailabilitySlotSerializer(serializers.Serializer):
    start_time = serializers.CharField()
    end_time = serializers.CharField()
    is_available = serializers.BooleanField()


class AvailabilitySerializer(serializers.Serializer):
    doctor_id = serializers.IntegerField()
    doctor = serializers.CharField()
    date = serializers.DateField()
    is_available = serializers.BooleanField()
    reason = serializers.CharField()
    total_slots = serializers.IntegerField()
    available_slots = serializers.IntegerField()
    slots = AvailabilitySlotSerializer(many=True)
