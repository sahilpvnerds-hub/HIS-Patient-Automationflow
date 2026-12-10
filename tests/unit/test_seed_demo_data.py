import pytest
from django.core.management import CommandError, call_command

from apps.accounts.models import DoctorProfile, User
from apps.patients.models import Patient

pytestmark = [pytest.mark.unit]


def test_seed_is_idempotent_and_uses_given_password(settings, capsys):
    settings.DEBUG = True
    call_command("seed_demo_data", "--password", "Sample-Pass-2030!")
    call_command("seed_demo_data", "--password", "Sample-Pass-2030!")
    assert User.objects.filter(username__startswith="demo.").count() == 8
    assert DoctorProfile.objects.count() == 2 and Patient.objects.count() == 5
    patient_user = User.objects.get(username="demo.patient")
    assert patient_user.patient_record.mobile == "9000000001"
    assert User.objects.get(username="demo.admin").check_password("Sample-Pass-2030!")
    assert "Generated password" not in capsys.readouterr().out


def test_seed_generates_random_password(settings, capsys, monkeypatch):
    settings.DEBUG = True
    monkeypatch.delenv("DEMO_USER_PASSWORD", raising=False)
    call_command("seed_demo_data")
    assert "Generated password for all new demo accounts" in capsys.readouterr().out


def test_seed_refuses_without_debug(settings):
    settings.DEBUG = False
    with pytest.raises(CommandError):
        call_command("seed_demo_data")
