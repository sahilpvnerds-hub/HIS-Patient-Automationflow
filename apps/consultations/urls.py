from rest_framework.routers import SimpleRouter

from apps.consultations.views import ConsultationViewSet, DoctorListViewSet

router = SimpleRouter()
router.register("doctors", DoctorListViewSet, basename="consultation-doctor")
router.register("", ConsultationViewSet, basename="consultation")

urlpatterns = router.urls
