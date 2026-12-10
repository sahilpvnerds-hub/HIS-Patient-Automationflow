from rest_framework import serializers

from apps.accounts.models import DoctorProfile
from apps.accounts.serializers import DoctorBriefSerializer
from apps.appointments.models import Appointment
from apps.checkins.models import CheckIn
from apps.checkins.services import queue_position
from apps.patients.serializers import PatientBriefSerializer


class CheckInSerializer(serializers.ModelSerializer):
    patient = PatientBriefSerializer(read_only=True)
    doctor = DoctorBriefSerializer(read_only=True)
    appointment_number = serializers.CharField(
        source="appointment.appointment_number", read_only=True
    )
    visit_number = serializers.CharField(source="visit.visit_number", read_only=True)
    visit_stage = serializers.CharField(source="visit.stage", read_only=True)
    patients_ahead = serializers.SerializerMethodField()

    class Meta:
        model = CheckIn
        fields = [
            "id",
            "token_number",
            "queue_number",
            "queue_date",
            "status",
            "patients_ahead",
            "patient",
            "doctor",
            "appointment",
            "appointment_number",
            "visit",
            "visit_number",
            "visit_stage",
            "checked_in_at",
            "called_at",
            "completed_at",
        ]
        read_only_fields = fields

    def get_patients_ahead(self, obj) -> int:
        return queue_position(obj)


class CheckInCreateSerializer(serializers.Serializer):
    appointment = serializers.PrimaryKeyRelatedField(
        queryset=Appointment.objects.select_related("patient", "doctor")
    )


class TokenSerializer(serializers.Serializer):
    token_number = serializers.CharField()
    queue_number = serializers.IntegerField()
    queue_date = serializers.DateField()
    patient_id = serializers.CharField()
    patient_name = serializers.CharField()
    doctor = serializers.CharField()
    status = serializers.CharField()
    patients_ahead = serializers.IntegerField()


class CallNextSerializer(serializers.Serializer):
    doctor = serializers.PrimaryKeyRelatedField(queryset=DoctorProfile.objects.all())
