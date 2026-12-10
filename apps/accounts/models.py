from decimal import Decimal

from django.contrib.auth.models import AbstractUser, UserManager
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import F, Q

from apps.common.models import TimeStampedModel


class HISUserManager(UserManager):
    def create_superuser(self, username, email=None, password=None, **extra_fields):
        extra_fields.setdefault("role", User.Role.ADMIN)
        return super().create_superuser(username, email, password, **extra_fields)


class User(AbstractUser):
    class Role(models.TextChoices):
        ADMIN = "ADMIN", "Administrator"
        RECEPTIONIST = "RECEPTIONIST", "Receptionist"
        DOCTOR = "DOCTOR", "Doctor"
        NURSE = "NURSE", "Nurse"
        LAB_TECHNICIAN = "LAB_TECHNICIAN", "Lab Technician"
        BILLING_CLERK = "BILLING_CLERK", "Billing Clerk"
        PATIENT = "PATIENT", "Patient"

    role = models.CharField(max_length=20, choices=Role.choices, default=Role.RECEPTIONIST)
    phone = models.CharField(max_length=20, blank=True)

    objects = HISUserManager()

    class Meta:
        ordering = ["id"]

    @property
    def full_name(self) -> str:
        return self.get_full_name() or self.username

    def __str__(self) -> str:
        return f"{self.username} ({self.role})"


class DoctorProfile(TimeStampedModel):
    user = models.OneToOneField(User, on_delete=models.PROTECT, related_name="doctor_profile")
    doctor_code = models.CharField(max_length=20, unique=True, editable=False)
    specialization = models.CharField(max_length=100)
    department = models.CharField(max_length=100)
    license_number = models.CharField(max_length=50, unique=True)
    qualification = models.CharField(max_length=150, blank=True)
    consultation_fee = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("0.00"), validators=[MinValueValidator(0)]
    )
    is_accepting_appointments = models.BooleanField(default=True)

    class Meta:
        ordering = ["id"]

    @property
    def is_active(self) -> bool:
        return self.user.is_active and self.is_accepting_appointments

    @property
    def name(self) -> str:
        return f"Dr. {self.user.full_name}"

    def __str__(self) -> str:
        return f"{self.doctor_code} {self.name}"


class DoctorSchedule(TimeStampedModel):
    class Weekday(models.IntegerChoices):
        MONDAY = 0, "Monday"
        TUESDAY = 1, "Tuesday"
        WEDNESDAY = 2, "Wednesday"
        THURSDAY = 3, "Thursday"
        FRIDAY = 4, "Friday"
        SATURDAY = 5, "Saturday"
        SUNDAY = 6, "Sunday"

    doctor = models.ForeignKey(DoctorProfile, on_delete=models.CASCADE, related_name="schedules")
    weekday = models.PositiveSmallIntegerField(choices=Weekday.choices)
    start_time = models.TimeField()
    end_time = models.TimeField()
    slot_minutes = models.PositiveSmallIntegerField(
        default=15, validators=[MinValueValidator(5), MaxValueValidator(120)]
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["doctor_id", "weekday"]
        constraints = [
            models.UniqueConstraint(fields=["doctor", "weekday"], name="unique_doctor_weekday"),
            models.CheckConstraint(
                condition=Q(end_time__gt=F("start_time")), name="schedule_end_after_start"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.doctor} {self.get_weekday_display()} {self.start_time}-{self.end_time}"


class DoctorLeave(TimeStampedModel):
    doctor = models.ForeignKey(DoctorProfile, on_delete=models.CASCADE, related_name="leaves")
    date = models.DateField()
    reason = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["date"]
        constraints = [
            models.UniqueConstraint(fields=["doctor", "date"], name="unique_doctor_leave_date")
        ]

    def __str__(self) -> str:
        return f"{self.doctor} leave {self.date}"
