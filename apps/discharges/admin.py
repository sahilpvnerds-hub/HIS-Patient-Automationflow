from django.contrib import admin

from apps.discharges.models import Discharge


@admin.register(Discharge)
class DischargeAdmin(admin.ModelAdmin):
    list_display = ["discharge_number", "patient", "status", "confirmed_at"]
    list_filter = ["status"]
