from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.common.models import TimeStampedModel


class Medicine(TimeStampedModel):
    class Form(models.TextChoices):
        TABLET = "TABLET", "Tablet"
        CAPSULE = "CAPSULE", "Capsule"
        SYRUP = "SYRUP", "Syrup"
        INJECTION = "INJECTION", "Injection"
        OINTMENT = "OINTMENT", "Ointment"
        DROPS = "DROPS", "Drops"
        INHALER = "INHALER", "Inhaler"

    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=150)
    generic_name = models.CharField(max_length=150, blank=True)
    form = models.CharField(max_length=12, choices=Form.choices)
    strength = models.CharField(max_length=50, blank=True)
    manufacturer = models.CharField(max_length=150, blank=True)
    unit_price = models.DecimalField(
        max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0.00"))]
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["name", "form", "strength"], name="unique_medicine")
        ]

    def __str__(self) -> str:
        return f"{self.name} {self.strength}".strip()


class Prescription(TimeStampedModel):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        CANCELLED = "CANCELLED", "Cancelled"

    prescription_number = models.CharField(max_length=20, unique=True, editable=False)
    consultation = models.ForeignKey(
        "consultations.Consultation", on_delete=models.PROTECT, related_name="prescriptions"
    )
    patient = models.ForeignKey(
        "patients.Patient", on_delete=models.PROTECT, related_name="prescriptions"
    )
    doctor = models.ForeignKey(
        "accounts.DoctorProfile", on_delete=models.PROTECT, related_name="prescriptions"
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    notes = models.TextField(blank=True, max_length=2000)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )

    class Meta:
        ordering = ["-id"]

    def __str__(self) -> str:
        return self.prescription_number


class PrescriptionItem(models.Model):
    class Frequency(models.TextChoices):
        OD = "OD", "Once daily"
        BD = "BD", "Twice daily"
        TID = "TID", "Three times daily"
        QID = "QID", "Four times daily"
        HS = "HS", "At bedtime"
        SOS = "SOS", "When required"
        STAT = "STAT", "Immediately (once)"
        WEEKLY = "WEEKLY", "Weekly"

    class Route(models.TextChoices):
        ORAL = "ORAL", "Oral"
        IV = "IV", "Intravenous"
        IM = "IM", "Intramuscular"
        SC = "SC", "Subcutaneous"
        TOPICAL = "TOPICAL", "Topical"
        INHALATION = "INHALATION", "Inhalation"
        OTHER = "OTHER", "Other"

    prescription = models.ForeignKey(Prescription, on_delete=models.CASCADE, related_name="items")
    medicine = models.ForeignKey(Medicine, on_delete=models.PROTECT, related_name="+")
    dosage = models.CharField(max_length=50)
    frequency = models.CharField(max_length=8, choices=Frequency.choices)
    route = models.CharField(max_length=12, choices=Route.choices, default=Route.ORAL)
    duration_days = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(365)]
    )
    quantity = models.PositiveIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(1000)]
    )
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    instructions = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["prescription", "medicine"], name="unique_medicine_per_prescription"
            )
        ]

    def __str__(self) -> str:
        return f"{self.medicine} x{self.quantity}"
