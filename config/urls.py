from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularRedocView, SpectacularSwaggerView

from apps.common.views import health_check

api_v1 = [
    path("auth/", include("apps.accounts.urls.auth")),
    path("accounts/", include("apps.accounts.urls.accounts")),
    path("patients/", include("apps.patients.urls")),
    path("appointments/", include("apps.appointments.urls")),
    path("checkins/", include("apps.checkins.urls")),
    path("consultations/", include("apps.consultations.urls")),
    path("prescriptions/", include("apps.prescriptions.urls")),
    path("laboratory/", include("apps.laboratory.urls")),
    path("billing/", include("apps.billing.urls")),
    path("discharges/", include("apps.discharges.urls")),
    path("workflow/", include("apps.workflow.urls")),
    path("notifications/", include("apps.notifications.urls")),
    path("messaging/", include("apps.messaging.urls")),
    path("qa/", include("apps.qa_dashboard.urls.api")),
]

urlpatterns = [
    path("admin/", admin.site.urls),
    path("health/", health_check, name="health"),
    path("api/v1/", include(api_v1)),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui"),
    path("api/redoc/", SpectacularRedocView.as_view(url_name="schema"), name="redoc"),
    path("qa/", include("apps.qa_dashboard.urls.web")),
]

handler404 = "apps.common.views.not_found"
handler500 = "apps.common.views.server_error"

if settings.DEBUG:
    from django.conf.urls.static import static

    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
