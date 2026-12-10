import pytest

from apps.workflow.models import Visit
from tests.builders import book, checked_in
from tests.factories import PatientFactory
from tests.helpers import ok

pytestmark = [pytest.mark.api]

URL = "/api/v1/workflow/"


def test_state_machine(patient_client):
    data = ok(patient_client.get(f"{URL}state-machine/"))
    assert data["transitions"]["PAID"] == ["DISCHARGED"]
    assert data["transitions"]["DISCHARGED"] == []
    assert len(data["stages"]) == len(Visit.Stage)


def test_visit_list_and_detail(reception_client, patient, doctor, receptionist):
    checkin = checked_in(patient, doctor, receptionist)
    visits = ok(reception_client.get(f"{URL}visits/", {"stage": "CHECKED_IN"}))
    assert [v["id"] for v in visits] == [checkin.visit_id]
    detail = ok(reception_client.get(f"{URL}visits/{checkin.visit_id}/"))
    assert detail["allowed_next_stages"] == ["CANCELLED", "IN_CONSULTATION"]


def test_timeline_and_activities(reception_client, patient, doctor, receptionist):
    checkin = checked_in(patient, doctor, receptionist)
    timeline = ok(reception_client.get(f"{URL}visits/{checkin.visit_id}/timeline/"))["timeline"]
    assert [t["action"] for t in timeline] == ["APPOINTMENT_BOOKED", "CHECKED_IN"]
    assert timeline[1]["performed_by"] == receptionist.full_name
    activities = ok(reception_client.get(f"{URL}activities/", {"patient": patient.patient_id}))
    assert len(activities) == 2


def test_patient_sees_only_own_visits(patient_client, patient, doctor, receptionist):
    book(patient, doctor, receptionist)
    from datetime import time

    book(PatientFactory(), doctor, receptionist, start=time(10, 0))
    visits = ok(patient_client.get(f"{URL}visits/"))
    assert [v["patient"]["patient_id"] for v in visits] == [patient.patient_id]
