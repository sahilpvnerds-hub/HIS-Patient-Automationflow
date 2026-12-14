"""Boundary values for every numeric and length limit: "0 to infinity".

For each rule: just below the minimum (rejected), the minimum and the maximum (accepted),
just above the maximum (rejected), plus zero, negative, huge and wrong-type input. A huge
value must be a clean 400, never a 500 or a database overflow. Class names carry the module
name so a failure alert names the right module.
"""

from datetime import timedelta
from decimal import Decimal

import pytest

from apps.billing.models import Invoice, Payment
from tests.builders import billed, checked_in, completed_consultation, in_consultation
from tests.constants import TODAY
from tests.factories import PatientFactory, create_doctor
from tests.helpers import fail, ok

pytestmark = [pytest.mark.api, pytest.mark.functional, pytest.mark.boundary]

HUGE = 10**20  # beyond any database integer column
INVALID_COMMON = [0, -1, HUGE, "abc", ""]


def unique_mobile(n=[0]):  # noqa: B006 - intentional counter
    n[0] += 1
    return f"98{n[0]:08d}"


def patient_payload(**overrides):
    data = {
        "first_name": "Asha",
        "last_name": "Sampleton",
        "date_of_birth": "1990-05-17",
        "gender": "FEMALE",
        "mobile": unique_mobile(),
    }
    data.update(overrides)
    return data


class TestPatientFieldBoundaries:
    URL = "/api/v1/patients/"

    @pytest.mark.parametrize("length", [1, 100])
    def test_name_length_accepted(self, reception_client, length):
        ok(reception_client.post(self.URL, patient_payload(first_name="A" * length)), 201)

    @pytest.mark.parametrize("value", ["", "A" * 101, "A" * 10_000, "1Asha", " "])
    def test_name_rejected(self, reception_client, value):
        body = fail(reception_client.post(self.URL, patient_payload(first_name=value)), 400)
        assert set(body["errors"]) == {"first_name"}

    @pytest.mark.parametrize("mobile", ["9123456789", "912345678901234", "+919123456789"])
    def test_mobile_accepted(self, reception_client, mobile):
        ok(reception_client.post(self.URL, patient_payload(mobile=mobile)), 201)

    @pytest.mark.parametrize(
        "mobile", ["912345678", "9123456789012345", "0123456789", "0", "abcdefghij", ""]
    )
    def test_mobile_rejected(self, reception_client, mobile):
        body = fail(reception_client.post(self.URL, patient_payload(mobile=mobile)), 400)
        assert "mobile" in body["errors"]

    @pytest.mark.parametrize("dob", [TODAY.isoformat(), "1900-01-01"])
    def test_date_of_birth_limits_accepted(self, reception_client, dob):
        ok(reception_client.post(self.URL, patient_payload(date_of_birth=dob)), 201)

    @pytest.mark.parametrize(
        "dob", [(TODAY + timedelta(days=1)).isoformat(), "1899-12-31", "9999-12-31", "2030-02-30"]
    )
    def test_date_of_birth_rejected(self, reception_client, dob):
        body = fail(reception_client.post(self.URL, patient_payload(date_of_birth=dob)), 400)
        assert set(body["errors"]) == {"date_of_birth"}

    def test_address_length_limit(self, reception_client):
        ok(reception_client.post(self.URL, patient_payload(address="x" * 500)), 201)
        body = fail(reception_client.post(self.URL, patient_payload(address="x" * 501)), 400)
        assert set(body["errors"]) == {"address"}


# field: (minimum, maximum, just below, just above)
VITAL_LIMITS = {
    "pulse_rate": (20, 250, 19, 251),
    "respiratory_rate": (5, 60, 4, 61),
    "spo2": (50, 100, 49, 101),
    "temperature_c": ("30.0", "45.0", "29.9", "45.1"),
    "weight_kg": ("0.5", "400.0", "0.4", "400.1"),
    "height_cm": ("20.0", "250.0", "19.9", "250.1"),
}
DECIMAL_VITALS = {"temperature_c", "weight_kg", "height_cm"}


