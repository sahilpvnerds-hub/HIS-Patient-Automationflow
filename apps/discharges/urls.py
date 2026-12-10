from rest_framework.routers import SimpleRouter

from apps.discharges.views import DischargeViewSet

router = SimpleRouter()
router.register("", DischargeViewSet, basename="discharge")

urlpatterns = router.urls
