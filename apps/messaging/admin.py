from django.contrib import admin

from apps.messaging.models import OutboxEvent, ProcessedMessage


class ReadOnlyAdmin(admin.ModelAdmin):
    """Events are written by the application only; the admin is for inspection."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(OutboxEvent)
class OutboxEventAdmin(ReadOnlyAdmin):
    list_display = ["id", "routing_key", "status", "attempts", "created_at", "published_at"]
    list_filter = ["status", "routing_key"]
    search_fields = ["event_id", "routing_key"]


@admin.register(ProcessedMessage)
class ProcessedMessageAdmin(ReadOnlyAdmin):
    list_display = ["processed_at", "consumer", "routing_key", "event_id"]
    list_filter = ["consumer", "routing_key"]
    search_fields = ["event_id"]