class TestConsultationVitalsBoundaries:

    @pytest.fixture
    def consultation_url(self, patient, doctor, receptionist):
        consultation = in_consultation(patient, doctor, receptionist)
        return f"/api/v1/consultations/{consultation.id}/"

    @pytest.mark.parametrize(
        "field,value",
        [(f, limits[i]) for f, limits in VITAL_LIMITS.items() for i in (0, 1)],
    )
    def test_minimum_and_maximum_accepted(self, doctor_client, consultation_url, field, value):
        data = ok(doctor_client.patch(consultation_url, {field: value}, format="json"))
        assert str(data[field]) == str(value)

    @pytest.mark.parametrize(
        "field,value",
        [(f, limits[i]) for f, limits in VITAL_LIMITS.items() for i in (2, 3)]
        + [
            (f, v)
            for f in VITAL_LIMITS
            for v in INVALID_COMMON
            if not (v == "" and f in DECIMAL_VITALS)
        ],
    )
    def test_out_of_range_and_garbage_rejected(self, doctor_client, consultation_url, field, value):
        body = fail(doctor_client.patch(consultation_url, {field: value}, format="json"), 400)
        assert set(body["errors"]) == {field}

    @pytest.mark.parametrize("field", sorted(VITAL_LIMITS))
    def test_vital_can_be_cleared(self, doctor_client, consultation_url, field):
        data = ok(doctor_client.patch(consultation_url, {field: None}, format="json"))
        assert data[field] is None

    @pytest.mark.parametrize("field", sorted(DECIMAL_VITALS))
    def test_blank_decimal_vital_is_treated_as_cleared(
        self, doctor_client, consultation_url, field
    ):
        """DRF treats "" as null for nullable decimals (integers reject it): never a bad value."""
        ok(doctor_client.patch(consultation_url, {field: VITAL_LIMITS[field][0]}, format="json"))
        data = ok(doctor_client.patch(consultation_url, {field: ""}, format="json"))
        assert data[field] is None

    def test_chief_complaint_length(self, doctor_client, patient, doctor, receptionist):
        url = "/api/v1/consultations/"
        visit = checked_in(patient, doctor, receptionist).visit_id
        fail(doctor_client.post(url, {"visit": visit, "chief_complaint": "x" * 501}), 400)
        fail(doctor_client.post(url, {"visit": visit, "chief_complaint": ""}), 400)
        ok(doctor_client.post(url, {"visit": visit, "chief_complaint": "x" * 500}), 201)


class TestPrescriptionItemBoundaries:
    URL = "/api/v1/prescriptions/"
    LIMITS = {"duration_days": (1, 365, 0, 366), "quantity": (1, 1000, 0, 1001)}

    @pytest.fixture
    def consultation(self, patient, doctor, receptionist):
        return in_consultation(patient, doctor, receptionist)

    def post(self, client, consultation, medicine, **overrides):
        item = {
            "medicine": medicine.id,
            "dosage": "1 tablet",
            "frequency": "BD",
            "route": "ORAL",
            "duration_days": 5,
            "quantity": 10,
            **overrides,
        }
        return client.post(
            self.URL, {"consultation": consultation.id, "items": [item]}, format="json"
        )

    @pytest.mark.parametrize(
        "field,value", [(f, limits[i]) for f, limits in LIMITS.items() for i in (0, 1)]
    )
    def test_limits_accepted(self, doctor_client, consultation, medicine, field, value):
        ok(self.post(doctor_client, consultation, medicine, **{field: value}), 201)

    @pytest.mark.parametrize(
        "field,value",
        [(f, limits[i]) for f, limits in LIMITS.items() for i in (2, 3)]
        + [(f, v) for f in LIMITS for v in (-1, HUGE, "abc", None)],
    )
    def test_out_of_range_rejected(self, doctor_client, consultation, medicine, field, value):
        body = fail(self.post(doctor_client, consultation, medicine, **{field: value}), 400)
        assert "items" in body["errors"]

    def test_empty_item_list_rejected(self, doctor_client, consultation):
        body = fail(
            doctor_client.post(
                self.URL, {"consultation": consultation.id, "items": []}, format="json"
            ),
            400,
        )
        assert "items" in body["errors"]


