from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models

from apps.common.models import TimeStampedModel


class LabTest(TimeStampedModel):
    class Category(models.TextChoices):
        HEMATOLOGY = "HEMATOLOGY", "Hematology"
        BIOCHEMISTRY = "BIOCHEMISTRY", "Biochemistry"
        MICROBIOLOGY = "MICROBIOLOGY", "Microbiology"
        PATHOLOGY = "PATHOLOGY", "Pathology"
        IMMUNOLOGY = "IMMUNOLOGY", "Immunology"
        RADIOLOGY = "RADIOLOGY", "Radiology"
        OTHER = "OTHER", "Other"

    class SampleType(models.TextChoices):
        BLOOD = "BLOOD", "Blood"
        URINE = "URINE", "Urine"
        STOOL = "STOOL", "Stool"
        SWAB = "SWAB", "Swab"
        SPUTUM = "SPUTUM", "Sputum"
        NONE = "NONE", "No sample (imaging)"

    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=150)
    category = models.CharField(max_length=14, choices=Category.choices)
    sample_type = models.CharField(max_length=8, choices=SampleType.choices)
    price = models.DecimalField(
        max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0.00"))]
    )
    unit = models.CharField(max_length=30, blank=True)
    reference_range = models.CharField(max_length=100, blank=True)
    turnaround_hours = models.PositiveSmallIntegerField(default=24)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return f"{self.code} {self.name}"


class LabRequest(TimeStampedModel):
    class Status(models.TextChoices):
        REQUESTED = "REQUESTED", "Requested"
        SAMPLE_COLLECTED = "SAMPLE_COLLECTED", "Sample collected"
        PROCESSING = "PROCESSING", "Processing"
        COMPLETED = "COMPLETED", "Completed"
        REPORT_AVAILABLE = "REPORT_AVAILABLE", "Report available"
        CANCELLED = "CANCELLED", "Cancelled"

    class Priority(models.TextChoices):
        ROUTINE = "ROUTINE", "Routine"
        URGENT = "URGENT", "Urgent"
        STAT = "STAT", "STAT"

    request_number = models.CharField(max_length=20, unique=True, editable=False)
    consultation = models.ForeignKey(
        "consultations.Consultation", on_delete=models.PROTECT, related_name="lab_requests"
    )
    visit = models.ForeignKey(
        "workflow.Visit", on_delete=models.PROTECT, related_name="lab_requests"
    )
    patient = models.ForeignKey(
        "patients.Patient", on_delete=models.PROTECT, related_name="lab_requests"
    )
    requested_by = models.ForeignKey(
        "accounts.DoctorProfile", on_delete=models.PROTECT, related_name="lab_requests"
    )
    priority = models.CharField(max_length=8, choices=Priority.choices, default=Priority.ROUTINE)
    clinical_notes = models.TextField(blank=True, max_length=2000)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.REQUESTED, db_index=True
    )
    sample_collected_at = models.DateTimeField(null=True, blank=True)
    processing_started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    report_available_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    remarks = models.CharField(max_length=255, blank=True)
    report_file = models.FileField(upload_to="lab_reports/%Y/%m/", blank=True)
    status_updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        ordering = ["-id"]

    def __str__(self) -> str:
        return f"{self.request_number} ({self.status})"


class LabRequestItem(models.Model):
    lab_request = models.ForeignKey(LabRequest, on_delete=models.CASCADE, related_name="items")
    lab_test = models.ForeignKey(LabTest, on_delete=models.PROTECT, related_name="+")
    price = models.DecimalField(max_digits=10, decimal_places=2)
    result_value = models.CharField(max_length=255, blank=True)
    result_unit = models.CharField(max_length=30, blank=True)
    reference_range = models.CharField(max_length=100, blank=True)
    is_abnormal = models.BooleanField(null=True, blank=True)
    remarks = models.CharField(max_length=255, blank=True)
    result_entered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    result_entered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["lab_request", "lab_test"], name="unique_test_per_lab_request"
            )
        ]

    def __str__(self) -> str:
        return f"{self.lab_request_id}:{self.lab_test.code}"

    @property
    def has_result(self) -> bool:
        return bool(self.result_value)
