from django.contrib import admin

from apps.prescriptions.models import Medicine, Prescription, PrescriptionItem


@admin.register(Medicine)
class MedicineAdmin(admin.ModelAdmin):
    list_display = ["code", "name", "form", "strength", "unit_price", "is_active"]
    search_fields = ["code", "name", "generic_name"]


class PrescriptionItemInline(admin.TabularInline):
    model = PrescriptionItem
    extra = 0


@admin.register(Prescription)
class PrescriptionAdmin(admin.ModelAdmin):
    list_display = ["prescription_number", "patient", "doctor", "status", "created_at"]
    inlines = [PrescriptionItemInline]
