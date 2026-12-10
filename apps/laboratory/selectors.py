from apps.laboratory.models import LabRequest

CLOSED_STATUSES = (LabRequest.Status.REPORT_AVAILABLE, LabRequest.Status.CANCELLED)


def open_lab_requests(visit):
    return LabRequest.objects.filter(visit=visit).exclude(status__in=CLOSED_STATUSES)


def has_open_lab_requests(visit) -> bool:
    return open_lab_requests(visit).exists()
