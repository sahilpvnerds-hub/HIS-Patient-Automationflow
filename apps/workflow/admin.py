from django.contrib import admin

from apps.workflow.models import ActivityLog, Visit


@admin.register(Visit)
class VisitAdmin(admin.ModelAdmin):
    list_display = ["visit_number", "patient", "doctor", "stage", "created_at"]
    list_filter = ["stage"]


@admin.register(ActivityLog)
class ActivityLogAdmin(admin.ModelAdmin):
    list_display = ["created_at", "patient", "action", "from_stage", "to_stage"]
    list_filter = ["action"]

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
