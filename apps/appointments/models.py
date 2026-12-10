from django.conf import settings
from django.db import models
from django.db.models import F, Q

from apps.common.models import TimeStampedModel

INACTIVE_STATUSES = ("CANCELLED", "NO_SHOW")


class Appointment(TimeStampedModel):
    class Status(models.TextChoices):
        SCHEDULED = "SCHEDULED", "Scheduled"
        CHECKED_IN = "CHECKED_IN", "Checked in"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"
        NO_SHOW = "NO_SHOW", "No show"

    class Type(models.TextChoices):
        NEW = "NEW", "New consultation"
        FOLLOW_UP = "FOLLOW_UP", "Follow-up"

    appointment_number = models.CharField(max_length=20, unique=True, editable=False)
    patient = models.ForeignKey(
        "patients.Patient", on_delete=models.PROTECT, related_name="appointments"
    )
    doctor = models.ForeignKey(
        "accounts.DoctorProfile", on_delete=models.PROTECT, related_name="appointments"
    )
    appointment_date = models.DateField(db_index=True)
    start_time = models.TimeField()
    end_time = models.TimeField()
    appointment_type = models.CharField(max_length=12, choices=Type.choices, default=Type.NEW)
    reason = models.CharField(max_length=255, blank=True)
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.SCHEDULED, db_index=True
    )
    cancellation_reason = models.CharField(max_length=255, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    booked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        ordering = ["-appointment_date", "-start_time"]
        constraints = [
            # Database-level guarantee against double booking, even under concurrency.
            models.UniqueConstraint(
                fields=["doctor", "appointment_date", "start_time"],
                condition=~Q(status__in=INACTIVE_STATUSES),
                name="unique_active_doctor_slot",
            ),
            models.UniqueConstraint(
                fields=["patient", "appointment_date", "start_time"],
                condition=~Q(status__in=INACTIVE_STATUSES),
                name="unique_active_patient_slot",
            ),
            models.CheckConstraint(
                condition=Q(end_time__gt=F("start_time")), name="appointment_end_after_start"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.appointment_number} {self.appointment_date} {self.start_time}"
