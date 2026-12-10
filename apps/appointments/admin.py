from django.contrib import admin

from apps.appointments.models import Appointment


@admin.register(Appointment)
class AppointmentAdmin(admin.ModelAdmin):
    list_display = [
        "appointment_number",
        "patient",
        "doctor",
        "appointment_date",
        "start_time",
        "status",
    ]
    list_filter = ["status", "appointment_date"]
    search_fields = ["appointment_number", "patient__patient_id"]
