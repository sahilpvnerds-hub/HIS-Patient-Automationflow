from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models

from apps.common.models import TimeStampedModel

ICD10_VALIDATOR = RegexValidator(
    r"^[A-TV-Z][0-9][0-9AB](\.[0-9A-TV-Z]{1,4})?$", "Enter a valid ICD-10 code (e.g. J06.9)."
)
BP_VALIDATOR = RegexValidator(r"^\d{2,3}/\d{2,3}$", "Blood pressure must look like 120/80.")


class Consultation(TimeStampedModel):
    class Status(models.TextChoices):
        IN_PROGRESS = "IN_PROGRESS", "In progress"
        COMPLETED = "COMPLETED", "Completed"

    consultation_number = models.CharField(max_length=20, unique=True, editable=False)
    visit = models.OneToOneField(
        "workflow.Visit", on_delete=models.PROTECT, related_name="consultation"
    )
    patient = models.ForeignKey(
        "patients.Patient", on_delete=models.PROTECT, related_name="consultations"
    )
    doctor = models.ForeignKey(
        "accounts.DoctorProfile", on_delete=models.PROTECT, related_name="consultations"
    )
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.IN_PROGRESS, db_index=True
    )
    chief_complaint = models.CharField(max_length=500)
    history_of_present_illness = models.TextField(blank=True)
    examination_findings = models.TextField(blank=True)
    blood_pressure = models.CharField(max_length=7, blank=True, validators=[BP_VALIDATOR])
    pulse_rate = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(20), MaxValueValidator(250)]
    )
    temperature_c = models.DecimalField(
        max_digits=4,
        decimal_places=1,
        null=True,
        blank=True,
        validators=[MinValueValidator(30), MaxValueValidator(45)],
    )
    respiratory_rate = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(5), MaxValueValidator(60)]
    )
    spo2 = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(50), MaxValueValidator(100)]
    )
    weight_kg = models.DecimalField(
        max_digits=5,
        decimal_places=1,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.5")), MaxValueValidator(400)],
    )
    height_cm = models.DecimalField(
        max_digits=5,
        decimal_places=1,
        null=True,
        blank=True,
        validators=[MinValueValidator(20), MaxValueValidator(250)],
    )
    advice = models.TextField(blank=True)
    follow_up_date = models.DateField(null=True, blank=True)
    started_at = models.DateTimeField()
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self) -> str:
        return f"{self.consultation_number} ({self.status})"


class Diagnosis(TimeStampedModel):
    class Type(models.TextChoices):
        PROVISIONAL = "PROVISIONAL", "Provisional"
        FINAL = "FINAL", "Final"

    consultation = models.ForeignKey(
        Consultation, on_delete=models.CASCADE, related_name="diagnoses"
    )
    code = models.CharField(max_length=10, blank=True, validators=[ICD10_VALIDATOR])
    description = models.CharField(max_length=255)
    diagnosis_type = models.CharField(max_length=12, choices=Type.choices, default=Type.FINAL)
    is_primary = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )

    class Meta:
        ordering = ["-is_primary", "id"]
        verbose_name_plural = "diagnoses"

    def __str__(self) -> str:
        return f"{self.code} {self.description}".strip()


class ClinicalNote(models.Model):
    """Append-only clinical notes (never updated or deleted, to preserve history)."""

    class Type(models.TextChoices):
        GENERAL = "GENERAL", "General"
        OBSERVATION = "OBSERVATION", "Observation"
        PROGRESS = "PROGRESS", "Progress"
        PLAN = "PLAN", "Plan"
        ADDENDUM = "ADDENDUM", "Addendum"

    consultation = models.ForeignKey(
        Consultation, on_delete=models.CASCADE, related_name="clinical_notes"
    )
    note_type = models.CharField(max_length=12, choices=Type.choices, default=Type.GENERAL)
    content = models.TextField(max_length=5000)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]

    def __str__(self) -> str:
        return f"{self.note_type} note on {self.consultation_id}"
