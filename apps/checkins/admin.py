from django.contrib import admin

from apps.checkins.models import CheckIn


@admin.register(CheckIn)
class CheckInAdmin(admin.ModelAdmin):
    list_display = ["token_number", "patient", "doctor", "queue_date", "status"]
    list_filter = ["status", "queue_date"]
