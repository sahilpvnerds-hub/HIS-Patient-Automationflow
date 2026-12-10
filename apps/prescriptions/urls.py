from rest_framework.routers import SimpleRouter

from apps.prescriptions.views import MedicineViewSet, PrescriptionViewSet

router = SimpleRouter()
router.register("medicines", MedicineViewSet, basename="medicine")
router.register("", PrescriptionViewSet, basename="prescription")

urlpatterns = router.urls
