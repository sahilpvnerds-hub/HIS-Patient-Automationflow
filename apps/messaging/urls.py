from django.urls import path
from rest_framework.routers import SimpleRouter

from apps.messaging.views import LiveStatsView, MessagingStatusView, OutboxEventViewSet

router = SimpleRouter()
router.register("outbox", OutboxEventViewSet, basename="outbox-event")

urlpatterns = [
    path("status/", MessagingStatusView.as_view(), name="messaging-status"),
    path("live-stats/", LiveStatsView.as_view(), name="messaging-live-stats"),
    *router.urls,
]
