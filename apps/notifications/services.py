import logging
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.utils import timezone

from apps.notifications.models import EmailNotificationLog
from qa.alerts import Alert, AlertContext

logger = logging.getLogger("his.notifications")
Status = EmailNotificationLog.Status


def _deliver(subject: str, text: str, html: str, recipients: list[str]) -> str | None:
    """Send the email; return an error message or ``None`` on success."""
    message = EmailMultiAlternatives(
        subject=subject, body=text, from_email=settings.DEFAULT_FROM_EMAIL, to=recipients
    )
    if html:
        message.attach_alternative(html, "text/html")
    try:
        message.send(fail_silently=False)
    except Exception as exc:  # SMTP/network errors are recorded, never swallowed silently
        logger.exception("Alert email delivery failed")
        return str(exc)[:2000] or exc.__class__.__name__
    return None


def deliver_email(subject: str, text: str, recipients: list[str], html: str = "") -> str | None:
    """Public entry point used by the messaging workers (patient / security e-mails)."""
    return _deliver(subject, text, html, recipients)


def already_sent(fingerprint: str) -> bool:
    return EmailNotificationLog.objects.filter(fingerprint=fingerprint, status=Status.SENT).exists()


def is_duplicate(fingerprint: str) -> bool:
    window = timezone.now() - timedelta(hours=settings.ALERT_DEDUP_WINDOW_HOURS)
    return EmailNotificationLog.objects.filter(
        fingerprint=fingerprint, status=Status.SENT, created_at__gte=window
    ).exists()


def send_qa_alert(
    alert: Alert,
    *,
    context: AlertContext,
    recipients: list[str] | None = None,
    force: bool = False,
) -> EmailNotificationLog:
    recipients = list(recipients or settings.ALERT_EMAIL_TO)
    event = (
        EmailNotificationLog.EventType.TEST_FAILURE
        if alert.status == "FAILED"
        else EmailNotificationLog.EventType.TEST_SUCCESS
    )
    log = EmailNotificationLog(
        event_type=event,
        source=context.source,
        subject=alert.subject,
        recipients=", ".join(recipients),
        body=alert.text,
        fingerprint=alert.fingerprint,
        branch=context.branch,
        commit_sha=context.commit,
        run_url=context.run_url,
        failed_modules=alert.failed_modules,
    )
    if not recipients:
        log.status = Status.SKIPPED_NOT_CONFIGURED
        log.error_message = "ALERT_EMAIL_TO is not configured."
    elif alert.status == "FAILED" and not force and is_duplicate(alert.fingerprint):
        log.status = Status.SKIPPED_DUPLICATE
        log.error_message = "Same failure was already alerted within the de-duplication window."
    else:
        error = _deliver(alert.subject, alert.text, alert.html, recipients)
        log.status = Status.FAILED if error else Status.SENT
        log.error_message = error or ""
    log.save()
    logger.info("Alert email %s: %s", log.status, alert.subject)
    return log


def send_test_email(recipients: list[str] | None = None) -> EmailNotificationLog:
    recipients = list(recipients or settings.ALERT_EMAIL_TO)
    subject = "[HIS QA] SMTP configuration test"
    text = (
        "This is a test message from the HIS Patient Flow QA notification system.\n"
        f"Sent at {timezone.now():%Y-%m-%d %H:%M:%S %Z} via {settings.EMAIL_HOST}:"
        f"{settings.EMAIL_PORT}.\nIf you received it, alert emails are configured correctly."
    )
    log = EmailNotificationLog(
        event_type=EmailNotificationLog.EventType.TEST_EMAIL,
        source="APP",
        subject=subject,
        recipients=", ".join(recipients),
        body=text,
    )
    if not recipients:
        log.status = Status.SKIPPED_NOT_CONFIGURED
        log.error_message = "No recipients configured."
    else:
        error = _deliver(subject, text, "", recipients)
        log.status = Status.FAILED if error else Status.SENT
        log.error_message = error or ""
    log.save()
    return log
