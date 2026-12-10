from decimal import Decimal

import pytest

from apps.billing.models import Invoice, Payment
from apps.workflow.models import Visit
from tests.builders import billed, completed_consultation, in_consultation
from tests.factories import MedicineFactory, PatientFactory, create_doctor
from tests.helpers import fail, ok

pytestmark = [pytest.mark.api, pytest.mark.functional]

INVOICES = "/api/v1/billing/invoices/"
PAYMENTS = "/api/v1/billing/payments/"


def pay(client, invoice_id, amount, key, method="CASH", reference=""):
    data = {"invoice": invoice_id, "amount": amount, "method": method}
    if reference:
        data["transaction_reference"] = reference
    return client.post(PAYMENTS, data, HTTP_IDEMPOTENCY_KEY=key)


class TestGenerateInvoice:
    @pytest.mark.critical
    def test_billing_calculation(
        self, billing_client, patient, doctor, receptionist, lab_tech, lab_test
    ):
        from tests.builders import complete_lab

        medicine = MedicineFactory(unit_price=Decimal("3.333"))  # stored as 3.33
        consultation, lab = completed_consultation(
            patient, doctor, receptionist, lab_tests=[lab_test], medicines=[medicine]
        )
        complete_lab(lab, lab_tech)
        data = ok(
            billing_client.post(
                INVOICES, {"visit": consultation.visit_id, "discount_amount": "33.30"}
            ),
            201,
        )
        # 500.00 consultation + 300.00 lab + 10 x 3.33 medicine = 833.30
        assert Decimal(data["subtotal"]) == Decimal("833.30")
        assert Decimal(data["total_amount"]) == Decimal("800.00")
        assert Decimal(data["balance_due"]) == Decimal("800.00")
        assert data["status"] == "PENDING"
        assert Visit.objects.get(pk=consultation.visit_id).stage == Visit.Stage.BILLED

    def test_tax_is_applied_and_rounded(
        self, billing_client, patient, doctor, receptionist, settings
    ):
        settings.BILLING_TAX_RATE = "0.05"
        consultation, _ = completed_consultation(patient, doctor, receptionist)
        data = ok(
            billing_client.post(
                INVOICES, {"visit": consultation.visit_id, "discount_amount": "0.10"}
            ),
            201,
        )
        # (500.00 - 0.10) * 5% = 24.995 -> 25.00 (half-up)
        assert Decimal(data["tax_amount"]) == Decimal("25.00")
        assert Decimal(data["total_amount"]) == Decimal("524.90")

    def test_discount_cannot_exceed_subtotal(self, billing_client, patient, doctor, receptionist):
        consultation, _ = completed_consultation(patient, doctor, receptionist)
        body = fail(
            billing_client.post(
                INVOICES, {"visit": consultation.visit_id, "discount_amount": "500.01"}
            ),
            400,
        )
        assert body["error_code"] == "invalid_discount"
        assert (
            Visit.objects.get(pk=consultation.visit_id).stage == Visit.Stage.CONSULTATION_COMPLETED
        )
        assert not Invoice.objects.exists()  # rolled back

    def test_duplicate_invoice(self, billing_client, patient, doctor, receptionist, billing_clerk):
        consultation, _ = billed(patient, doctor, receptionist, billing_clerk)
        assert (
            fail(billing_client.post(INVOICES, {"visit": consultation.visit_id}), 409)["error_code"]
            == "duplicate_invoice"
        )

    def test_cannot_bill_during_consultation(self, billing_client, patient, doctor, receptionist):
        consultation = in_consultation(patient, doctor, receptionist)
        fail(billing_client.post(INVOICES, {"visit": consultation.visit_id}), 409)

    def test_cannot_bill_with_pending_labs(
        self, billing_client, patient, doctor, receptionist, lab_test
    ):
        consultation, _ = completed_consultation(
            patient, doctor, receptionist, lab_tests=[lab_test]
        )
        fail(billing_client.post(INVOICES, {"visit": consultation.visit_id}), 409)

    def test_zero_total_invoice_is_settled(self, billing_client, patient, receptionist):
        free_doctor = create_doctor(fee=Decimal("0.00"))
        consultation, _ = completed_consultation(patient, free_doctor, receptionist)
        data = ok(billing_client.post(INVOICES, {"visit": consultation.visit_id}), 201)
        assert data["status"] == "PAID"
        assert Visit.objects.get(pk=consultation.visit_id).stage == Visit.Stage.PAID

    def test_doctor_cannot_bill(self, doctor_client, patient, doctor, receptionist):
        consultation, _ = completed_consultation(patient, doctor, receptionist)
        fail(doctor_client.post(INVOICES, {"visit": consultation.visit_id}), 403)


