"""What each background worker does with an event.

A handler receives the decoded event (see ``events.publish_event``). It either returns
normally (the message is acknowledged), raises :class:`PermanentError` (retrying cannot help:
straight to the dead-letter queue) or raises anything else (transient: retried after
MESSAGING_RETRY_DELAY_SECONDS, up to MESSAGING_MAX_ATTEMPTS, then dead-lettered).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.messaging.events import ALL_ROUTING_KEYS, SECURITY_LOGIN_LOCKED
from apps.notifications import services as email
from apps.notifications.models import EmailNotificationLog

EventType = EmailNotificationLog.EventType
EmailStatus = EmailNotificationLog.Status


class PermanentError(Exception):
    """The message can never succeed (unknown patient, malformed data): do not retry."""


class DeliveryError(Exception):
    """E-mail could not be delivered (SMTP down): retry later."""


def _fingerprint(event: dict) -> str:
    return f"event:{event['event_id']}"


def _send_logged(
    event: dict, *, event_type: str, subject: str, text: str, recipients: list[str], skip: str = ""
) -> EmailNotificationLog:
    """Send once per event, keep a log row for every attempt, raise on delivery failure."""
    log = EmailNotificationLog(
        event_type=event_type,
        source="WORKER",
        subject=subject[:255],
        recipients=", ".join(recipients),
        body=text,
        fingerprint=_fingerprint(event),
    )
    if skip or not recipients:
        log.status = EmailStatus.SKIPPED_NOT_CONFIGURED
        log.error_message = skip or "No recipients configured."
        log.save()
        return log
    error = email.deliver_email(subject, text, recipients)
    log.status = EmailStatus.FAILED if error else EmailStatus.SENT
    log.error_message = error or ""
    log.save()
    if error:
        raise DeliveryError(error)
    return log


# --- 1. Patient notifications --------------------------------------------------------------
SIGN_OFF = "\n\nThis is an automated message from {project}. Please do not reply."


def _appointment(visit):
    if visit is None:
        raise PermanentError("Event has no visit; cannot describe the appointment.")
    return visit.appointment


def _booked(patient, visit, event):
    appt = _appointment(visit)
    return (
        f"Appointment confirmed: {appt.appointment_number}",
        f"Dear {patient.first_name},\n\nYour appointment {appt.appointment_number} with "
        f"{visit.doctor.name} is confirmed for {appt.appointment_date:%A %d %B %Y} at "
        f"{appt.start_time:%H:%M}.\nPlease arrive 15 minutes early with your patient id "
        f"{patient.patient_id}.",
    )


def _rescheduled(patient, visit, event):
    appt = _appointment(visit)
    return (
        f"Appointment updated: {appt.appointment_number}",
        f"Dear {patient.first_name},\n\nYour appointment {appt.appointment_number} with "
        f"{visit.doctor.name} is now on {appt.appointment_date:%A %d %B %Y} at "
        f"{appt.start_time:%H:%M}.",
    )


def _cancelled(patient, visit, event):
    appt = _appointment(visit)
    reason = appt.cancellation_reason or "not given"
    return (
        f"Appointment cancelled: {appt.appointment_number}",
        f"Dear {patient.first_name},\n\nYour appointment {appt.appointment_number} on "
        f"{appt.appointment_date:%d %B %Y} at {appt.start_time:%H:%M} has been cancelled "
        f"(reason: {reason}). Please contact reception to book a new time.",
    )


def _lab_completed(patient, visit, event):
    number = visit.visit_number if visit else event.get("visit_number")
    return (
        "Your lab results are ready",
        f"Dear {patient.first_name},\n\nThe lab tests for visit {number} are complete. "
        "Your doctor will review the results with you.",
    )


def _invoice_generated(patient, visit, event):
    meta = event.get("metadata") or {}
    return (
        f"Invoice {meta.get('invoice', '')} generated",
        f"Dear {patient.first_name},\n\nInvoice {meta.get('invoice', '')} for visit "
        f"{event.get('visit_number')} has been generated. Amount: {meta.get('total', '')}.",
    )


def _discharged(patient, visit, event):
    return (
        "Discharge completed",
        f"Dear {patient.first_name},\n\nYour visit {event.get('visit_number')} is complete "
        "and you have been discharged. We wish you a speedy recovery.",
    )


PATIENT_MESSAGES: dict[str, Callable] = {
    "appointment.booked": _booked,
    "appointment.rescheduled": _rescheduled,
    "appointment.cancelled": _cancelled,
    "lab.completed": _lab_completed,
    "billing.invoice_generated": _invoice_generated,
    "discharge.completed": _discharged,
}


def notify_patient(event: dict) -> None:
    builder = PATIENT_MESSAGES.get(event["event_type"])
    if builder is None:
        return  # not an event this consumer e-mails about
    if email.already_sent(_fingerprint(event)):
        return  # redelivered after a successful send: never e-mail twice

    from apps.patients.models import Patient
    from apps.workflow.models import Visit

    patient = Patient.objects.filter(patient_id=event.get("patient_id")).first()
    if patient is None:
        raise PermanentError(f"Unknown patient {event.get('patient_id')!r}.")
    visit = (
        Visit.objects.select_related("appointment", "doctor__user")
        .filter(visit_number=event.get("visit_number"))
        .first()
    )
    subject, text = builder(patient, visit, event)
    _send_logged(
        event,
        event_type=EventType.PATIENT_NOTIFICATION,
        subject=subject,
        text=text + SIGN_OFF.format(project=settings.PROJECT_NAME),
        recipients=[patient.email] if patient.email else [],
        skip="" if patient.email else "Patient has no e-mail address on file.",
    )


# --- 2. Live statistics (Valkey counters) ---------------------------------------------------
LIVE_STATS_TTL = int(timedelta(days=2).total_seconds())


def live_stats_key(day: str, name: str) -> str:
    return f"live-stats:{day}:{name}"


class CacheUnavailable(Exception):
    """Valkey did not take the write: retry the message later instead of losing the count."""


def count_event(event: dict) -> None:
    occurred = parse_datetime(str(event.get("occurred_at", ""))) or timezone.now()
    day = timezone.localdate(occurred).isoformat()
    for name in (event["event_type"], "total"):
        key = live_stats_key(day, name)
        cache.add(key, 0, LIVE_STATS_TTL)
        # After add(0) a real increment is >= 1; the resilient backend returns 0 when Valkey is
        # down (it never raises), so 0 means "not counted" -> transient error -> retry queue.
        if not cache.incr(key):
            raise CacheUnavailable("Valkey unavailable; event will be counted on retry")


def live_stats(day: str) -> dict:
    names = [*ALL_ROUTING_KEYS, "total"]
    found = cache.get_many([live_stats_key(day, name) for name in names])
    counts = {name: found.get(live_stats_key(day, name), 0) for name in names}
    total = counts.pop("total")
    return {"date": day, "total": total, "by_event": {k: v for k, v in counts.items() if v}}


# --- 3. Security alerts (FRD AUD-09) --------------------------------------------------------
def alert_security_team(event: dict) -> None:
    if event["event_type"] != SECURITY_LOGIN_LOCKED:
        return
    if email.already_sent(_fingerprint(event)):
        return
    text = (
        "An account was locked after repeated failed sign-in attempts (FRD LOG-05).\n\n"
        f"Login identifier: {event.get('username')}\n"
        f"Failed attempts:  {event.get('failed_attempts')}\n"
        f"Locked for:       {event.get('lockout_minutes')} minutes\n"
        f"Client address:   {event.get('client_ip') or 'unknown'}\n"
        f"Time:             {event.get('occurred_at')}\n\n"
        "No password, token or secret is included in this alert (FRD LOG-09)."
    )
    _send_logged(
        event,
        event_type=EventType.SECURITY_ALERT,
        subject=(
            f"[HIS SECURITY] Account locked after {event.get('failed_attempts')} "
            "failed sign-in attempts"
        ),
        text=text,
        recipients=list(settings.ALERT_EMAIL_TO),
    )
