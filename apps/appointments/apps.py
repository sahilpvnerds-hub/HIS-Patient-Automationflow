from django.apps import AppConfig


class AppointmentsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.appointments"
    label = "appointments"
    verbose_name = "Appointment Management"

    def ready(self):
        from apps.appointments import signals  # noqa: F401  (connects cache invalidation)
