from rest_framework.routers import SimpleRouter

from apps.laboratory.views import LabRequestViewSet, LabTestViewSet

router = SimpleRouter()
router.register("tests", LabTestViewSet, basename="lab-test")
router.register("requests", LabRequestViewSet, basename="lab-request")

urlpatterns = router.urls
