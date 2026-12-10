"""Seed a fresh database with clearly fictitious demo data (no real patient information).

Passwords are never hard-coded: pass --password, set DEMO_USER_PASSWORD, or let the command
generate a random one, which is printed once.
"""

import os
import secrets
from datetime import date, time
from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.models import User
from apps.accounts.services import create_doctor, create_user
from apps.laboratory.models import LabTest
from apps.patients.models import Patient
from apps.patients.services import register_patient
from apps.prescriptions.models import Medicine

STAFF = [
    ("demo.admin", "Ada", "Admin", User.Role.ADMIN),
    ("demo.reception", "Rita", "Desk", User.Role.RECEPTIONIST),
    ("demo.nurse", "Noor", "Care", User.Role.NURSE),
    ("demo.lab", "Leo", "Bench", User.Role.LAB_TECHNICIAN),
    ("demo.billing", "Bina", "Ledger", User.Role.BILLING_CLERK),
]
DOCTORS = [
    ("demo.dr.mehta", "Arun", "Samplemehta", "General Medicine", "LIC-DEMO-0001", "500.00"),
    ("demo.dr.rao", "Kavya", "Samplerao", "Paediatrics", "LIC-DEMO-0002", "650.00"),
]
PATIENTS = [
    ("Aarav", "Testkumar", date(1988, 4, 12), "MALE", "9000000001", "O+"),
    ("Diya", "Testsharma", date(1995, 9, 3), "FEMALE", "9000000002", "A+"),
    ("Kabir", "Testsingh", date(1972, 1, 28), "MALE", "9000000003", "B+"),
    ("Meera", "Testnair", date(2016, 6, 15), "FEMALE", "9000000004", "AB-"),
    ("Sam", "Testdoe", date(1960, 11, 30), "OTHER", "9000000005", ""),
]
MEDICINES = [
    ("MED-PCM500", "Paracetamol 500", "Paracetamol", "TABLET", "500 mg", "2.50"),
    ("MED-AMX250", "Amoxicillin 250", "Amoxicillin", "CAPSULE", "250 mg", "6.00"),
    ("MED-CTZ10", "Cetirizine 10", "Cetirizine", "TABLET", "10 mg", "1.75"),
    ("MED-ORS", "ORS Sachet", "Oral rehydration salts", "SYRUP", "21 g", "18.00"),
]
LAB_TESTS = [
    ("CBC", "Complete Blood Count", "HEMATOLOGY", "BLOOD", "350.00", "", ""),
    ("HB", "Haemoglobin", "HEMATOLOGY", "BLOOD", "150.00", "g/dL", "12-16"),
    ("FBS", "Fasting Blood Sugar", "BIOCHEMISTRY", "BLOOD", "120.00", "mg/dL", "70-100"),
    ("URINE-RE", "Urine Routine", "PATHOLOGY", "URINE", "200.00", "", ""),
    ("CXR", "Chest X-Ray", "RADIOLOGY", "NONE", "600.00", "", ""),
]
WEEKDAY_SCHEDULE = [
    {"weekday": d, "start_time": time(9, 0), "end_time": time(17, 0), "slot_minutes": 15}
    for d in range(0, 6)
]


class Command(BaseCommand):
    help = "Create fictitious demo users, doctors, patients and catalogue data (idempotent)."

    def add_arguments(self, parser):
        parser.add_argument("--password", help="Password for all demo accounts.")
        parser.add_argument(
            "--force", action="store_true", help="Allow seeding when DEBUG is off (not advised)."
        )

    def handle(self, *args, **options):
        if not settings.DEBUG and not options["force"]:
            raise CommandError("Refusing to seed demo accounts with DEBUG off; use --force.")
        password = options["password"] or os.environ.get("DEMO_USER_PASSWORD")
        generated = password is None
        if generated:
            password = secrets.token_urlsafe(12)

        with transaction.atomic():
            created = self._seed(password)

        self.stdout.write(self.style.SUCCESS(f"Demo data ready ({created} new records)."))
        if created and generated:
            self.stdout.write(f"Generated password for all new demo accounts: {password}")
            self.stdout.write("It is not stored anywhere - note it now.")
        self.stdout.write(
            "Accounts: " + ", ".join(u[0] for u in STAFF + DOCTORS) + ", demo.patient"
        )

    def _seed(self, password: str) -> int:
        created = 0
        for code, name, generic, form, strength, price in MEDICINES:
            _, new = Medicine.objects.get_or_create(
                code=code,
                defaults={
                    "name": name,
                    "generic_name": generic,
                    "form": form,
                    "strength": strength,
                    "unit_price": Decimal(price),
                },
            )
            created += new
        for code, name, category, sample, price, unit, ref in LAB_TESTS:
            _, new = LabTest.objects.get_or_create(
                code=code,
                defaults={
                    "name": name,
                    "category": category,
                    "sample_type": sample,
                    "price": Decimal(price),
                    "unit": unit,
                    "reference_range": ref,
                },
            )
            created += new

        for username, first, last, role in STAFF:
            if not User.objects.filter(username=username).exists():
                create_user(
                    password=password,
                    username=username,
                    first_name=first,
                    last_name=last,
                    role=role,
                    email=f"{username}@example.test",
                    is_staff=role == User.Role.ADMIN,
                    is_superuser=role == User.Role.ADMIN,
                )
                created += 1
        admin = User.objects.get(username="demo.admin")

        for username, first, last, speciality, licence, fee in DOCTORS:
            if not User.objects.filter(username=username).exists():
                create_doctor(
                    user_data={
                        "username": username,
                        "password": password,
                        "first_name": first,
                        "last_name": last,
                        "email": f"{username}@example.test",
                    },
                    profile_data={
                        "specialization": speciality,
                        "department": speciality,
                        "license_number": licence,
                        "consultation_fee": Decimal(fee),
                    },
                    schedules=[dict(s) for s in WEEKDAY_SCHEDULE],
                )
                created += 1

        for first, last, dob, gender, mobile, blood in PATIENTS:
            if not Patient.objects.filter(mobile=mobile).exists():
                register_patient(
                    actor=admin,
                    first_name=first,
                    last_name=last,
                    date_of_birth=dob,
                    gender=gender,
                    mobile=mobile,
                    blood_group=blood,
                    email=f"{first.lower()}.{last.lower()}@example.test",
                    address="1 Sample Street, Demo City",
                )
                created += 1

        if not User.objects.filter(username="demo.patient").exists():
            first_patient = Patient.objects.get(mobile=PATIENTS[0][4])
            create_user(
                password=password,
                patient_id=first_patient.patient_id,
                username="demo.patient",
                first_name=first_patient.first_name,
                last_name=first_patient.last_name,
                role=User.Role.PATIENT,
            )
            created += 1
        return created
