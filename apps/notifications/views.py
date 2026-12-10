from drf_spectacular.utils import extend_schema
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.views import APIView

from apps.accounts import roles
from apps.common.permissions import RolePermission
from apps.common.responses import api_response
from apps.notifications import services
from apps.notifications.models import EmailNotificationLog


class EmailNotificationLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = EmailNotificationLog
        fields = [
            "id",
            "event_type",
            "source",
            "subject",
            "recipients",
            "status",
            "fingerprint",
            "error_message",
            "branch",
            "commit_sha",
            "run_url",
            "failed_modules",
            "created_at",
        ]
        read_only_fields = fields


class TestEmailSerializer(serializers.Serializer):
    to = serializers.ListField(child=serializers.EmailField(), required=False, max_length=10)


@extend_schema(tags=["Notifications"])
class EmailLogViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Email alert history."""

    lookup_value_regex = r"\d+"
    queryset = EmailNotificationLog.objects.all()
    serializer_class = EmailNotificationLogSerializer
    permission_classes = [RolePermission]
    role_permissions = {"*": roles.ADMIN}
    filterset_fields = ["status", "event_type", "source", "branch"]
    search_fields = ["subject", "fingerprint"]
    success_messages = {"list": "Email notification history retrieved successfully"}


@extend_schema(
    tags=["Notifications"], request=TestEmailSerializer, responses=EmailNotificationLogSerializer
)
class TestEmailView(APIView):
    """Send a test email to verify the SMTP configuration."""

    permission_classes = [RolePermission]
    role_permissions = {"post": roles.ADMIN}

    def post(self, request):
        serializer = TestEmailSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        log = services.send_test_email(serializer.validated_data.get("to"))
        data = EmailNotificationLogSerializer(log).data
        if log.status == EmailNotificationLog.Status.SENT:
            return api_response(data, "Test email sent successfully")
        return api_response(
            data, f"Test email was not sent ({log.status})", status.HTTP_502_BAD_GATEWAY
        )
