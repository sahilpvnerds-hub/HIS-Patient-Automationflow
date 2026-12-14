from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from apps.accounts.authentication import forget_user
from apps.accounts.models import User


@receiver([post_save, post_delete], sender=User)
def _user_changed(sender, instance, **kwargs):
    # Role change, deactivation or deletion takes effect on the very next request.
    forget_user(instance.pk)
