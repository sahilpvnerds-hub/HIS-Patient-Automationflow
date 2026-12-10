from django.conf import settings
from django.db import models

from apps.common.models import TimeStampedModel


class Discharge(TimeStampedModel):
    class Status(models.TextChoices):
        REQUESTED = "REQUESTED", "Requested"
        BILLING_CLEARED = "BILLING_CLEARED", "Billing cleared"
        CONFIRMED = "CONFIRMED", "Discharged"

    class Condition(models.TextChoices):
        RECOVERED = "RECOVERED", "Recovered"
        IMPROVED = "IMPROVED", "Improved"
        STABLE = "STABLE", "Stable"
        REFERRED = "REFERRED", "Referred to another facility"
        AGAINST_MEDICAL_ADVICE = "AGAINST_MEDICAL_ADVICE", "Left against medical advice"

    discharge_number = models.CharField(max_length=20, unique=True, editable=False)
    # One discharge per visit prevents duplicate discharge processing at DB level.
    visit = models.OneToOneField(
        "workflow.Visit", on_delete=models.PROTECT, related_name="discharge"
    )
    patient = models.ForeignKey(
        "patients.Patient", on_delete=models.PROTECT, related_name="discharges"
    )
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.REQUESTED, db_index=True
    )
    reason = models.CharField(max_length=255, blank=True)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    final_diagnosis = models.CharField(max_length=500, blank=True)
    treatment_summary = models.TextField(blank=True, max_length=5000)
    medications_on_discharge = models.TextField(blank=True, max_length=2000)
    condition_at_discharge = models.CharField(max_length=24, choices=Condition.choices, blank=True)
    follow_up_instructions = models.TextField(blank=True, max_length=2000)
    follow_up_date = models.DateField(null=True, blank=True)
    summary_updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    summary_updated_at = models.DateTimeField(null=True, blank=True)
    billing_validated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    billing_validated_at = models.DateTimeField(null=True, blank=True)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self) -> str:
        return f"{self.discharge_number} ({self.status})"
