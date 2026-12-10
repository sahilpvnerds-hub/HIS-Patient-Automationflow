from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.billing.models import ZERO, Invoice, InvoiceItem, Payment
from apps.common.exceptions import BusinessRuleError, ConflictError, InvalidTransitionError
from apps.common.sequences import next_number
from apps.consultations.models import Consultation
from apps.laboratory.models import LabRequest, LabRequestItem
from apps.prescriptions.models import Prescription, PrescriptionItem
from apps.workflow import services as workflow
from apps.workflow.models import ActivityLog, Visit

Stage = Visit.Stage
Action = ActivityLog.Action
CENT = Decimal("0.01")
MANUAL_ITEM_TYPES = frozenset(
    {
        InvoiceItem.ItemType.PROCEDURE,
        InvoiceItem.ItemType.ROOM,
        InvoiceItem.ItemType.SUPPLY,
        InvoiceItem.ItemType.OTHER,
    }
)
REFERENCE_REQUIRED_METHODS = frozenset(
    {
        Payment.Method.CARD,
        Payment.Method.UPI,
        Payment.Method.BANK_TRANSFER,
        Payment.Method.INSURANCE,
    }
)


def money(value) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def tax_rate() -> Decimal:
    return Decimal(str(settings.BILLING_TAX_RATE))


def calculate_totals(invoice: Invoice) -> None:
    """Recalculate subtotal, tax and total from the invoice items (Decimal, half-up)."""
    subtotal = money(sum((item.line_total for item in invoice.items.all()), ZERO))
    discount = money(invoice.discount_amount)
    if discount > subtotal:
        raise BusinessRuleError(
            "Discount cannot exceed the invoice subtotal.",
            errors={"discount_amount": [f"Maximum discount is {subtotal}."]},
            code="invalid_discount",
        )
    taxable = subtotal - discount
    invoice.subtotal = subtotal
    invoice.tax_amount = money(taxable * tax_rate())
    invoice.total_amount = money(taxable + invoice.tax_amount)


def _billable_items(visit: Visit) -> list[InvoiceItem]:
    consultation = Consultation.objects.select_related("doctor__user").get(visit=visit)
    items = [
        InvoiceItem(
            item_type=InvoiceItem.ItemType.CONSULTATION,
            description=f"Consultation fee - {consultation.doctor.name}",
            quantity=1,
            unit_price=consultation.doctor.consultation_fee,
            source_reference=f"CON:{consultation.consultation_number}",
        )
    ]
    lab_items = LabRequestItem.objects.filter(lab_request__visit=visit).exclude(
        lab_request__status=LabRequest.Status.CANCELLED
    )
    for item in lab_items.select_related("lab_test", "lab_request"):
        items.append(
            InvoiceItem(
                item_type=InvoiceItem.ItemType.LAB,
                description=f"Lab test: {item.lab_test.name} ({item.lab_request.request_number})",
                quantity=1,
                unit_price=item.price,
                source_reference=f"LAB:{item.lab_request.request_number}:{item.lab_test.code}",
            )
        )
    rx_items = PrescriptionItem.objects.filter(
        prescription__consultation=consultation, prescription__status=Prescription.Status.ACTIVE
    )
    for item in rx_items.select_related("medicine", "prescription"):
        items.append(
            InvoiceItem(
                item_type=InvoiceItem.ItemType.MEDICINE,
                description=f"Medicine: {item.medicine}",
                quantity=item.quantity,
                unit_price=item.unit_price,
                source_reference=f"RX:{item.prescription.prescription_number}:{item.medicine.code}",
            )
        )
    return items


@transaction.atomic
def generate_invoice(
    *, visit: Visit, actor, discount_amount: Decimal = ZERO, notes: str = ""
) -> Invoice:
    visit = workflow.lock_visit(visit.pk)
    existing = Invoice.objects.filter(visit=visit).first()
    if existing is not None:
        raise ConflictError(
            "An invoice has already been generated for this visit.",
            errors={"visit": [f"Existing invoice: {existing.invoice_number}"]},
            code="duplicate_invoice",
        )
    workflow.require_stage(visit, workflow.BILLABLE_STAGES, "generate an invoice")

    invoice = Invoice(
        invoice_number=next_number("INV"),
        visit=visit,
        patient=visit.patient,
        discount_amount=money(discount_amount),
        notes=notes,
        generated_by=actor,
    )
    try:
        with transaction.atomic():
            invoice.save()
    except IntegrityError as exc:
        raise ConflictError(
            "An invoice has already been generated for this visit.", code="duplicate_invoice"
        ) from exc
    for item in _billable_items(visit):
        item.invoice = invoice
        item.save()
    calculate_totals(invoice)
    invoice.save()

    workflow.transition(
        visit,
        Stage.BILLED,
        actor=actor,
        action=Action.INVOICE_GENERATED,
        message=f"Invoice {invoice.invoice_number} generated for {invoice.total_amount}",
        metadata={"invoice": invoice.invoice_number, "total": str(invoice.total_amount)},
    )
    if invoice.total_amount == ZERO:  # nothing to collect (e.g. free consultation)
        invoice.status = Invoice.Status.PAID
        invoice.paid_at = timezone.now()
        invoice.save(update_fields=["status", "paid_at", "updated_at"])
        workflow.transition(
            visit,
            Stage.PAID,
            actor=actor,
            action=Action.PAYMENT_RECEIVED,
            message=f"Invoice {invoice.invoice_number} has a zero balance",
        )
    return invoice


