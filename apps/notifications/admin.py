from django.contrib import admin

from apps.notifications.models import EmailNotificationLog


@admin.register(EmailNotificationLog)
class EmailNotificationLogAdmin(admin.ModelAdmin):
    list_display = ["created_at", "event_type", "status", "subject", "branch"]
    list_filter = ["status", "event_type", "source"]
    search_fields = ["subject", "fingerprint"]
