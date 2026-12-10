from rest_framework.routers import SimpleRouter

from apps.checkins.views import CheckInViewSet

router = SimpleRouter()
router.register("", CheckInViewSet, basename="checkin")

urlpatterns = router.urls