@transaction.atomic
def add_invoice_items(invoice: Invoice, *, actor, items: list[dict]) -> Invoice:
    invoice = Invoice.objects.select_for_update().get(pk=invoice.pk)
    if invoice.status not in (Invoice.Status.PENDING, Invoice.Status.PARTIALLY_PAID):
        raise InvalidTransitionError(
            f"Items cannot be added to a {invoice.status} invoice.",
            errors={"status": [invoice.status]},
        )
    invalid = [i["item_type"] for i in items if i["item_type"] not in MANUAL_ITEM_TYPES]
    if invalid:
        raise BusinessRuleError(
            "Consultation, lab and medicine charges are added automatically.",
            errors={"item_type": [f"Allowed: {', '.join(sorted(MANUAL_ITEM_TYPES))}"]},
        )
    for data in items:
        InvoiceItem(invoice=invoice, **data).save()
    calculate_totals(invoice)
    invoice.save()
    workflow.log_activity(
        patient=invoice.patient,
        visit=invoice.visit,
        action=Action.INVOICE_ITEMS_ADDED,
        message=(
            f"{len(items)} item(s) added to {invoice.invoice_number}; "
            f"total {invoice.total_amount}"
        ),
        actor=actor,
    )
    return invoice


@transaction.atomic
def process_payment(
    *,
    invoice: Invoice,
    actor,
    amount: Decimal,
    method: str,
    idempotency_key: str,
    transaction_reference: str = "",
    notes: str = "",
) -> Payment:
    previous = Payment.objects.filter(idempotency_key=idempotency_key).first()
    if previous is not None:
        raise ConflictError(
            "Duplicate payment request: this payment has already been processed.",
            errors={"idempotency_key": [f"Already processed as {previous.payment_number}."]},
            code="duplicate_payment",
        )
    invoice = Invoice.objects.select_for_update().get(pk=invoice.pk)
    if invoice.status == Invoice.Status.PAID:
        raise ConflictError(
            "Invoice is already fully paid.",
            errors={"invoice": [invoice.invoice_number]},
            code="invoice_already_paid",
        )
    if invoice.status == Invoice.Status.CANCELLED:
        raise InvalidTransitionError("Payments cannot be made against a cancelled invoice.")
    amount = money(amount)
    if amount <= ZERO:
        raise BusinessRuleError(
            "Payment amount must be greater than zero.", errors={"amount": ["Must be > 0."]}
        )
    balance = invoice.balance_due
    if amount > balance:
        raise BusinessRuleError(
            "Payment amount exceeds the outstanding balance.",
            errors={"amount": [f"Outstanding balance is {balance}."]},
            code="overpayment",
        )
    if method in REFERENCE_REQUIRED_METHODS and not transaction_reference:
        raise BusinessRuleError(
            f"A transaction reference is required for {method} payments.",
            errors={"transaction_reference": ["This field is required."]},
        )
    if (
        transaction_reference
        and Payment.objects.filter(
            method=method, transaction_reference=transaction_reference
        ).exists()
    ):
        raise ConflictError(
            "A payment with this transaction reference was already recorded.",
            errors={"transaction_reference": ["Duplicate transaction reference."]},
            code="duplicate_payment",
        )
    try:
        with transaction.atomic():
            payment = Payment.objects.create(
                payment_number=next_number("PAY"),
                invoice=invoice,
                patient=invoice.patient,
                amount=amount,
                method=method,
                transaction_reference=transaction_reference,
                idempotency_key=idempotency_key,
                notes=notes,
                received_by=actor,
            )
    except IntegrityError as exc:
        raise ConflictError(
            "Duplicate payment request: this payment has already been processed.",
            code="duplicate_payment",
        ) from exc

    invoice.amount_paid = money(invoice.amount_paid + amount)
    if invoice.amount_paid == invoice.total_amount:
        invoice.status = Invoice.Status.PAID
        invoice.paid_at = timezone.now()
    else:
        invoice.status = Invoice.Status.PARTIALLY_PAID
    invoice.save()
    workflow.log_activity(
        patient=invoice.patient,
        visit=invoice.visit,
        action=Action.PAYMENT_RECEIVED,
        message=f"Payment {payment.payment_number} of {amount} received ({method})",
        actor=actor,
        metadata={"payment": payment.payment_number, "amount": str(amount)},
    )
    if invoice.status == Invoice.Status.PAID:
        workflow.transition(
            invoice.visit,
            Stage.PAID,
            actor=actor,
            action=Action.PAYMENT_RECEIVED,
            message=f"Invoice {invoice.invoice_number} fully paid",
        )
    return payment
