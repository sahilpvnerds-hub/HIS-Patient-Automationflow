"""Factories producing SAMPLE / FAKE data only - never real patient information."""

from datetime import date, time
from decimal import Decimal

import factory
from factory.django import DjangoModelFactory

from apps.accounts.models import DoctorProfile, DoctorSchedule, User
from apps.common.sequences import next_number
from apps.laboratory.models import LabTest
from apps.patients.models import Patient
from apps.prescriptions.models import Medicine

TEST_PASSWORD = "Sample-Pass-2030!"  # fake credential used only inside the test database

FAKE_FIRST_NAMES = ["Asha", "Ravi", "Meera", "John", "Lina", "Omar", "Priya", "Kenji", "Sara"]
FAKE_LAST_NAMES = ["Testwell", "Samplekar", "Demoson", "Fakeworth", "Mockley", "Placeholder"]


class UserFactory(DjangoModelFactory):
    class Meta:
        model = User

    username = factory.Sequence(lambda n: f"user{n}")
    first_name = factory.Iterator(FAKE_FIRST_NAMES)
    last_name = factory.Iterator(FAKE_LAST_NAMES)
    email = factory.LazyAttribute(lambda o: f"{o.username}@example.test")
    role = User.Role.RECEPTIONIST

    @classmethod
    def _create(cls, model_class, *args, **kwargs):
        password = kwargs.pop("password", TEST_PASSWORD)
        user = model_class(*args, **kwargs)
        user.set_password(password)
        user.save()
        return user


def create_doctor(
    *,
    fee: Decimal = Decimal("500.00"),
    weekdays=range(0, 6),
    start: time = time(9, 0),
    end: time = time(17, 0),
    slot_minutes: int = 15,
    **user_kwargs,
) -> DoctorProfile:
    user = UserFactory(role=User.Role.DOCTOR, **user_kwargs)
    doctor = DoctorProfile.objects.create(
        user=user,
        doctor_code=next_number("DOC", start=101),
        specialization="General Medicine",
        department="Outpatient",
        license_number=f"LIC-{user.pk:05d}",
        consultation_fee=fee,
    )
    for weekday in weekdays:
        DoctorSchedule.objects.create(
            doctor=doctor,
            weekday=weekday,
            start_time=start,
            end_time=end,
            slot_minutes=slot_minutes,
        )
    return doctor


class PatientFactory(DjangoModelFactory):
    class Meta:
        model = Patient

    patient_id = factory.LazyFunction(lambda: next_number("PAT"))
    first_name = factory.Iterator(FAKE_FIRST_NAMES)
    last_name = factory.Sequence(lambda n: f"{FAKE_LAST_NAMES[n % len(FAKE_LAST_NAMES)]}")
    date_of_birth = factory.Sequence(lambda n: date(1980 + n % 30, 1 + n % 12, 1 + n % 28))
    gender = Patient.Gender.FEMALE
    mobile = factory.Sequence(lambda n: f"9000{n:06d}")
    email = factory.LazyAttribute(lambda o: f"{o.first_name.lower()}.{o.mobile}@example.test")
    address = "1 Sample Street, Testville"
    blood_group = Patient.BloodGroup.O_POS


class MedicineFactory(DjangoModelFactory):
    class Meta:
        model = Medicine

    code = factory.Sequence(lambda n: f"MED{n:04d}")
    name = factory.Sequence(lambda n: f"Samplemol {n}")
    generic_name = "Paracetamol"
    form = Medicine.Form.TABLET
    strength = "500 mg"
    unit_price = Decimal("2.50")


class LabTestFactory(DjangoModelFactory):
    class Meta:
        model = LabTest

    code = factory.Sequence(lambda n: f"LT{n:04d}")
    name = factory.Sequence(lambda n: f"Sample Panel {n}")
    category = LabTest.Category.HEMATOLOGY
    sample_type = LabTest.SampleType.BLOOD
    price = Decimal("300.00")
    unit = "g/dL"
    reference_range = "12-16"
