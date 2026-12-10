from django.urls import path
from rest_framework.routers import SimpleRouter

from apps.workflow.views import ActivityLogViewSet, StateMachineView, VisitViewSet

router = SimpleRouter()
router.register("visits", VisitViewSet, basename="visit")
router.register("activities", ActivityLogViewSet, basename="activity")

urlpatterns = [
    path("state-machine/", StateMachineView.as_view(), name="workflow-state-machine"),
    *router.urls,
]
