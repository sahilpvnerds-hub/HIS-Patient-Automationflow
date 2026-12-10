from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.common.models import TimeStampedModel


class CheckIn(TimeStampedModel):
    class Status(models.TextChoices):
        WAITING = "WAITING", "Waiting"
        IN_PROGRESS = "IN_PROGRESS", "In progress"
        COMPLETED = "COMPLETED", "Completed"

    # One-to-one with the appointment: a second check-in for the same appointment is
    # impossible at the database level.
    appointment = models.OneToOneField(
        "appointments.Appointment", on_delete=models.PROTECT, related_name="checkin"
    )
    visit = models.OneToOneField("workflow.Visit", on_delete=models.PROTECT, related_name="checkin")
    patient = models.ForeignKey(
        "patients.Patient", on_delete=models.PROTECT, related_name="checkins"
    )
    doctor = models.ForeignKey(
        "accounts.DoctorProfile", on_delete=models.PROTECT, related_name="checkins"
    )
    queue_date = models.DateField(db_index=True)
    queue_number = models.PositiveIntegerField()
    token_number = models.CharField(max_length=40, unique=True)
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.WAITING, db_index=True
    )
    checked_in_at = models.DateTimeField(default=timezone.now)
    called_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    checked_in_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        ordering = ["queue_date", "queue_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["doctor", "queue_date", "queue_number"], name="unique_queue_number"
            )
        ]

    def __str__(self) -> str:
        return f"{self.token_number} ({self.status})"