class TestInvoiceItems:
    def test_add_items_recalculates(
        self, billing_client, patient, doctor, receptionist, billing_clerk
    ):
        _, invoice = billed(patient, doctor, receptionist, billing_clerk)
        data = ok(
            billing_client.post(
                f"{INVOICES}{invoice.id}/items/",
                {
                    "items": [
                        {
                            "item_type": "PROCEDURE",
                            "description": "Nebulisation",
                            "quantity": 2,
                            "unit_price": "75.50",
                        }
                    ]
                },
            )
        )
        assert Decimal(data["total_amount"]) == Decimal("651.00")
        assert len(data["items"]) == 2

    @pytest.mark.parametrize(
        "item",
        [
            {"item_type": "CONSULTATION", "description": "x", "quantity": 1, "unit_price": "1"},
            {"item_type": "OTHER", "description": "x", "quantity": 0, "unit_price": "1"},
            {"item_type": "OTHER", "description": "x", "quantity": 1, "unit_price": "0"},
        ],
    )
    def test_invalid_items(
        self, billing_client, patient, doctor, receptionist, billing_clerk, item
    ):
        _, invoice = billed(patient, doctor, receptionist, billing_clerk)
        fail(billing_client.post(f"{INVOICES}{invoice.id}/items/", {"items": [item]}), 400)

    def test_cannot_add_to_paid_invoice(
        self, billing_client, patient, doctor, receptionist, billing_clerk
    ):
        _, invoice = billed(patient, doctor, receptionist, billing_clerk)
        ok(pay(billing_client, invoice.id, "500.00", "k-paid"), 201)
        fail(
            billing_client.post(
                f"{INVOICES}{invoice.id}/items/",
                {
                    "items": [
                        {"item_type": "OTHER", "description": "x", "quantity": 1, "unit_price": "1"}
                    ]
                },
            ),
            409,
        )

    def test_invoice_status(self, billing_client, patient, doctor, receptionist, billing_clerk):
        _, invoice = billed(patient, doctor, receptionist, billing_clerk)
        data = ok(billing_client.get(f"{INVOICES}{invoice.id}/status/"))
        assert data == {**data, "status": "PENDING", "is_settled": False, "payments_count": 0}


class TestPayments:
    @pytest.fixture
    def invoice(self, patient, doctor, receptionist, billing_clerk):
        return billed(patient, doctor, receptionist, billing_clerk)[1]

    @pytest.mark.critical
    def test_partial_then_full_payment(self, billing_client, invoice):
        ok(pay(billing_client, invoice.id, "200.00", "k1"), 201)
        invoice.refresh_from_db()
        assert invoice.status == Invoice.Status.PARTIALLY_PAID and invoice.balance_due == Decimal(
            "300.00"
        )
        ok(pay(billing_client, invoice.id, "300.00", "k2", "CARD", "TXN-1"), 201)
        invoice.refresh_from_db()
        assert invoice.status == Invoice.Status.PAID and invoice.paid_at
        assert invoice.visit.stage == Visit.Stage.PAID

    @pytest.mark.critical
    def test_duplicate_payment_processing_prevented(self, billing_client, invoice):
        ok(pay(billing_client, invoice.id, "100.00", "same-key"), 201)
        body = fail(pay(billing_client, invoice.id, "100.00", "same-key"), 409)
        assert body["error_code"] == "duplicate_payment"
        assert Payment.objects.count() == 1
        invoice.refresh_from_db()
        assert invoice.amount_paid == Decimal("100.00")

    def test_overpayment_rejected(self, billing_client, invoice):
        body = fail(pay(billing_client, invoice.id, "500.01", "k-over"), 400)
        assert body["error_code"] == "overpayment"

    def test_paying_settled_invoice(self, billing_client, invoice):
        ok(pay(billing_client, invoice.id, "500.00", "k-a"), 201)
        assert (
            fail(pay(billing_client, invoice.id, "1.00", "k-b"), 409)["error_code"]
            == "invoice_already_paid"
        )

    @pytest.mark.parametrize("amount", ["0", "-5", "abc"])
    def test_invalid_amounts(self, billing_client, invoice, amount):
        fail(pay(billing_client, invoice.id, amount, f"k-{amount}"), 400)

    def test_idempotency_key_required(self, billing_client, invoice):
        body = fail(
            billing_client.post(PAYMENTS, {"invoice": invoice.id, "amount": "1", "method": "CASH"}),
            400,
        )
        assert "idempotency_key" in body["errors"]

    def test_idempotency_key_in_body(self, billing_client, invoice):
        ok(
            billing_client.post(
                PAYMENTS,
                {
                    "invoice": invoice.id,
                    "amount": "1.00",
                    "method": "CASH",
                    "idempotency_key": "body-key",
                },
            ),
            201,
        )

    def test_card_requires_reference(self, billing_client, invoice):
        fail(pay(billing_client, invoice.id, "10.00", "k-card", "CARD"), 400)

    def test_duplicate_transaction_reference(self, billing_client, invoice):
        ok(pay(billing_client, invoice.id, "10.00", "k-r1", "UPI", "UPI-REF-1"), 201)
        fail(pay(billing_client, invoice.id, "10.00", "k-r2", "UPI", "UPI-REF-1"), 409)

    def test_payment_history(
        self, billing_client, invoice, patient, doctor, receptionist, billing_clerk
    ):
        ok(pay(billing_client, invoice.id, "100.00", "h1"), 201)
        ok(pay(billing_client, invoice.id, "50.00", "h2"), 201)
        other_invoice = billed(
            PatientFactory(),
            doctor,
            receptionist,
            billing_clerk,
            start=__import__("datetime").time(10, 0),
        )[1]
        ok(pay(billing_client, other_invoice.id, "20.00", "h3"), 201)
        data = ok(billing_client.get(PAYMENTS, {"invoice": invoice.id}))
        assert [Decimal(p["amount"]) for p in data] == [Decimal("50.00"), Decimal("100.00")]
        assert len(ok(billing_client.get(PAYMENTS, {"patient": patient.patient_id}))) == 2

    def test_patient_sees_only_own_payments(
        self, billing_client, patient_client, invoice, doctor, receptionist, billing_clerk
    ):
        ok(pay(billing_client, invoice.id, "100.00", "p1"), 201)
        other_invoice = billed(
            PatientFactory(),
            doctor,
            receptionist,
            billing_clerk,
            start=__import__("datetime").time(10, 0),
        )[1]
        ok(pay(billing_client, other_invoice.id, "20.00", "p2"), 201)
        data = ok(patient_client.get(PAYMENTS))
        assert [p["invoice"] for p in data] == [invoice.id]
