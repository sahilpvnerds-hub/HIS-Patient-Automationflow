from django.urls import path

from apps.qa_dashboard.views import dashboard_page

urlpatterns = [path("", dashboard_page, name="qa-dashboard")]
