import hmac
import tempfile
from pathlib import Path

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.shortcuts import render
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import BasePermission
from rest_framework.views import APIView

from apps.accounts import roles
from apps.accounts.models import User
from apps.common.exceptions import BusinessRuleError
from apps.common.permissions import RolePermission
from apps.common.responses import api_response
from apps.qa_dashboard import services
from apps.qa_dashboard.models import TestCaseRecord, TestRun
from qa.alerts import AlertContext
from qa.junit import parse_coverage, parse_junit
from qa.report import RunSummary, StageResult


class TestCaseRecordSerializer(serializers.ModelSerializer):
    class Meta:
        model = TestCaseRecord
        fields = ["nodeid", "name", "module", "status", "duration_seconds", "message"]


class TestRunSerializer(serializers.ModelSerializer):
    pass_rate = serializers.FloatField(read_only=True)

    class Meta:
        model = TestRun
        fields = [
            "id",
            "source",
            "status",
            "repository",
            "branch",
            "commit_sha",
            "author",
            "workflow_url",
            "event",
            "total",
            "passed",
            "failed",
            "errors",
            "skipped",
            "pass_rate",
            "duration_seconds",
            "coverage_percent",
            "stage_results",
            "created_at",
        ]


class TestRunDetailSerializer(TestRunSerializer):
    cases = TestCaseRecordSerializer(many=True, read_only=True)

    class Meta(TestRunSerializer.Meta):
        fields = [*TestRunSerializer.Meta.fields, "cases"]


class IngestSerializer(serializers.Serializer):
    junit = serializers.ListField(child=serializers.FileField(), allow_empty=False)
    coverage = serializers.FileField(required=False)
    branch = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    commit = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    author = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    run_url = serializers.URLField(required=False, allow_blank=True, default="")
    stages = serializers.ListField(child=serializers.CharField(max_length=120), required=False)


class AdminOrIngestToken(BasePermission):
    """Administrators (JWT) or CI presenting the shared ``X-QA-Token`` secret."""

    def has_permission(self, request, view) -> bool:
        token = request.headers.get("X-QA-Token", "")
        if settings.QA_INGEST_TOKEN and token:
            return hmac.compare_digest(token, settings.QA_INGEST_TOKEN)
        user = request.user
        return bool(user and user.is_authenticated and user.role == User.Role.ADMIN)


@extend_schema(tags=["QA Dashboard"])
class TestRunViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    lookup_value_regex = r"\d+"
    queryset = TestRun.objects.all()
    permission_classes = [RolePermission]
    role_permissions = {"list": roles.ADMIN, "retrieve": roles.ADMIN}
    filterset_fields = ["status", "source", "branch"]
    success_messages = {"list": "Test runs retrieved successfully"}

    def get_serializer_class(self):
        return TestRunDetailSerializer if self.action == "retrieve" else TestRunSerializer

    def get_permissions(self):
        if self.action == "ingest":
            return [AdminOrIngestToken()]
        return super().get_permissions()

    @extend_schema(
        request={"multipart/form-data": IngestSerializer}, responses={201: TestRunSerializer}
    )
    @action(detail=False, methods=["post"], parser_classes=[MultiPartParser])
    def ingest(self, request):
        serializer = IngestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        with tempfile.TemporaryDirectory() as tmp:
            junit_paths = []
            for index, upload in enumerate(data["junit"]):
                if upload.size > 20 * 1024 * 1024:
                    raise BusinessRuleError("JUnit report is too large (max 20 MB).")
                path = Path(tmp) / f"junit-{index}.xml"
                path.write_bytes(upload.read())
                junit_paths.append(path)
            coverage_path = None
            if data.get("coverage"):
                if data["coverage"].size > 20 * 1024 * 1024:
                    raise BusinessRuleError("Coverage report is too large (max 20 MB).")
                coverage_path = Path(tmp) / "coverage.xml"
                coverage_path.write_bytes(data["coverage"].read())
            try:
                report = parse_junit(junit_paths)
                coverage = parse_coverage(coverage_path)
            except Exception as exc:
                raise BusinessRuleError(
                    "Uploaded reports could not be parsed.", errors={"junit": [str(exc)[:200]]}
                ) from exc
        stages = []
        for value in data.get("stages") or []:
            name, _, outcome = value.rpartition("=")
            if name:
                stages.append(StageResult(name, outcome.lower()))
        summary = RunSummary(report=report, coverage=coverage, stages=stages)
        context = AlertContext(
            branch=data["branch"],
            commit=data["commit"],
            author=data["author"],
            run_url=data["run_url"],
        )
        run = services.ingest_summary(summary, context, source=TestRun.Source.API)
        return api_response(
            TestRunSerializer(run).data, "Test results ingested", status.HTTP_201_CREATED
        )


class _QAView(APIView):
    permission_classes = [RolePermission]
    role_permissions = {"get": roles.ADMIN}


@extend_schema(tags=["QA Dashboard"], responses={200: OpenApiTypes.OBJECT})
class QASummaryView(_QAView):
    """Totals, coverage, build status, module results, failures and alert history."""

    def get(self, request):
        return api_response(services.dashboard_summary(), "QA dashboard summary")


@extend_schema(tags=["QA Dashboard"], responses={200: OpenApiTypes.OBJECT})
class ModuleResultsView(_QAView):
    def get(self, request):
        return api_response(
            services.module_results(TestRun.objects.first()), "Module-wise test results"
        )


@extend_schema(tags=["QA Dashboard"], responses={200: OpenApiTypes.OBJECT})
class FailureHistoryView(_QAView):
    def get(self, request):
        return api_response(services.recent_failures(limit=50), "Recent failure history")


@extend_schema(tags=["QA Dashboard"], responses={200: OpenApiTypes.OBJECT})
class AlertHistoryView(_QAView):
    def get(self, request):
        return api_response(services.alert_history(limit=50), "Email alert history")


@extend_schema(tags=["QA Dashboard"], responses={200: OpenApiTypes.OBJECT})
class BuildStatusView(_QAView):
    def get(self, request):
        return api_response(services.github_build_status(), "Latest GitHub build status")


@login_required
def dashboard_page(request):
    """Server-rendered QA dashboard (Django admin session; staff/ADMIN only)."""
    if not (request.user.is_staff or request.user.role == User.Role.ADMIN):
        raise DjangoPermissionDenied
    return render(request, "qa_dashboard/dashboard.html", {"summary": services.dashboard_summary()})
