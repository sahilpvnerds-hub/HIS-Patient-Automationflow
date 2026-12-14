from django.db import models


class EmailNotificationLog(models.Model):
    """Every alert email attempt (sent, failed or suppressed) is stored for auditing."""

    class Status(models.TextChoices):
        SENT = "SENT", "Sent"
        FAILED = "FAILED", "Failed"
        SKIPPED_DUPLICATE = "SKIPPED_DUPLICATE", "Skipped (duplicate)"
        SKIPPED_NOT_CONFIGURED = "SKIPPED_NOT_CONFIGURED", "Skipped (not configured)"

    class EventType(models.TextChoices):
        TEST_FAILURE = "TEST_FAILURE", "Automated test failure"
        TEST_SUCCESS = "TEST_SUCCESS", "Automated test success"
        TEST_EMAIL = "TEST_EMAIL", "SMTP configuration test"
        SYSTEM = "SYSTEM", "System notification"
        PATIENT_NOTIFICATION = "PATIENT_NOTIFICATION", "Patient notification (worker)"
        SECURITY_ALERT = "SECURITY_ALERT", "Security alert (worker)"

    event_type = models.CharField(max_length=20, choices=EventType.choices)
    source = models.CharField(max_length=10, default="LOCAL")  # LOCAL / CI / APP / WORKER
    subject = models.CharField(max_length=255)
    recipients = models.TextField()
    body = models.TextField()
    status = models.CharField(max_length=24, choices=Status.choices, db_index=True)
    fingerprint = models.CharField(max_length=64, blank=True, db_index=True)
    error_message = models.TextField(blank=True)
    branch = models.CharField(max_length=255, blank=True)
    commit_sha = models.CharField(max_length=64, blank=True)
    run_url = models.URLField(max_length=500, blank=True)
    failed_modules = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        return f"{self.status} {self.subject}"
