from rest_framework.routers import SimpleRouter

from apps.appointments.views import AppointmentViewSet

router = SimpleRouter()
router.register("", AppointmentViewSet, basename="appointment")

urlpatterns = router.urls
