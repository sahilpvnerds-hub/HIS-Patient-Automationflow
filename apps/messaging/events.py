"""Domain events: names (routing keys), payload envelope and the outbox writer.

Every patient-journey change already goes through ``workflow.services.log_activity``; that
function calls :func:`record_activity_event`, so each activity becomes exactly one event in the
same database transaction. Routing keys follow ``<module>.<event>`` so consumers can bind with
topic patterns such as ``appointment.*`` or ``#`` (everything).

Messages carry identifiers (patient id, visit number), not clinical details or contact data:
a consumer that needs more reads the current record from the database. That keeps patient
data out of the broker and avoids acting on stale copies.
"""

from __future__ import annotations

import uuid

from django.utils import timezone

from apps.messaging.models import OutboxEvent

SCHEMA_VERSION = 1

# ActivityLog.Action value -> routing key. tests/unit/test_messaging_events.py fails if a new
# action is added without a routing key, so no event can silently get a made-up name.
ACTIVITY_ROUTING_KEYS: dict[str, str] = {
    "PATIENT_REGISTERED": "patient.registered",
    "PATIENT_UPDATED": "patient.updated",
    "PATIENT_STATUS_CHANGED": "patient.status_changed",
    "APPOINTMENT_BOOKED": "appointment.booked",
    "APPOINTMENT_RESCHEDULED": "appointment.rescheduled",
    "APPOINTMENT_CANCELLED": "appointment.cancelled",
    "CHECKED_IN": "checkin.created",
    "QUEUE_CALLED": "checkin.called",
    "CONSULTATION_STARTED": "consultation.started",
    "CONSULTATION_UPDATED": "consultation.updated",
    "DIAGNOSIS_ADDED": "consultation.diagnosis_added",
    "CLINICAL_NOTE_ADDED": "consultation.note_added",
    "CONSULTATION_COMPLETED": "consultation.completed",
    "PRESCRIPTION_CREATED": "prescription.created",
    "PRESCRIPTION_UPDATED": "prescription.updated",
    "LAB_REQUESTED": "lab.requested",
    "LAB_TESTS_ASSIGNED": "lab.tests_assigned",
    "LAB_STATUS_CHANGED": "lab.status_changed",
    "LAB_RESULTS_UPLOADED": "lab.results_uploaded",
    "LAB_COMPLETED": "lab.completed",
    "INVOICE_GENERATED": "billing.invoice_generated",
    "INVOICE_ITEMS_ADDED": "billing.invoice_items_added",
    "PAYMENT_RECEIVED": "billing.payment_received",
    "DISCHARGE_REQUESTED": "discharge.requested",
    "DISCHARGE_SUMMARY_UPDATED": "discharge.summary_updated",
    "DISCHARGE_BILLING_VALIDATED": "discharge.billing_validated",
    "DISCHARGED": "discharge.completed",
}

# Events that do not come from the patient activity log.
SECURITY_LOGIN_LOCKED = "security.login_locked"
OTHER_ROUTING_KEYS = (SECURITY_LOGIN_LOCKED,)

ALL_ROUTING_KEYS = (*ACTIVITY_ROUTING_KEYS.values(), *OTHER_ROUTING_KEYS)


def routing_key_for(action: str) -> str:
    # The fallback keeps a request working if a mapping is ever missing; the unit test above
    # makes the missing mapping fail CI.
    return ACTIVITY_ROUTING_KEYS.get(action, f"activity.{action.lower()}")


def publish_event(routing_key: str, data: dict) -> OutboxEvent:
    """Store an event in the outbox. Call inside the transaction that makes the change."""
    event_id = uuid.uuid4()
    payload = {
        "schema_version": SCHEMA_VERSION,
        "event_id": str(event_id),
        "event_type": routing_key,
        "occurred_at": timezone.now().isoformat(),
        **data,
    }
    return OutboxEvent.objects.create(event_id=event_id, routing_key=routing_key, payload=payload)


def record_activity_event(activity) -> OutboxEvent:
    """Turn one ActivityLog row into one outbox event (called by ``log_activity``)."""
    visit = activity.visit
    return publish_event(
        routing_key_for(activity.action),
        {
            "source": "activity_log",
            "activity_id": activity.pk,
            "action": activity.action,
            "patient_id": activity.patient.patient_id,
            "visit_number": visit.visit_number if visit is not None else None,
            "actor_id": activity.performed_by_id,
            "from_stage": activity.from_stage,
            "to_stage": activity.to_stage,
            "metadata": activity.metadata,
        },
    )
