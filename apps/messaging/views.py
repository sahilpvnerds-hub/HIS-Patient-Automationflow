from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, serializers, viewsets
from rest_framework.views import APIView

from apps.accounts import roles
from apps.common.permissions import RolePermission
from apps.common.responses import api_response
from apps.messaging.handlers import live_stats
from apps.messaging.models import OutboxEvent
from apps.messaging.status import full_status


class OutboxEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = OutboxEvent
        fields = [
            "id",
            "event_id",
            "routing_key",
            "status",
            "attempts",
            "next_attempt_at",
            "last_error",
            "created_at",
            "published_at",
            "payload",
        ]
        read_only_fields = fields


class LiveStatsQuerySerializer(serializers.Serializer):
    date = serializers.DateField(required=False)


class LiveStatsSerializer(serializers.Serializer):
    date = serializers.DateField()
    total = serializers.IntegerField()
    by_event = serializers.DictField(child=serializers.IntegerField())


@extend_schema(tags=["Messaging"])
class OutboxEventViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Domain events waiting for / already sent to RabbitMQ (transactional outbox)."""

    lookup_value_regex = r"\d+"
    queryset = OutboxEvent.objects.order_by("-id")
    serializer_class = OutboxEventSerializer
    permission_classes = [RolePermission]
    role_permissions = {"*": roles.ADMIN}
    filterset_fields = ["status", "routing_key"]
    search_fields = ["routing_key"]
    success_messages = {"list": "Outbox events retrieved successfully"}


@extend_schema(tags=["Messaging"], responses=OpenApiTypes.OBJECT)
class MessagingStatusView(APIView):
    """Outbox backlog, RabbitMQ queue depths (main / retry / dead) and Valkey cache health."""

    permission_classes = [RolePermission]
    role_permissions = {"get": roles.ADMIN}

    def get(self, request):
        return api_response(full_status(), "Messaging status retrieved successfully")


@extend_schema(
    tags=["Messaging"],
    parameters=[OpenApiParameter("date", OpenApiTypes.DATE, description="Default: today")],
    responses=LiveStatsSerializer,
)
class LiveStatsView(APIView):
    """Events per type today, counted by the live_stats worker in Valkey."""

    permission_classes = [RolePermission]
    role_permissions = {"get": roles.STAFF}

    def get(self, request):
        query = LiveStatsQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        day = query.validated_data.get("date") or timezone.localdate()
        return api_response(live_stats(day.isoformat()), "Live event statistics")