class TestBillingInvoiceItemBoundaries:
    @pytest.fixture
    def items_url(self, patient, doctor, receptionist, billing_clerk):
        _, invoice = billed(patient, doctor, receptionist, billing_clerk)
        return f"/api/v1/billing/invoices/{invoice.id}/items/"

    def post(self, client, url, **overrides):
        item = {"item_type": "PROCEDURE", "description": "Dressing", "quantity": 1}
        item.update({"unit_price": "10.00", **overrides})
        return client.post(url, {"items": [item]}, format="json")

    @pytest.mark.parametrize(
        "field,value",
        [
            ("quantity", 1),
            ("quantity", 1000),
            ("unit_price", "0.01"),
            ("unit_price", "99999999.99"),
        ],
    )
    def test_limits_accepted(self, billing_client, items_url, field, value):
        ok(self.post(billing_client, items_url, **{field: value}))  # 200: items added

    @pytest.mark.parametrize(
        "field,value",
        [
            ("quantity", 0),
            ("quantity", 1001),
            ("quantity", -1),
            ("quantity", HUGE),
            ("quantity", "abc"),
            ("unit_price", "0.00"),
            ("unit_price", "-0.01"),
            ("unit_price", "100000000.00"),
            ("unit_price", "1.005"),
            ("unit_price", "abc"),
        ],
    )
    def test_out_of_range_rejected(self, billing_client, items_url, field, value):
        body = fail(self.post(billing_client, items_url, **{field: value}), 400)
        assert "items" in body["errors"]


class TestBillingPaymentAmountBoundaries:
    """Invoice total is 500.00 (doctor fee, no tax)."""

    @pytest.fixture
    def invoice(self, patient, doctor, receptionist, billing_clerk):
        invoice = billed(patient, doctor, receptionist, billing_clerk)[1]
        assert invoice.total_amount == Decimal("500.00")
        return invoice

    def pay(self, client, invoice, amount, key="k-1"):
        return client.post(
            "/api/v1/billing/payments/",
            {"invoice": invoice.id, "amount": amount, "method": "CASH"},
            format="json",
            HTTP_IDEMPOTENCY_KEY=key,
        )

    @pytest.mark.parametrize("amount", ["0.01", "499.99", "500.00"])
    def test_amounts_from_one_paisa_to_exact_balance_accepted(
        self, billing_client, invoice, amount
    ):
        ok(self.pay(billing_client, invoice, amount), 201)
        invoice.refresh_from_db()
        assert invoice.amount_paid == Decimal(amount)

    @pytest.mark.parametrize(
        "amount,error_code",
        [
            ("500.01", "overpayment"),
            ("9999999999.99", "overpayment"),
            ("0", "validation_error"),
            ("0.00", "validation_error"),
            ("-0.01", "validation_error"),
            ("1.001", "validation_error"),
            ("99999999999999", "validation_error"),
            ("abc", "validation_error"),
            ("", "validation_error"),
            (None, "validation_error"),
        ],
    )
    def test_invalid_amounts_rejected_and_nothing_charged(
        self, billing_client, invoice, amount, error_code
    ):
        body = fail(self.pay(billing_client, invoice, amount), 400)
        assert body["error_code"] == error_code
        invoice.refresh_from_db()
        assert invoice.amount_paid == Decimal("0.00") and Payment.objects.count() == 0

    def test_second_payment_cannot_exceed_remaining_balance(self, billing_client, invoice):
        ok(self.pay(billing_client, invoice, "300.00", key="k-a"), 201)
        body = fail(self.pay(billing_client, invoice, "200.01", key="k-b"), 400)
        assert body["error_code"] == "overpayment"
        ok(self.pay(billing_client, invoice, "200.00", key="k-c"), 201)
        invoice.refresh_from_db()
        assert invoice.status == Invoice.Status.PAID

    @pytest.mark.parametrize(
        "discount,total", [("0.00", "500.00"), ("499.99", "0.01"), ("500.00", "0.00")]
    )
    def test_discount_limits_accepted(
        self, billing_client, patient, doctor, receptionist, discount, total
    ):
        consultation, _ = completed_consultation(patient, doctor, receptionist)
        data = ok(
            billing_client.post(
                "/api/v1/billing/invoices/",
                {"visit": consultation.visit_id, "discount_amount": discount},
            ),
            201,
        )
        assert data["total_amount"] == total

    @pytest.mark.parametrize("discount", ["-0.01", "500.01", "abc"])
    def test_discount_out_of_range_rejected(
        self, billing_client, patient, doctor, receptionist, discount
    ):
        consultation, _ = completed_consultation(patient, doctor, receptionist)
        fail(
            billing_client.post(
                "/api/v1/billing/invoices/",
                {"visit": consultation.visit_id, "discount_amount": discount},
            ),
            400,
        )


