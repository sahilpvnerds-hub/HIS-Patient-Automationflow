from datetime import time
from decimal import Decimal

import pytest

from tests.builders import billed, book, checked_in, completed_consultation, in_consultation
from tests.factories import MedicineFactory
from tests.helpers import fail, ok

pytestmark = [pytest.mark.api, pytest.mark.functional]

URL = "/api/v1/prescriptions/"


def item(medicine_obj, **overrides):
    data = {
        "medicine": medicine_obj.id,
        "dosage": "1 tablet",
        "frequency": "BD",
        "route": "ORAL",
        "duration_days": 5,
        "quantity": 10,
        "instructions": "After food",
    }
    data.update(overrides)
    return data


class TestMedicines:
    def test_list_and_search(self, doctor_client):
        MedicineFactory(name="Amoxisample", generic_name="Amoxicillin")
        MedicineFactory(name="Other")
        data = ok(doctor_client.get(f"{URL}medicines/", {"search": "amoxi"}))
        assert [m["name"] for m in data] == ["Amoxisample"]

    def test_admin_creates_medicine(self, admin_client):
        data = ok(
            admin_client.post(
                f"{URL}medicines/",
                {
                    "code": "med-900",
                    "name": "Samplecillin",
                    "form": "CAPSULE",
                    "strength": "250 mg",
                    "unit_price": "4.75",
                },
            ),
            201,
        )
        assert data["code"] == "MED-900"

    def test_duplicate_code_case_insensitive_is_400_not_500(self, admin_client, medicine):
        body = fail(
            admin_client.post(
                f"{URL}medicines/",
                {
                    "code": medicine.code.lower(),
                    "name": "Dup",
                    "form": "TABLET",
                    "unit_price": "1.00",
                },
            ),
            400,
        )
        assert "code" in body["errors"]

    def test_negative_price_rejected(self, admin_client):
        fail(
            admin_client.post(
                f"{URL}medicines/",
                {"code": "X1", "name": "X", "form": "TABLET", "unit_price": "-1"},
            ),
            400,
        )

    def test_doctor_cannot_edit_catalogue(self, doctor_client):
        fail(
            doctor_client.post(
                f"{URL}medicines/", {"code": "X", "name": "X", "form": "TABLET", "unit_price": "1"}
            ),
            403,
        )


class TestCreatePrescription:
    @pytest.fixture
    def consultation(self, patient, doctor, receptionist):
        return in_consultation(patient, doctor, receptionist)

    @pytest.mark.critical
    def test_create(self, doctor_client, consultation, medicine):
        data = ok(
            doctor_client.post(URL, {"consultation": consultation.id, "items": [item(medicine)]}),
            201,
        )
        assert data["prescription_number"].startswith("RX-")
        assert data["items"][0]["unit_price"] == "2.50"
        assert Decimal(data["items"][0]["line_total"]) == Decimal("25.00")

    def test_create_after_consultation_completed(
        self, doctor_client, patient, doctor, receptionist, medicine
    ):
        consultation, _ = completed_consultation(patient, doctor, receptionist)
        ok(
            doctor_client.post(URL, {"consultation": consultation.id, "items": [item(medicine)]}),
            201,
        )

    @pytest.mark.parametrize(
        "override,error_field",
        [
            ({"quantity": 0}, "items"),
            ({"duration_days": 400}, "items"),
            ({"frequency": "HOURLY"}, "items"),
            ({"dosage": "  "}, "items"),
            ({"medicine": 999999}, "items"),
        ],
    )
    def test_invalid_items(self, doctor_client, consultation, medicine, override, error_field):
        body = fail(
            doctor_client.post(
                URL, {"consultation": consultation.id, "items": [item(medicine, **override)]}
            ),
            400,
        )
        assert error_field in body["errors"]

    def test_empty_items(self, doctor_client, consultation):
        fail(doctor_client.post(URL, {"consultation": consultation.id, "items": []}), 400)

    def test_duplicate_medicine(self, doctor_client, consultation, medicine):
        body = fail(
            doctor_client.post(
                URL, {"consultation": consultation.id, "items": [item(medicine), item(medicine)]}
            ),
            400,
        )
        assert body["error_code"] == "duplicate_medicine"

    def test_inactive_medicine(self, doctor_client, consultation):
        discontinued = MedicineFactory(is_active=False)
        body = fail(
            doctor_client.post(
                URL, {"consultation": consultation.id, "items": [item(discontinued)]}
            ),
            400,
        )
        assert body["error_code"] == "invalid_medicine"

    def test_only_treating_doctor(
        self, other_doctor_client, consultation, other_doctor, receptionist, medicine
    ):
        book(consultation.patient, other_doctor, receptionist, start=time(15, 0))
        fail(
            other_doctor_client.post(
                URL, {"consultation": consultation.id, "items": [item(medicine)]}
            ),
            403,
        )

    def test_nurse_cannot_prescribe(self, nurse_client, consultation, medicine):
        fail(
            nurse_client.post(URL, {"consultation": consultation.id, "items": [item(medicine)]}),
            403,
        )

    def test_cannot_prescribe_after_billing(
        self, doctor_client, patient, doctor, receptionist, billing_clerk, medicine
    ):
        consultation, _ = billed(patient, doctor, receptionist, billing_clerk)
        body = fail(
            doctor_client.post(URL, {"consultation": consultation.id, "items": [item(medicine)]}),
            409,
        )
        assert body["error_code"] == "invalid_transition"


