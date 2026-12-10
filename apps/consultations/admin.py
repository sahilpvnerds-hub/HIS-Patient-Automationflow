from django.contrib import admin

from apps.consultations.models import ClinicalNote, Consultation, Diagnosis


class DiagnosisInline(admin.TabularInline):
    model = Diagnosis
    extra = 0


@admin.register(Consultation)
class ConsultationAdmin(admin.ModelAdmin):
    list_display = ["consultation_number", "patient", "doctor", "status", "started_at"]
    list_filter = ["status"]
    inlines = [DiagnosisInline]


admin.site.register(ClinicalNote)
