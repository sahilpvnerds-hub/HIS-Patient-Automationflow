from decimal import Decimal

from rest_framework import serializers

from apps.billing.models import Invoice, InvoiceItem, Payment
from apps.patients.serializers import PatientBriefSerializer
from apps.workflow.models import Visit


class InvoiceItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = InvoiceItem
        fields = [
            "id",
            "item_type",
            "description",
            "quantity",
            "unit_price",
            "line_total",
            "source_reference",
        ]
        read_only_fields = ["id", "line_total", "source_reference"]


class InvoiceItemInputSerializer(serializers.ModelSerializer):
    unit_price = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal("0.01")
    )
    quantity = serializers.IntegerField(min_value=1, max_value=1000)

    class Meta:
        model = InvoiceItem
        fields = ["item_type", "description", "quantity", "unit_price"]


class InvoiceSerializer(serializers.ModelSerializer):
    patient = PatientBriefSerializer(read_only=True)
    visit_number = serializers.CharField(source="visit.visit_number", read_only=True)
    balance_due = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)
    items = InvoiceItemSerializer(many=True, read_only=True)

    class Meta:
        model = Invoice
        fields = [
            "id",
            "invoice_number",
            "visit",
            "visit_number",
            "patient",
            "status",
            "items",
            "subtotal",
            "discount_amount",
            "tax_amount",
            "total_amount",
            "amount_paid",
            "balance_due",
            "notes",
            "paid_at",
            "created_at",
        ]
        read_only_fields = fields


class InvoiceCreateSerializer(serializers.Serializer):
    visit = serializers.PrimaryKeyRelatedField(queryset=Visit.objects.all())
    discount_amount = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal("0.00"), default=Decimal("0.00")
    )
    notes = serializers.CharField(max_length=1000, required=False, allow_blank=True, default="")


class InvoiceItemsAddSerializer(serializers.Serializer):
    items = InvoiceItemInputSerializer(many=True, allow_empty=False)


class InvoiceStatusSerializer(serializers.Serializer):
    invoice_number = serializers.CharField()
    status = serializers.CharField()
    total_amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    amount_paid = serializers.DecimalField(max_digits=12, decimal_places=2)
    balance_due = serializers.DecimalField(max_digits=12, decimal_places=2)
    payments_count = serializers.IntegerField()
    is_settled = serializers.BooleanField()


class PaymentSerializer(serializers.ModelSerializer):
    invoice_number = serializers.CharField(source="invoice.invoice_number", read_only=True)
    patient_id = serializers.CharField(source="patient.patient_id", read_only=True)
    received_by = serializers.CharField(
        source="received_by.full_name", read_only=True, default=None
    )

    class Meta:
        model = Payment
        fields = [
            "id",
            "payment_number",
            "invoice",
            "invoice_number",
            "patient_id",
            "amount",
            "method",
            "transaction_reference",
            "status",
            "notes",
            "received_by",
            "created_at",
        ]
        read_only_fields = fields


class PaymentCreateSerializer(serializers.Serializer):
    invoice = serializers.PrimaryKeyRelatedField(queryset=Invoice.objects.all())
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    method = serializers.ChoiceField(choices=Payment.Method.choices)
    transaction_reference = serializers.CharField(
        max_length=100, required=False, allow_blank=True, default=""
    )
    idempotency_key = serializers.CharField(
        max_length=100,
        required=False,
        help_text="Unique key per payment attempt (or send the Idempotency-Key header).",
    )
    notes = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
