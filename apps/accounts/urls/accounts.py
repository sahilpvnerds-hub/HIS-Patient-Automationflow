from rest_framework.routers import SimpleRouter

from apps.accounts.views import DoctorViewSet, UserViewSet

router = SimpleRouter()
router.register("users", UserViewSet, basename="user")
router.register("doctors", DoctorViewSet, basename="doctor")

urlpatterns = router.urls
