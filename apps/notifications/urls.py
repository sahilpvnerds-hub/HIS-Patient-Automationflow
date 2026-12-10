from django.urls import path
from rest_framework.routers import SimpleRouter

from apps.notifications.views import EmailLogViewSet, TestEmailView

router = SimpleRouter()
router.register("email-logs", EmailLogViewSet, basename="email-log")

urlpatterns = [
    path("test-email/", TestEmailView.as_view(), name="notification-test-email"),
    *router.urls,
]