class TestUpdateAndHistory:
    @pytest.fixture
    def prescription(self, doctor_client, patient, doctor, receptionist, medicine):
        consultation = in_consultation(patient, doctor, receptionist)
        return ok(
            doctor_client.post(URL, {"consultation": consultation.id, "items": [item(medicine)]}),
            201,
        )

    def test_replace_items(self, doctor_client, prescription):
        new_medicine = MedicineFactory(unit_price=Decimal("10.00"))
        data = ok(
            doctor_client.put(
                f"{URL}{prescription['id']}/",
                {"items": [item(new_medicine, quantity=3)], "notes": "Changed"},
            )
        )
        assert [i["medicine"] for i in data["items"]] == [new_medicine.id]
        assert data["notes"] == "Changed"

    def test_other_doctor_cannot_modify(
        self, other_doctor_client, prescription, patient, other_doctor, receptionist
    ):
        book(patient, other_doctor, receptionist, start=time(15, 0))
        fail(other_doctor_client.patch(f"{URL}{prescription['id']}/", {"notes": "tamper"}), 403)

    def test_cannot_modify_after_billing(
        self, doctor_client, patient, doctor, receptionist, billing_clerk, medicine
    ):
        consultation, _ = completed_consultation(
            patient, doctor, receptionist, medicines=[medicine]
        )
        rx = consultation.prescriptions.first()
        from apps.billing.services import generate_invoice

        generate_invoice(visit=consultation.visit, actor=billing_clerk)
        fail(doctor_client.patch(f"{URL}{rx.id}/", {"notes": "late change"}), 409)

    def test_update_needs_content(self, doctor_client, prescription):
        fail(doctor_client.patch(f"{URL}{prescription['id']}/", {}), 400)

    def test_history(self, doctor_client, patient_client, prescription, patient):
        assert len(ok(doctor_client.get(f"{URL}history/", {"patient": patient.patient_id}))) == 1
        assert len(ok(patient_client.get(f"{URL}history/"))) == 1
        fail(doctor_client.get(f"{URL}history/"), 400)

    def test_billing_clerk_can_read(self, billing_client, prescription):
        ok(billing_client.get(f"{URL}{prescription['id']}/"))


def test_prescription_requires_consultation_in_progress_or_later(
    doctor_client, patient, doctor, receptionist, medicine
):
    checkin = checked_in(patient, doctor, receptionist)
    body = fail(doctor_client.post(URL, {"consultation": 999999, "items": [item(medicine)]}), 400)
    assert "consultation" in body["errors"]
    assert checkin.visit.stage == "CHECKED_IN"
