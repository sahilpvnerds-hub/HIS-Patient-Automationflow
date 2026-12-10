"""Role-scoped querysets.

These guarantee that a user can only *see* the patients (and patient-owned records)
they are entitled to. Out-of-scope rows simply do not exist for that user, so the
API answers 404 instead of leaking the existence of other patients' data.
"""

from django.db.models import QuerySet

from apps.accounts.models import User
from apps.accounts.roles import UNRESTRICTED_PATIENT_ACCESS
from apps.patients.models import Patient

Role = User.Role


def doctor_patient_ids(user: User):
    from apps.appointments.models import Appointment

    doctor = getattr(user, "doctor_profile", None)
    if doctor is None:
        return None
    return Appointment.objects.filter(doctor=doctor).values("patient_id")


def scope_to_user(
    queryset: QuerySet,
    user: User,
    *,
    patient_path: str = "patient",
    full_access_roles: frozenset = frozenset(),
) -> QuerySet:
    """Filter ``queryset`` to the rows whose patient ``user`` may access.

    ``patient_path`` is the ORM path from the queryset model to ``Patient``
    (``""`` when the queryset *is* the Patient queryset).
    """
    role = getattr(user, "role", None)
    if role in UNRESTRICTED_PATIENT_ACCESS or role in full_access_roles:
        return queryset
    prefix = f"{patient_path}__" if patient_path else ""
    if role == Role.DOCTOR:
        patient_ids = doctor_patient_ids(user)
        if patient_ids is None:
            return queryset.none()
        return queryset.filter(**{f"{prefix}pk__in": patient_ids})
    if role == Role.PATIENT:
        return queryset.filter(**{f"{prefix}user": user})
    return queryset.none()


def visible_patients(user: User) -> QuerySet:
    return scope_to_user(Patient.objects.all(), user, patient_path="")


def get_visible_patient(user: User, patient_id: str) -> Patient:
    from django.shortcuts import get_object_or_404

    return get_object_or_404(visible_patients(user), patient_id=patient_id)