class TestAppointmentDateBoundaries:
    URL = "/api/v1/appointments/"

    @pytest.fixture
    def every_day_doctor(self):
        return create_doctor(weekdays=range(7))

    def book(self, client, doctor, day, start="09:00"):
        return client.post(
            self.URL,
            {
                "patient": PatientFactory().patient_id,
                "doctor": doctor.id,
                "appointment_date": day.isoformat(),
                "start_time": start,
            },
        )

    @pytest.mark.parametrize("days_ahead", [0, 1, 89, 90])
    def test_today_up_to_ninety_days_ahead_accepted(
        self, reception_client, every_day_doctor, days_ahead
    ):
        ok(self.book(reception_client, every_day_doctor, TODAY + timedelta(days=days_ahead)), 201)

    @pytest.mark.parametrize("days_ahead", [-1, -365, 91, 3650])
    def test_past_or_beyond_ninety_days_rejected(
        self, reception_client, every_day_doctor, days_ahead
    ):
        body = fail(
            self.book(reception_client, every_day_doctor, TODAY + timedelta(days=days_ahead)), 400
        )
        assert body["error_code"] == "invalid_appointment_date"

    @pytest.mark.parametrize(
        "field,value", [("doctor", HUGE), ("doctor", -1), ("doctor", 0), ("patient", "PAT-0")]
    )
    def test_unknown_or_huge_ids_are_clean_400(self, reception_client, doctor, field, value):
        payload = {
            "patient": PatientFactory().patient_id,
            "doctor": doctor.id,
            "appointment_date": TODAY.isoformat(),
            "start_time": "09:00",
            field: value,
        }
        body = fail(reception_client.post(self.URL, payload, format="json"), 400)
        assert field in body["errors"]


class TestPaginationAndLookupBoundaries:
    @pytest.mark.parametrize("page", ["0", "-1", "abc", "99999", str(HUGE)])
    def test_invalid_page_is_enveloped_404(self, reception_client, page):
        body = fail(reception_client.get("/api/v1/patients/", {"page": page}), 404)
        assert body["error_code"] == "not_found"

    @pytest.mark.parametrize(
        "page_size,expected",
        [("1", 1), ("100", 100), ("101", 100), (str(HUGE), 100), ("0", 20), ("-5", 20), ("x", 20)],
    )
    def test_page_size_is_clamped(self, reception_client, page_size, expected):
        PatientFactory.create_batch(3)
        body = reception_client.get("/api/v1/patients/", {"page_size": page_size}).json()
        assert body["success"] is True and body["pagination"]["page_size"] == expected

    @pytest.mark.parametrize("lookup", ["0", "-1", str(HUGE), "abc"])
    def test_detail_lookup_out_of_range_is_404(self, reception_client, lookup):
        body = fail(reception_client.get(f"/api/v1/appointments/{lookup}/"), 404)
        assert body["error_code"] == "not_found"

    @pytest.mark.parametrize(
        "url,client_name",
        [
            ("/api/v1/patients/", "reception_client"),
            ("/api/v1/appointments/", "reception_client"),
            ("/api/v1/checkins/", "reception_client"),
            ("/api/v1/billing/invoices/", "billing_client"),
            ("/api/v1/discharges/", "doctor_client"),
        ],
    )
    def test_zero_records_is_an_empty_list_not_an_error(self, request, url, client_name):
        body = request.getfixturevalue(client_name).get(url).json()
        assert body["success"] is True and body["data"] == []
        assert body["pagination"]["count"] == 0
