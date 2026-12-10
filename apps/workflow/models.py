from django.conf import settings
from django.db import models

from apps.common.models import TimeStampedModel


class Visit(TimeStampedModel):
    """One patient journey (encounter), from appointment booking to discharge."""

    class Stage(models.TextChoices):
        SCHEDULED = "SCHEDULED", "Appointment scheduled"
        CHECKED_IN = "CHECKED_IN", "Checked in / waiting"
        IN_CONSULTATION = "IN_CONSULTATION", "In consultation"
        CONSULTATION_COMPLETED = "CONSULTATION_COMPLETED", "Consultation completed"
        LAB_PENDING = "LAB_PENDING", "Lab tests pending"
        LAB_COMPLETED = "LAB_COMPLETED", "Lab tests completed"
        BILLED = "BILLED", "Invoice generated"
        PAID = "PAID", "Invoice paid"
        DISCHARGED = "DISCHARGED", "Discharged"
        CANCELLED = "CANCELLED", "Cancelled"

    visit_number = models.CharField(max_length=20, unique=True, editable=False)
    patient = models.ForeignKey("patients.Patient", on_delete=models.PROTECT, related_name="visits")
    appointment = models.OneToOneField(
        "appointments.Appointment", on_delete=models.PROTECT, related_name="visit"
    )
    doctor = models.ForeignKey(
        "accounts.DoctorProfile", on_delete=models.PROTECT, related_name="visits"
    )
    stage = models.CharField(
        max_length=30, choices=Stage.choices, default=Stage.SCHEDULED, db_index=True
    )
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self) -> str:
        return f"{self.visit_number} ({self.stage})"


class ActivityLog(models.Model):
    """Immutable audit trail of everything that happened to a patient."""

    class Action(models.TextChoices):
        PATIENT_REGISTERED = "PATIENT_REGISTERED"
        PATIENT_UPDATED = "PATIENT_UPDATED"
        PATIENT_STATUS_CHANGED = "PATIENT_STATUS_CHANGED"
        APPOINTMENT_BOOKED = "APPOINTMENT_BOOKED"
        APPOINTMENT_RESCHEDULED = "APPOINTMENT_RESCHEDULED"
        APPOINTMENT_CANCELLED = "APPOINTMENT_CANCELLED"
        CHECKED_IN = "CHECKED_IN"
        QUEUE_CALLED = "QUEUE_CALLED"
        CONSULTATION_STARTED = "CONSULTATION_STARTED"
        CONSULTATION_UPDATED = "CONSULTATION_UPDATED"
        DIAGNOSIS_ADDED = "DIAGNOSIS_ADDED"
        CLINICAL_NOTE_ADDED = "CLINICAL_NOTE_ADDED"
        CONSULTATION_COMPLETED = "CONSULTATION_COMPLETED"
        PRESCRIPTION_CREATED = "PRESCRIPTION_CREATED"
        PRESCRIPTION_UPDATED = "PRESCRIPTION_UPDATED"
        LAB_REQUESTED = "LAB_REQUESTED"
        LAB_TESTS_ASSIGNED = "LAB_TESTS_ASSIGNED"
        LAB_STATUS_CHANGED = "LAB_STATUS_CHANGED"
        LAB_RESULTS_UPLOADED = "LAB_RESULTS_UPLOADED"
        LAB_COMPLETED = "LAB_COMPLETED"
        INVOICE_GENERATED = "INVOICE_GENERATED"
        INVOICE_ITEMS_ADDED = "INVOICE_ITEMS_ADDED"
        PAYMENT_RECEIVED = "PAYMENT_RECEIVED"
        DISCHARGE_REQUESTED = "DISCHARGE_REQUESTED"
        DISCHARGE_SUMMARY_UPDATED = "DISCHARGE_SUMMARY_UPDATED"
        DISCHARGE_BILLING_VALIDATED = "DISCHARGE_BILLING_VALIDATED"
        DISCHARGED = "DISCHARGED"

    patient = models.ForeignKey(
        "patients.Patient", on_delete=models.PROTECT, related_name="activities"
    )
    visit = models.ForeignKey(
        Visit, on_delete=models.PROTECT, null=True, blank=True, related_name="activities"
    )
    action = models.CharField(max_length=40, choices=Action.choices, db_index=True)
    message = models.CharField(max_length=255)
    from_stage = models.CharField(max_length=30, blank=True)
    to_stage = models.CharField(max_length=30, blank=True)
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        return f"{self.action} {self.patient_id}"
