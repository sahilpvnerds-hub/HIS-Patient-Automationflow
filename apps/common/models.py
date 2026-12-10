from django.db import models


class TimeStampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Sequence(models.Model):
    """Named counters used to generate human readable numbers (PAT-1001, APT-1001 ...).

    Rows are locked with SELECT ... FOR UPDATE so concurrent requests never receive the
    same number.
    """

    name = models.CharField(max_length=120, unique=True)
    last_value = models.PositiveBigIntegerField(default=0)

    class Meta:
        db_table = "common_sequence"

    def __str__(self) -> str:
        return f"{self.name}={self.last_value}"
