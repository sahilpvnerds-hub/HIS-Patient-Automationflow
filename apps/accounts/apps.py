from django.apps import AppConfig


class AccountsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.accounts"
    label = "accounts"
    verbose_name = "Accounts & Doctors"

    def ready(self):
        from apps.accounts import schema, signals  # noqa: F401  (auth cache, OpenAPI scheme)
