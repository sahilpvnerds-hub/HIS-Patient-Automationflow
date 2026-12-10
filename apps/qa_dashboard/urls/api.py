from django.urls import path
from rest_framework.routers import SimpleRouter

from apps.qa_dashboard.views import (
    AlertHistoryView,
    BuildStatusView,
    FailureHistoryView,
    ModuleResultsView,
    QASummaryView,
    TestRunViewSet,
)

router = SimpleRouter()
router.register("runs", TestRunViewSet, basename="qa-run")

urlpatterns = [
    path("summary/", QASummaryView.as_view(), name="qa-summary"),
    path("modules/", ModuleResultsView.as_view(), name="qa-modules"),
    path("failures/", FailureHistoryView.as_view(), name="qa-failures"),
    path("alerts/", AlertHistoryView.as_view(), name="qa-alerts"),
    path("build-status/", BuildStatusView.as_view(), name="qa-build-status"),
    *router.urls,
]
