"""Invalidate cached doctor availability whenever its inputs change (any code path, admin too)."""

from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from apps.accounts.models import DoctorLeave, DoctorProfile, DoctorSchedule, User
from apps.appointments.cache import invalidate_doctor
from apps.appointments.models import Appointment


@receiver([post_save, post_delete], sender=Appointment)
@receiver([post_save, post_delete], sender=DoctorLeave)
@receiver([post_save, post_delete], sender=DoctorSchedule)
def _slot_inputs_changed(sender, instance, **kwargs):
    invalidate_doctor(instance.doctor_id)


@receiver([post_save, post_delete], sender=DoctorProfile)
def _doctor_changed(sender, instance, **kwargs):
    invalidate_doctor(instance.pk)


@receiver(post_save, sender=User)
def _doctor_user_changed(sender, instance, **kwargs):
    # A deactivated doctor account stops accepting appointments.
    if instance.role == User.Role.DOCTOR:
        for doctor_id in DoctorProfile.objects.filter(user_id=instance.pk).values_list(
            "pk", flat=True
        ):
            invalidate_doctor(doctor_id)
