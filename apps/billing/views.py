import django_filters
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError

from apps.accounts import roles
from apps.billing import services
from apps.billing.models import Invoice, Payment
from apps.billing.serializers import (
    InvoiceCreateSerializer,
    InvoiceItemsAddSerializer,
    InvoiceSerializer,
    InvoiceStatusSerializer,
    PaymentCreateSerializer,
    PaymentSerializer,
)
from apps.common.permissions import RolePermission
from apps.common.responses import api_response
from apps.patients.selectors import scope_to_user
from apps.workflow.models import Visit

Role = roles.Role
BILLING_READERS = roles.BILLING | {Role.RECEPTIONIST, Role.PATIENT}


class InvoiceFilter(django_filters.FilterSet):
    patient = django_filters.CharFilter(field_name="patient__patient_id", lookup_expr="iexact")

    class Meta:
        model = Invoice
        fields = ["status", "visit"]


@extend_schema(tags=["Billing & Payment"])
class InvoiceViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    """Generate invoice, add invoice items, invoice status."""

    lookup_value_regex = r"\d+"
    permission_classes = [RolePermission]
    role_permissions = {
        "list": BILLING_READERS,
        "retrieve": BILLING_READERS,
        "invoice_status": BILLING_READERS,
        "create": roles.BILLING,
        "add_items": roles.BILLING,
    }
    filterset_class = InvoiceFilter
    search_fields = ["invoice_number", "patient__patient_id"]
    ordering_fields = ["created_at", "total_amount"]
    success_messages = {"list": "Invoices retrieved successfully"}
    failure_messages = {
        "create": "Invoice generation failed",
        "add_items": "Invoice items could not be added",
    }

    def get_queryset(self):
        queryset = Invoice.objects.select_related("patient", "visit").prefetch_related("items")
        return scope_to_user(queryset, self.request.user)

    def get_serializer_class(self):
        return InvoiceCreateSerializer if self.action == "create" else InvoiceSerializer

    @extend_schema(request=InvoiceCreateSerializer, responses={201: InvoiceSerializer})
    def create(self, request, *args, **kwargs):
        serializer = InvoiceCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        if (
            not scope_to_user(Visit.objects.all(), request.user)
            .filter(pk=data["visit"].pk)
            .exists()
        ):
            raise NotFound("Visit not found.")
        invoice = services.generate_invoice(
            visit=data["visit"],
            actor=request.user,
            discount_amount=data["discount_amount"],
            notes=data["notes"],
        )
        invoice = self.get_queryset().get(pk=invoice.pk)
        return api_response(
            InvoiceSerializer(invoice).data,
            "Invoice generated successfully",
            status.HTTP_201_CREATED,
        )

    @extend_schema(request=InvoiceItemsAddSerializer, responses=InvoiceSerializer)
    @action(detail=True, methods=["post"], url_path="items")
    def add_items(self, request, pk=None):
        invoice = self.get_object()
        serializer = InvoiceItemsAddSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.add_invoice_items(
            invoice, actor=request.user, items=[dict(i) for i in serializer.validated_data["items"]]
        )
        invoice = self.get_queryset().get(pk=invoice.pk)
        return api_response(InvoiceSerializer(invoice).data, "Invoice items added successfully")

    @extend_schema(responses=InvoiceStatusSerializer)
    @action(detail=True, methods=["get"], url_path="status")
    def invoice_status(self, request, pk=None):
        invoice = self.get_object()
        data = {
            "invoice_number": invoice.invoice_number,
            "status": invoice.status,
            "total_amount": invoice.total_amount,
            "amount_paid": invoice.amount_paid,
            "balance_due": invoice.balance_due,
            "payments_count": invoice.payments.count(),
            "is_settled": invoice.status == Invoice.Status.PAID,
        }
        return api_response(InvoiceStatusSerializer(data).data, "Invoice status retrieved")


class PaymentFilter(django_filters.FilterSet):
    patient = django_filters.CharFilter(field_name="patient__patient_id", lookup_expr="iexact")
    date_from = django_filters.DateFilter(field_name="created_at", lookup_expr="date__gte")
    date_to = django_filters.DateFilter(field_name="created_at", lookup_expr="date__lte")

    class Meta:
        model = Payment
        fields = ["invoice", "method"]


@extend_schema(tags=["Billing & Payment"])
class PaymentViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    """Payment API and payment (transaction) history."""

    lookup_value_regex = r"\d+"
    permission_classes = [RolePermission]
    role_permissions = {
        "list": roles.BILLING | {Role.PATIENT},
        "retrieve": roles.BILLING | {Role.PATIENT},
        "create": roles.BILLING,
    }
    filterset_class = PaymentFilter
    search_fields = ["payment_number", "transaction_reference", "invoice__invoice_number"]
    ordering_fields = ["created_at", "amount"]
    success_messages = {"list": "Payment history retrieved successfully"}
    failure_messages = {"create": "Payment processing failed"}

    def get_queryset(self):
        queryset = Payment.objects.select_related("invoice", "patient", "received_by")
        return scope_to_user(queryset, self.request.user)

    def get_serializer_class(self):
        return PaymentCreateSerializer if self.action == "create" else PaymentSerializer

    @extend_schema(
        request=PaymentCreateSerializer,
        responses={201: PaymentSerializer},
        parameters=[
            OpenApiParameter(
                "Idempotency-Key", OpenApiTypes.STR, OpenApiParameter.HEADER, required=False
            )
        ],
    )
    def create(self, request, *args, **kwargs):
        serializer = PaymentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        key = request.headers.get("Idempotency-Key") or data.pop("idempotency_key", None)
        data.pop("idempotency_key", None)
        if not key:
            raise ValidationError(
                {"idempotency_key": ["Send an Idempotency-Key header or idempotency_key field."]}
            )
        invoice = data.pop("invoice")
        if not scope_to_user(Invoice.objects.all(), request.user).filter(pk=invoice.pk).exists():
            raise NotFound("Invoice not found.")
        payment = services.process_payment(
            invoice=invoice, actor=request.user, idempotency_key=key.strip()[:100], **data
        )
        payment = self.get_queryset().get(pk=payment.pk)
        return api_response(
            PaymentSerializer(payment).data,
            "Payment processed successfully",
            status.HTTP_201_CREATED,
        )
