from rest_framework.routers import SimpleRouter

from apps.patients.views import PatientViewSet

router = SimpleRouter()
router.register("", PatientViewSet, basename="patient")

urlpatterns = router.urls
