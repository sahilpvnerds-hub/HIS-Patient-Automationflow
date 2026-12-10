import django_filters
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, viewsets
from rest_framework.decorators import action
from rest_framework.views import APIView

from apps.accounts import roles
from apps.common.permissions import RolePermission
from apps.common.responses import api_response
from apps.patients.selectors import scope_to_user
from apps.workflow.models import ActivityLog, Visit
from apps.workflow.serializers import ActivityLogSerializer, VisitSerializer
from apps.workflow.services import ALLOWED_TRANSITIONS

Role = roles.Role


class VisitFilter(django_filters.FilterSet):
    patient = django_filters.CharFilter(field_name="patient__patient_id", lookup_expr="iexact")

    class Meta:
        model = Visit
        fields = ["stage", "doctor"]


@extend_schema(tags=["Workflow"])
class VisitViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Patient journeys (visits) with their current stage and full timeline."""

    lookup_value_regex = r"\d+"
    serializer_class = VisitSerializer
    permission_classes = [RolePermission]
    role_permissions = {"*": roles.EVERYONE}
    filterset_class = VisitFilter
    search_fields = ["visit_number", "patient__patient_id"]
    ordering_fields = ["created_at", "updated_at"]
    success_messages = {"list": "Visits retrieved successfully"}

    def get_queryset(self):
        queryset = Visit.objects.select_related("patient", "doctor__user", "appointment")
        return scope_to_user(
            queryset,
            self.request.user,
            full_access_roles=frozenset({Role.LAB_TECHNICIAN}),
        )

    @extend_schema(responses=ActivityLogSerializer(many=True))
    @action(detail=True, methods=["get"])
    def timeline(self, request, pk=None):
        visit = self.get_object()
        activities = visit.activities.select_related("patient", "performed_by").order_by(
            "created_at", "id"
        )
        data = {
            "visit": VisitSerializer(visit).data,
            "timeline": ActivityLogSerializer(activities, many=True).data,
        }
        return api_response(data, "Visit timeline retrieved successfully")


class ActivityFilter(django_filters.FilterSet):
    patient = django_filters.CharFilter(field_name="patient__patient_id", lookup_expr="iexact")

    class Meta:
        model = ActivityLog
        fields = ["action", "visit"]


@extend_schema(tags=["Workflow"])
class ActivityLogViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """Patient activity history (audit trail)."""

    serializer_class = ActivityLogSerializer
    permission_classes = [RolePermission]
    role_permissions = {"list": roles.STAFF - {Role.LAB_TECHNICIAN} | {Role.PATIENT}}
    filterset_class = ActivityFilter
    ordering_fields = ["created_at"]
    success_messages = {"list": "Activity history retrieved successfully"}

    def get_queryset(self):
        queryset = ActivityLog.objects.select_related("patient", "visit", "performed_by")
        return scope_to_user(queryset, self.request.user)


@extend_schema(tags=["Workflow"], responses={200: OpenApiTypes.OBJECT})
class StateMachineView(APIView):
    """The allowed patient-journey stage transitions."""

    permission_classes = [RolePermission]
    role_permissions = {"get": roles.EVERYONE}

    def get(self, request):
        data = {
            "stages": [{"value": s.value, "label": s.label} for s in Visit.Stage],
            "transitions": {k: sorted(v) for k, v in ALLOWED_TRANSITIONS.items()},
        }
        return api_response(data, "Workflow state machine")
