from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError

from apps.billing.models import Invoice, InvoiceItem
from apps.billing.services import calculate_totals, money
from apps.common.exceptions import BusinessRuleError
from apps.common.sequences import next_number, next_value
from apps.common.validators import validate_mobile, validate_person_name
from apps.patients.services import ALLOWED_STATUS_TRANSITIONS
from qa.modules import module_for

pytestmark = [pytest.mark.unit]


def test_sequences_start_and_increment():
    assert next_value("unit-seq", start=5) == 5
    assert next_value("unit-seq", start=5) == 6
    assert next_number("ABC") == "ABC-1001"


@pytest.mark.parametrize("value", ["9876543210", "+919876543210", "+14155550123"])
def test_valid_mobiles(value):
    validate_mobile(value)


@pytest.mark.parametrize(
    "value", ["", "12345", "0987654321", "98765-43210", "+0123456789", "1" * 16]
)
def test_invalid_mobiles(value):
    with pytest.raises(ValidationError):
        validate_mobile(value)


@pytest.mark.parametrize("value", ["Anne-Marie", "O'Brien", "J. R.", "Ng"])
def test_valid_names(value):
    validate_person_name(value)


@pytest.mark.parametrize("value", ["", "1abc", "<b>", "Ann;", "Bob\nSmith"])
def test_invalid_names(value):
    with pytest.raises(ValidationError):
        validate_person_name(value)


def test_money_rounds_half_up():
    assert money("2.345") == Decimal("2.35")
    assert money("2.344") == Decimal("2.34")
    assert money(Decimal("0.005")) == Decimal("0.01")


def test_calculate_totals(patient, doctor, receptionist, billing_clerk, settings):
    from tests.builders import billed

    settings.BILLING_TAX_RATE = "0.18"
    _, invoice = billed(patient, doctor, receptionist, billing_clerk)
    InvoiceItem(
        invoice=invoice,
        item_type="OTHER",
        description="Dressing",
        quantity=3,
        unit_price=Decimal("33.33"),
    ).save()
    invoice.discount_amount = Decimal("99.99")
    calculate_totals(invoice)
    # subtotal 500 + 99.99 = 599.99; taxable 500.00; tax 90.00; total 590.00
    assert invoice.subtotal == Decimal("599.99")
    assert invoice.tax_amount == Decimal("90.00")
    assert invoice.total_amount == Decimal("590.00")
    invoice.discount_amount = Decimal("700")
    with pytest.raises(BusinessRuleError):
        calculate_totals(invoice)


def test_invoice_balance_property():
    invoice = Invoice(total_amount=Decimal("100.00"), amount_paid=Decimal("40.00"))
    assert invoice.balance_due == Decimal("60.00")


def test_patient_status_rules():
    assert ALLOWED_STATUS_TRANSITIONS["DECEASED"] == frozenset()
    assert "ACTIVE" in ALLOWED_STATUS_TRANSITIONS["INACTIVE"]


@pytest.mark.parametrize(
    "nodeid,module",
    [
        ("tests/api/test_appointments.py::TestCreate::test_x", "Appointment Management"),
        ("tests/api/test_patients.py::test_x", "Patient Management"),
        ("tests/workflow/test_patient_journey.py::test_x", "Patient Workflow"),
        ("tests/security/test_data_isolation.py::test_x", "Security & Access Control"),
        ("tests/api/test_billing.py::test_x", "Billing & Payment"),
        ("tests/api/test_laboratory.py::test_x", "Laboratory Management"),
        ("tests/api/test_checkins.py::test_x", "Patient Check-in & Queue"),
        ("tests/api/test_discharges.py::test_x", "Patient Discharge"),
        ("tests/api/test_prescriptions.py::test_x", "Prescription Management"),
        ("tests/api/test_consultations.py::test_x", "Doctor Consultation"),
        ("tests/unit/test_qa_reporting.py::test_x", "QA & Notifications"),
        ("tests/other/test_misc.py::test_x", "Core Platform"),
    ],
)
def test_module_mapping(nodeid, module):
    assert module_for(nodeid) == module
