import uuid

from django.db import models
from django.db.models import Q
from django.utils import timezone


class OutboxEvent(models.Model):
    """Transactional outbox: a domain event saved in the SAME transaction as its cause.

    Booking an appointment writes the appointment, the visit, the activity log row and this
    event in one PostgreSQL transaction. If the booking rolls back, the event never existed;
    if it commits, the event is guaranteed to reach RabbitMQ eventually (the relay retries
    with back-off), even if RabbitMQ was down at booking time.
    """

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PUBLISHED = "PUBLISHED", "Published"

    event_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    routing_key = models.CharField(max_length=100, db_index=True)
    payload = models.JSONField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    attempts = models.PositiveIntegerField(default=0)
    next_attempt_at = models.DateTimeField(default=timezone.now)
    last_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["id"]
        indexes = [
            models.Index(
                fields=["next_attempt_at", "id"],
                condition=Q(status="PENDING"),
                name="outbox_pending_due_idx",
            )
        ]

    def __str__(self) -> str:
        return f"{self.routing_key} {self.event_id} ({self.status})"


class ProcessedMessage(models.Model):
    """Inbox: which consumer already handled which event.

    RabbitMQ delivers at least once (a worker can crash after doing the work but before the
    ack, and the outbox relay can publish twice). Recording every handled event makes a
    redelivery a no-op instead of a second e-mail.
    """

    consumer = models.CharField(max_length=50)
    event_id = models.UUIDField()
    routing_key = models.CharField(max_length=100)
    processed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-processed_at", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["consumer", "event_id"], name="unique_consumer_event")
        ]

    def __str__(self) -> str:
        return f"{self.consumer}:{self.event_id}"
