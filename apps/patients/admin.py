from django.contrib import admin

from apps.patients.models import Patient


@admin.register(Patient)
class PatientAdmin(admin.ModelAdmin):
    list_display = ["patient_id", "first_name", "last_name", "gender", "mobile", "status"]
    list_filter = ["status", "gender", "blood_group"]
    search_fields = ["patient_id", "first_name", "last_name", "mobile"]
    readonly_fields = ["patient_id", "registration_date"]
