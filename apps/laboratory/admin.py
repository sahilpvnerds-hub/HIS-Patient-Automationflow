from django.contrib import admin

from apps.laboratory.models import LabRequest, LabRequestItem, LabTest


@admin.register(LabTest)
class LabTestAdmin(admin.ModelAdmin):
    list_display = ["code", "name", "category", "price", "is_active"]
    search_fields = ["code", "name"]


class LabRequestItemInline(admin.TabularInline):
    model = LabRequestItem
    extra = 0


@admin.register(LabRequest)
class LabRequestAdmin(admin.ModelAdmin):
    list_display = ["request_number", "patient", "status", "priority", "created_at"]
    list_filter = ["status", "priority"]
    inlines = [LabRequestItemInline]
