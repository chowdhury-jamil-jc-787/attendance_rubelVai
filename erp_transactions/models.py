
"""Company-scoped transaction models for the Rice Mill ERP.

T01: Cash Transaction drafts.
T02: Purchase/Sales drafts and product line items.
T03: Batch registration drafts and product quantities.

Documents in these models do not post financial balances or inventory.
Posting is a separate, permission-controlled workflow.
"""

from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


# ============================================================
# T01: SHARED TRANSACTION NUMBER SEQUENCE
# ============================================================

class TransactionSequence(models.Model):
    """Per-company/year sequence allocated under a company row lock."""

    id = models.BigAutoField(primary_key=True)

    company = models.ForeignKey(
        "companies.Company",
        on_delete=models.PROTECT,
        related_name="erp_transaction_sequences",
    )

    year = models.PositiveSmallIntegerField()

    kind = models.CharField(
        max_length=12,
        default="CASH",
    )

    last_number = models.PositiveBigIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("company", "year", "kind"),
                name="erp_tx_seq_company_year_kind_uniq",
            ),
        ]

    def __str__(self):
        return f"{self.company_id}:{self.kind}:{self.year}"


# ============================================================
# T01: CASH TRANSACTION
# PRESERVED FROM THE WORKING T01 IMPLEMENTATION
# ============================================================

class CashTransaction(models.Model):

    id = models.BigAutoField(primary_key=True)

    class EntryType(models.TextChoices):
        CASH = "CASH", "Cash"
        TRANSFER = "TRANSFER", "Transfer"

    class Direction(models.TextChoices):
        PAYMENT = "PAYMENT", "Payment"
        RECEIVE = "RECEIVE", "Receive"
        TRANSFER = "TRANSFER", "Transfer"

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft — not posted"
        VOID = "VOID", "Voided — not posted"

    company = models.ForeignKey(
        "companies.Company",
        on_delete=models.PROTECT,
        related_name="erp_cash_transactions",
    )

    reference = models.CharField(max_length=45)

    transaction_date = models.DateField()

    entry_type = models.CharField(
        max_length=10,
        choices=EntryType.choices,
        default=EntryType.CASH,
    )

    direction = models.CharField(
        max_length=10,
        choices=Direction.choices,
        default=Direction.PAYMENT,
    )

    account = models.ForeignKey(
        "erp_accounting.AccountInformation",
        on_delete=models.PROTECT,
        related_name="cash_transactions_primary",
    )

    transfer_account = models.ForeignKey(
        "erp_accounting.AccountInformation",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="cash_transactions_destination",
    )

    amount = models.DecimalField(
        max_digits=18,
        decimal_places=2,
    )

    description = models.TextField(blank=True)

    status = models.CharField(
        max_length=8,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
    )

    version = models.PositiveIntegerField(default=1)

    void_reason = models.CharField(
        max_length=300,
        blank=True,
    )

    voided_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    voided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="erp_cash_transactions_voided",
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="erp_cash_transactions_created",
    )

    created_by_username = models.CharField(max_length=150)
    updated_by_username = models.CharField(max_length=150)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at", "-id")

        constraints = [
            models.UniqueConstraint(
                fields=("company", "reference"),
                name="erp_tx_cash_company_ref_uniq",
            ),
        ]

        indexes = [
            models.Index(
                fields=("company", "status", "-transaction_date"),
                name="erp_tx_cash_status_date_idx",
            ),
            models.Index(
                fields=("company", "-created_at"),
                name="erp_tx_cash_created_idx",
            ),
        ]

    def __str__(self):
        return f"{self.reference} — {self.get_status_display()}"

    def clean(self):
        super().clean()
        errors = {}

        if self.company_id and self.account_id:
            from erp_accounting.models import AccountInformation

            if not AccountInformation.objects.filter(
                pk=self.account_id,
                company_id=self.company_id,
            ).exists():
                errors["account"] = (
                    "Account must belong to this company."
                )

        if self.company_id and self.transfer_account_id:
            from erp_accounting.models import AccountInformation

            if not AccountInformation.objects.filter(
                pk=self.transfer_account_id,
                company_id=self.company_id,
            ).exists():
                errors["transfer_account"] = (
                    "Destination account must belong to this company."
                )

        if self.entry_type == self.EntryType.TRANSFER:
            if self.direction != self.Direction.TRANSFER:
                errors["direction"] = (
                    "Transfer entries must use transfer direction."
                )

            if not self.transfer_account_id:
                errors["transfer_account"] = (
                    "Destination account is required for transfers."
                )

            elif self.transfer_account_id == self.account_id:
                errors["transfer_account"] = (
                    "Choose a different destination account."
                )

        elif self.entry_type == self.EntryType.CASH:
            if self.direction not in (
                self.Direction.PAYMENT,
                self.Direction.RECEIVE,
            ):
                errors["direction"] = (
                    "Cash entry must be Payment or Receive."
                )

            if self.transfer_account_id:
                errors["transfer_account"] = (
                    "Cash entry must not have a transfer destination."
                )

        if (
            self.amount is not None
            and self.amount <= Decimal("0")
        ):
            errors["amount"] = (
                "Amount must be greater than zero."
            )

        if self.description and len(self.description) > 3000:
            errors["description"] = (
                "Description must be 3,000 characters or fewer."
            )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError(
            "Transaction documents are retained for audit. "
            "Void drafts instead."
        )


# ============================================================
# T02: PURCHASE / SALES TRANSACTION HEADER
# ============================================================

class PurchaseSaleTransaction(models.Model):
    """Company-scoped Purchase/Sales document.

    Accounts, suppliers, warehouses, transport records and purchase
    orders are references to existing company master records.

    T02 documents remain drafts until a separate stock/accounting
    posting workflow is implemented and verified.
    """

    id = models.BigAutoField(primary_key=True)

    class DocumentType(models.TextChoices):
        PURCHASE = "PURCHASE", "Purchase"
        SALE = "SALE", "Sale"

    class PaymentMode(models.TextChoices):
        CASH = "CASH", "Cash"
        CREDIT = "CREDIT", "Credit"

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft - not posted"
        VOID = "VOID", "Voided - not posted"

    company = models.ForeignKey(
        "companies.Company",
        on_delete=models.PROTECT,
        related_name="erp_purchase_sale_transactions",
    )

    reference = models.CharField(max_length=45)

    document_type = models.CharField(
        max_length=8,
        choices=DocumentType.choices,
    )

    transaction_date = models.DateField()

    # Existing customer/supplier financial account
    account = models.ForeignKey(
        "erp_accounting.AccountInformation",
        on_delete=models.PROTECT,
        related_name="purchase_sale_transactions",
    )

    # Optional link to the existing Supplier Master
    supplier = models.ForeignKey(
        "companies.MasterSupplier",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="purchase_sale_transactions",
        help_text=(
            "Optional purchase supplier master; "
            "account is the financial party."
        ),
    )

    # Optional connection to an existing Purchase Order
    source_purchase_order = models.ForeignKey(
        "companies.PurchaseOrder",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="linked_purchase_sale_transactions",
        help_text="Optional link to an existing company purchase order.",
    )

    # Existing Godown / Warehouse
    godown = models.ForeignKey(
        "companies.MasterGodown",
        on_delete=models.PROTECT,
        related_name="purchase_sale_transactions",
    )

    # Existing Transport Information
    transport = models.ForeignKey(
        "erp_accounting.TransportInformation",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="purchase_sale_transactions",
    )

    payment_mode = models.CharField(
        max_length=6,
        choices=PaymentMode.choices,
        default=PaymentMode.CREDIT,
    )

    external_reference = models.CharField(
        max_length=120,
        blank=True,
    )

    subtotal = models.DecimalField(
        max_digits=20,
        decimal_places=2,
        default=Decimal("0.00"),
    )

    discount_amount = models.DecimalField(
        max_digits=20,
        decimal_places=2,
        default=Decimal("0.00"),
    )

    freight_amount = models.DecimalField(
        max_digits=20,
        decimal_places=2,
        default=Decimal("0.00"),
    )

    total = models.DecimalField(
        max_digits=20,
        decimal_places=2,
        default=Decimal("0.00"),
    )

    settlement_amount = models.DecimalField(
        max_digits=20,
        decimal_places=2,
        default=Decimal("0.00"),
        help_text=(
            "Informational draft amount; never creates a cash posting."
        ),
    )

    notes = models.TextField(blank=True)

    status = models.CharField(
        max_length=6,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
    )

    version = models.PositiveIntegerField(default=1)

    void_reason = models.CharField(
        max_length=300,
        blank=True,
    )

    voided_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    voided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="erp_purchase_sales_voided",
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="erp_purchase_sales_created",
    )

    created_by_username = models.CharField(max_length=150)
    updated_by_username = models.CharField(max_length=150)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at", "-pk")

        constraints = [
            models.UniqueConstraint(
                fields=("company", "reference"),
                name="erp_tx_ps_company_ref_uniq",
            ),
        ]

        indexes = [
            models.Index(
                fields=(
                    "company",
                    "document_type",
                    "status",
                    "-transaction_date",
                ),
                name="erp_tx_ps_type_status_idx",
            ),
            models.Index(
                fields=("company", "-created_at"),
                name="erp_tx_ps_created_idx",
            ),
        ]

    def __str__(self):
        return (
            f"{self.reference} - "
            f"{self.get_document_type_display()}"
        )

    def clean(self):
        super().clean()
        errors = {}

        # All linked records must belong to the same company.
        if self.company_id:
            from companies.models import (
                MasterGodown,
                MasterSupplier,
                PurchaseOrder,
            )
            from erp_accounting.models import (
                AccountInformation,
                TransportInformation,
            )

            checks = (
                ("account", self.account_id, AccountInformation),
                ("supplier", self.supplier_id, MasterSupplier),
                (
                    "source_purchase_order",
                    self.source_purchase_order_id,
                    PurchaseOrder,
                ),
                ("godown", self.godown_id, MasterGodown),
                ("transport", self.transport_id, TransportInformation),
            )

            for field, identifier, model in checks:
                if identifier is not None and not model.objects.filter(
                    pk=identifier,
                    company_id=self.company_id,
                ).exists():
                    errors[field] = (
                        "Select a record from the current company."
                    )

        # Only Purchase documents may link to Purchase Orders.
        if self.source_purchase_order_id:
            if self.document_type != self.DocumentType.PURCHASE:
                errors["source_purchase_order"] = (
                    "Only purchase documents may reference "
                    "a purchase order."
                )
            else:
                from companies.models import PurchaseOrder

                purchase_order = PurchaseOrder.objects.filter(
                    pk=self.source_purchase_order_id,
                    company_id=self.company_id,
                ).values(
                    "godown_id",
                    "supplier_id",
                ).first()

                if purchase_order:
                    if self.godown_id != purchase_order["godown_id"]:
                        errors["godown"] = (
                            "Godown must match the linked purchase order."
                        )

                    if (
                        self.supplier_id is not None
                        and self.supplier_id != purchase_order["supplier_id"]
                    ):
                        errors["supplier"] = (
                            "Supplier must match the linked purchase order."
                        )

        # Monetary values cannot be negative.
        money_fields = (
            "subtotal",
            "discount_amount",
            "freight_amount",
            "total",
            "settlement_amount",
        )

        for field in money_fields:
            amount = getattr(self, field)

            if amount is not None and amount < 0:
                errors[field] = "Amount cannot be negative."

        if (
            self.subtotal is not None
            and self.discount_amount is not None
            and self.discount_amount > self.subtotal
        ):
            errors["discount_amount"] = (
                "Discount exceeds the subtotal."
            )

        # Draft document total must remain mathematically consistent.
        if (
            not any(
                key in errors
                for key in (
                    "subtotal",
                    "discount_amount",
                    "freight_amount",
                    "total",
                )
            )
            and all(
                getattr(self, key) is not None
                for key in (
                    "subtotal",
                    "discount_amount",
                    "freight_amount",
                    "total",
                )
            )
        ):
            expected_total = (
                self.subtotal
                - self.discount_amount
                + self.freight_amount
            )

            if self.total != expected_total:
                errors["total"] = (
                    "Total must equal subtotal - discount + freight."
                )

        if (
            self.settlement_amount is not None
            and self.total is not None
            and self.settlement_amount > self.total
        ):
            errors["settlement_amount"] = (
                "Draft settlement exceeds the total."
            )

        # Protect issued document identity.
        if self.pk:
            previous = type(self).objects.filter(
                pk=self.pk,
            ).values(
                "company_id",
                "document_type",
                "reference",
                "transaction_date",
                "status",
            ).first()

            if previous:
                if previous["company_id"] != self.company_id:
                    errors["company"] = (
                        "The company cannot be changed."
                    )

                if previous["document_type"] != self.document_type:
                    errors["document_type"] = (
                        "The document type cannot be changed."
                    )

                if previous["reference"] != self.reference:
                    errors["reference"] = (
                        "The issued reference cannot be changed."
                    )

                if (
                    previous["transaction_date"]
                    and self.transaction_date
                    and previous["transaction_date"].year
                    != self.transaction_date.year
                ):
                    errors["transaction_date"] = (
                        "The issued reference year cannot change."
                    )

                if previous["status"] == self.Status.VOID:
                    errors["status"] = (
                        "A void document cannot be modified."
                    )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError(
            "Purchase/Sale documents must be voided, not deleted."
        )


# ============================================================
# T02: PURCHASE / SALES LINE ITEMS
# ============================================================

class PurchaseSaleLine(models.Model):
    """Product line linked to an existing MasterProduct.

    Quantity units are recorded without assuming an undocumented
    Bag/Mon/Kg conversion. No stock posting is performed.
    """

    id = models.BigAutoField(primary_key=True)

    class QuantityUnit(models.TextChoices):
        PRODUCT = "PRODUCT", "Product unit"
        BAG = "BAG", "Bag"
        MON = "MON", "Mon"

    document = models.ForeignKey(
        PurchaseSaleTransaction,
        on_delete=models.CASCADE,
        related_name="lines",
    )

    product = models.ForeignKey(
        "companies.MasterProduct",
        on_delete=models.PROTECT,
        related_name="purchase_sale_lines",
    )

    product_name = models.CharField(
        max_length=180,
        blank=True,
    )

    product_code = models.CharField(
        max_length=90,
        blank=True,
    )

    unit_name = models.CharField(
        max_length=80,
        blank=True,
    )

    quantity_unit = models.CharField(
        max_length=7,
        choices=QuantityUnit.choices,
        default=QuantityUnit.PRODUCT,
    )

    quantity = models.DecimalField(
        max_digits=18,
        decimal_places=3,
    )

    rate = models.DecimalField(
        max_digits=18,
        decimal_places=4,
    )

    discount_amount = models.DecimalField(
        max_digits=20,
        decimal_places=2,
        default=Decimal("0.00"),
    )

    line_total = models.DecimalField(
        max_digits=20,
        decimal_places=2,
        default=Decimal("0.00"),
    )

    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("sort_order", "pk")

        indexes = [
            models.Index(
                fields=("document", "sort_order"),
                name="erp_tx_ps_line_order_idx",
            ),
        ]

    def __str__(self):
        return f"{self.product_code} x {self.quantity}"

    def clean(self):
        super().clean()
        errors = {}

        # Product and parent document must be in the same company.
        if self.document_id and self.product_id:
            from companies.models import MasterProduct

            document = PurchaseSaleTransaction.objects.filter(
                pk=self.document_id,
            ).values(
                "company_id",
                "status",
            ).first()

            if document is None:
                errors["document"] = (
                    "Transaction does not exist."
                )

            elif document["status"] != PurchaseSaleTransaction.Status.DRAFT:
                errors["document"] = (
                    "Only draft documents can be edited."
                )

            elif not MasterProduct.objects.filter(
                pk=self.product_id,
                company_id=document["company_id"],
            ).exists():
                errors["product"] = (
                    "Product must belong to this company."
                )

        if self.quantity is not None and self.quantity <= 0:
            errors["quantity"] = (
                "Quantity must be greater than zero."
            )

        if self.rate is not None and self.rate < 0:
            errors["rate"] = (
                "Rate cannot be negative."
            )

        if (
            self.discount_amount is not None
            and self.discount_amount < 0
        ):
            errors["discount_amount"] = (
                "Discount cannot be negative."
            )

        # Calculate line amount consistently using decimal arithmetic.
        if (
            self.quantity is not None
            and self.quantity > 0
            and self.rate is not None
            and self.rate >= 0
            and self.discount_amount is not None
            and self.discount_amount >= 0
        ):
            gross = (
                self.quantity * self.rate
            ).quantize(
                Decimal("0.01"),
                rounding=ROUND_HALF_UP,
            )

            if self.discount_amount > gross:
                errors["discount_amount"] = (
                    "Line discount exceeds the gross amount."
                )

            elif self.line_total != gross - self.discount_amount:
                errors["line_total"] = (
                    "Line total does not match "
                    "quantity, rate and discount."
                )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if (
            self.quantity is not None
            and self.rate is not None
            and self.discount_amount is not None
        ):
            gross = (
                self.quantity * self.rate
            ).quantize(
                Decimal("0.01"),
                rounding=ROUND_HALF_UP,
            )

            self.line_total = gross - self.discount_amount

        # Preserve product information as transaction snapshots.
        if self.product_id and (
            not self.product_name
            or not self.product_code
            or not self.unit_name
        ):
            product = self.product

            if not self.product_name:
                self.product_name = product.name

            if not self.product_code:
                self.product_code = product.code

            if not self.unit_name:
                if self.quantity_unit == self.QuantityUnit.BAG:
                    self.unit_name = "Bag"

                elif self.quantity_unit == self.QuantityUnit.MON:
                    self.unit_name = "Mon"

                else:
                    self.unit_name = (
                        product.unit.symbol or product.unit.name
                    )

        self.full_clean()
        return super().save(*args, **kwargs)


# ============================================================
# T03: BATCH TRANSACTION — DRAFT HEADER
# ============================================================

class BatchTransaction(models.Model):
    """Register a company batch without posting stock or financial movements.

    This is a neutral batch register. Production yields, bag/mon/kg conversions,
    cost allocations and inventory postings require separately approved rules.
    """

    id = models.BigAutoField(primary_key=True)

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft - not posted"
        VOID = "VOID", "Voided - not posted"

    company = models.ForeignKey(
        "companies.Company",
        on_delete=models.PROTECT,
        related_name="erp_batch_transactions",
    )

    reference = models.CharField(max_length=45)

    batch_date = models.DateField()

    batch_label = models.CharField(
        max_length=120,
        blank=True,
        help_text="Optional mill or external batch identifier.",
    )

    godown = models.ForeignKey(
        "companies.MasterGodown",
        on_delete=models.PROTECT,
        related_name="erp_batch_transactions",
    )

    notes = models.TextField(blank=True)

    status = models.CharField(
        max_length=6,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
    )

    version = models.PositiveIntegerField(default=1)

    void_reason = models.CharField(
        max_length=300,
        blank=True,
    )

    voided_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    voided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="erp_batch_transactions_voided",
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="erp_batch_transactions_created",
    )

    created_by_username = models.CharField(max_length=150)
    updated_by_username = models.CharField(max_length=150)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at", "-pk")

        constraints = [
            models.UniqueConstraint(
                fields=("company", "reference"),
                name="erp_tx_batch_company_ref_uniq",
            ),
        ]

        indexes = [
            models.Index(
                fields=("company", "status", "-batch_date"),
                name="erp_tx_batch_status_date_idx",
            ),
            models.Index(
                fields=("company", "-created_at"),
                name="erp_tx_batch_created_idx",
            ),
        ]

    def __str__(self):
        return f"{self.reference} - {self.get_status_display()}"

    def clean(self):
        super().clean()
        errors = {}

        if self.company_id and self.godown_id:
            from companies.models import MasterGodown

            if not MasterGodown.objects.filter(
                pk=self.godown_id,
                company_id=self.company_id,
            ).exists():
                errors["godown"] = (
                    "Godown must belong to this company."
                )

        if len(self.notes or "") > 3000:
            errors["notes"] = (
                "Notes must be 3,000 characters or fewer."
            )

        if (
            self.status == self.Status.VOID
            and not 3 <= len(
                (self.void_reason or "").strip()
            ) <= 300
        ):
            errors["void_reason"] = (
                "Enter a void reason (3-300 characters)."
            )

        # Protect document identity after issuance.
        if self.pk:
            previous = type(self).objects.filter(
                pk=self.pk,
            ).values(
                "company_id",
                "reference",
                "batch_date",
                "status",
            ).first()

            if previous:
                if previous["company_id"] != self.company_id:
                    errors["company"] = (
                        "The company cannot be changed."
                    )

                if previous["reference"] != self.reference:
                    errors["reference"] = (
                        "The issued reference cannot be changed."
                    )

                if (
                    previous["batch_date"]
                    and self.batch_date
                    and previous["batch_date"].year
                    != self.batch_date.year
                ):
                    errors["batch_date"] = (
                        "The issued reference year cannot change."
                    )

                if previous["status"] == self.Status.VOID:
                    errors["status"] = (
                        "A void batch cannot be modified."
                    )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError(
            "Batch documents are retained for audit. Void instead."
        )


# ============================================================
# T03: BATCH TRANSACTION — PRODUCT LINES
# ============================================================

class BatchLine(models.Model):
    """A recorded product and quantity in its original product unit.

    Entries are NOT stock receipts, issues or production conversions.
    Product name/code/unit are frozen when a product is first selected.
    """

    id = models.BigAutoField(primary_key=True)

    batch = models.ForeignKey(
        BatchTransaction,
        on_delete=models.CASCADE,
        related_name="lines",
    )

    product = models.ForeignKey(
        "companies.MasterProduct",
        on_delete=models.PROTECT,
        related_name="erp_batch_lines",
    )

    product_name = models.CharField(
        max_length=180,
        blank=True,
    )

    product_code = models.CharField(
        max_length=90,
        blank=True,
    )

    unit_name = models.CharField(
        max_length=80,
        blank=True,
    )

    quantity = models.DecimalField(
        max_digits=20,
        decimal_places=3,
    )

    line_note = models.CharField(
        max_length=255,
        blank=True,
    )

    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("sort_order", "pk")

        indexes = [
            models.Index(
                fields=("batch", "sort_order"),
                name="erp_tx_batch_line_order_idx",
            ),
        ]

    def __str__(self):
        return (
            f"{self.product_name or self.product_id} "
            f"x {self.quantity}"
        )

    def clean(self):
        super().clean()
        errors = {}

        if (
            self.quantity is not None
            and self.quantity <= Decimal("0")
        ):
            errors["quantity"] = (
                "Quantity must be greater than zero."
            )

        if self.batch_id:
            batch_data = BatchTransaction.objects.filter(
                pk=self.batch_id,
            ).values(
                "company_id",
                "status",
            ).first()

            if batch_data is None:
                errors["batch"] = (
                    "Batch does not exist."
                )

            else:
                if (
                    batch_data["status"]
                    != BatchTransaction.Status.DRAFT
                ):
                    errors["batch"] = (
                        "Only draft batch lines can be edited."
                    )

                if self.product_id:
                    from companies.models import MasterProduct

                    if not MasterProduct.objects.filter(
                        pk=self.product_id,
                        company_id=batch_data["company_id"],
                    ).exists():
                        errors["product"] = (
                            "Product must belong to the batch company."
                        )

        if self.pk:
            previous = type(self).objects.filter(
                pk=self.pk,
            ).values(
                "batch_id",
            ).first()

            if previous and previous["batch_id"] != self.batch_id:
                errors["batch"] = (
                    "The parent batch cannot be changed."
                )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        # Preserve snapshots of product information.
        # Refresh snapshots only if the line's product changes.
        if self.product_id:
            from companies.models import MasterProduct

            product = MasterProduct.objects.select_related(
                "unit",
            ).filter(
                pk=self.product_id,
            ).first()

            if product is not None:
                previous_product_id = None

                if self.pk:
                    previous_product_id = type(self).objects.filter(
                        pk=self.pk,
                    ).values_list(
                        "product_id",
                        flat=True,
                    ).first()

                if (
                    not self.pk
                    or previous_product_id != self.product_id
                ):
                    self.product_name = product.name
                    self.product_code = product.code or ""
                    self.unit_name = (
                        product.unit.symbol or product.unit.name
                    )

        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if (
            self.batch_id
            and BatchTransaction.objects.filter(
                pk=self.batch_id,
                status=BatchTransaction.Status.VOID,
            ).exists()
        ):
            raise ValueError(
                "Voided batch lines cannot be deleted."
            )

        return super().delete(*args, **kwargs)


# ============================================================
# T04: PURCHASE MON RATE - DRAFT HEADER
# ============================================================

class PurchaseMonTransaction(models.Model):
    """Purchase draft priced using explicitly entered quantities in Mon.

    The draft total is the sum of the rounded line amounts. The service
    must calculate it from validated lines within the same atomic write.
    No kg/Bag conversion, rate fixing, payment or inventory posting is
    performed here. These require separately approved business rules.
    """

    id = models.BigAutoField(primary_key=True)

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft - not posted"
        VOID = "VOID", "Voided - not posted"

    company = models.ForeignKey(
        "companies.Company",
        on_delete=models.PROTECT,
        related_name="erp_purchase_mon_transactions",
    )
    reference = models.CharField(max_length=45)
    purchase_date = models.DateField()

    account = models.ForeignKey(
        "erp_accounting.AccountInformation",
        on_delete=models.PROTECT,
        related_name="purchase_mon_transactions",
    )
    supplier = models.ForeignKey(
        "companies.MasterSupplier",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="purchase_mon_transactions",
    )
    godown = models.ForeignKey(
        "companies.MasterGodown",
        on_delete=models.PROTECT,
        related_name="purchase_mon_transactions",
    )
    transport = models.ForeignKey(
        "erp_accounting.TransportInformation",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="purchase_mon_transactions",
    )
    external_reference = models.CharField(max_length=120, blank=True)
    total_amount = models.DecimalField(
        max_digits=20,
        decimal_places=2,
        default=Decimal("0.00"),
        editable=False,
        help_text="Sum of persisted line amounts; calculated by the draft service.",
    )
    notes = models.TextField(blank=True)

    status = models.CharField(
        max_length=6,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
    )
    version = models.PositiveIntegerField(default=1)
    void_reason = models.CharField(max_length=300, blank=True)
    voided_at = models.DateTimeField(null=True, blank=True)
    voided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="erp_purchase_mon_transactions_voided",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="erp_purchase_mon_transactions_created",
    )
    created_by_username = models.CharField(max_length=150)
    updated_by_username = models.CharField(max_length=150)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at", "-pk")
        constraints = [
            models.UniqueConstraint(
                fields=("company", "reference"),
                name="erp_tx_pm_company_ref_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=("company", "status", "-purchase_date"),
                name="erp_tx_pm_status_date_idx",
            ),
            models.Index(
                fields=("company", "-created_at"),
                name="erp_tx_pm_created_idx",
            ),
        ]

    def __str__(self):
        return f"{self.reference} - {self.get_status_display()}"

    def clean(self):
        super().clean()
        errors = {}

        if self.company_id:
            from companies.models import MasterGodown, MasterSupplier
            from erp_accounting.models import (
                AccountInformation,
                TransportInformation,
            )

            for field, identifier, model in (
                ("account", self.account_id, AccountInformation),
                ("supplier", self.supplier_id, MasterSupplier),
                ("godown", self.godown_id, MasterGodown),
                ("transport", self.transport_id, TransportInformation),
            ):
                if identifier is not None and not model.objects.filter(
                    pk=identifier,
                    company_id=self.company_id,
                ).exists():
                    errors[field] = "Select a record from the current company."

        # Validate derived amount even though it is excluded from ModelForms.
        try:
            amount = self._meta.get_field("total_amount").clean(
                self.total_amount, self
            )
        except ValidationError:
            errors["__all__"] = "Purchase total exceeds the supported amount or is invalid."
        else:
            if amount < Decimal("0"):
                errors["__all__"] = "Purchase total cannot be negative."

        if len(self.notes or "") > 3000:
            errors["notes"] = "Notes must be 3,000 characters or fewer."

        if self.status == self.Status.VOID:
            if not 3 <= len((self.void_reason or "").strip()) <= 300:
                errors["void_reason"] = "Enter a void reason (3-300 characters)."
            if not self.voided_at:
                errors["voided_at"] = "Voiding requires a timestamp."
            if not self.voided_by_id:
                errors["voided_by"] = "Voiding requires a user."
        elif self.status == self.Status.DRAFT:
            if self.void_reason or self.voided_at or self.voided_by_id:
                errors["__all__"] = "A draft cannot contain void metadata."

        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).values(
                "company_id", "reference", "purchase_date", "status",
                "total_amount", "account_id", "supplier_id", "godown_id",
                "transport_id", "external_reference", "notes",
            ).first()
            if previous:
                if previous["company_id"] != self.company_id:
                    errors["company"] = "The company cannot be changed."
                if previous["reference"] != self.reference:
                    errors["reference"] = "The issued reference cannot be changed."
                if (
                    previous["purchase_date"]
                    and hasattr(self.purchase_date, "year")
                    and previous["purchase_date"].year != self.purchase_date.year
                ):
                    errors["purchase_date"] = "The issued reference year cannot change."
                if previous["status"] == self.Status.VOID:
                    errors["status"] = "A void purchase cannot be modified."
                elif self.status == self.Status.VOID:
                    # Voiding changes status/audit metadata, not purchase data.
                    immutable_fields = (
                        "purchase_date", "total_amount", "account_id",
                        "supplier_id", "godown_id", "transport_id",
                        "external_reference", "notes",
                    )
                    if any(previous[field] != getattr(self, field)
                           for field in immutable_fields):
                        errors["__all__"] = "Purchase data cannot change while voiding."
        elif self.status == self.Status.VOID:
            errors["status"] = "New purchases must be created as drafts."

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Purchase Mon documents must be voided, not deleted.")


# ============================================================
# T04: PURCHASE MON RATE - PRODUCT LINES
# ============================================================

class PurchaseMonLine(models.Model):
    """One product purchased at a rate per Mon, with historical snapshots.

    Quantity is already expressed in Mon. This model does not infer a
    conversion factor from the product's stock unit or from bag counts.
    """

    id = models.BigAutoField(primary_key=True)
    document = models.ForeignKey(
        PurchaseMonTransaction,
        on_delete=models.CASCADE,
        related_name="lines",
    )
    product = models.ForeignKey(
        "companies.MasterProduct",
        on_delete=models.PROTECT,
        related_name="purchase_mon_lines",
    )
    product_name = models.CharField(max_length=180, blank=True, editable=False)
    product_code = models.CharField(max_length=90, blank=True, editable=False)
    unit_name = models.CharField(
        max_length=80,
        default="Mon",
        editable=False,
        help_text="Purchase pricing unit, not a stock unit conversion.",
    )
    quantity_mon = models.DecimalField(max_digits=18, decimal_places=3)
    rate_per_mon = models.DecimalField(max_digits=18, decimal_places=4)
    line_total = models.DecimalField(
        max_digits=20,
        decimal_places=2,
        default=Decimal("0.00"),
        editable=False,
    )
    line_note = models.CharField(max_length=255, blank=True)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("sort_order", "pk")
        indexes = [
            models.Index(
                fields=("document", "sort_order"),
                name="erp_tx_pm_line_order_idx",
            ),
        ]

    def __str__(self):
        return f"{self.product_name or self.product_id} x {self.quantity_mon} Mon"

    def calculate_amount(self):
        """Validate inputs and return an exact, two-decimal line amount."""
        from decimal import localcontext

        errors = {}
        values = {}
        for name in ("quantity_mon", "rate_per_mon"):
            try:
                values[name] = self._meta.get_field(name).clean(
                    getattr(self, name), self
                )
            except ValidationError as error:
                errors[name] = error.messages

        if "quantity_mon" in values and values["quantity_mon"] <= 0:
            errors["quantity_mon"] = "Quantity in Mon must be greater than zero."
        if "rate_per_mon" in values and values["rate_per_mon"] <= 0:
            errors["rate_per_mon"] = "Rate per Mon must be greater than zero."
        if errors:
            raise ValidationError(errors)

        # Two 18-digit operands can exceed the default decimal precision.
        with localcontext() as context:
            context.prec = 50
            amount = (values["quantity_mon"] * values["rate_per_mon"]).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )

        try:
            self._meta.get_field("line_total").clean(amount, self)
        except ValidationError as error:
            raise ValidationError(
                "Line amount exceeds the supported monetary precision."
            ) from error
        return amount

    def clean(self):
        super().clean()
        errors = {}

        # ModelForms for new inline rows have an unsaved parent; the formset
        # must also validate that its selected products belong to the company.
        if self.document_id:
            from companies.models import MasterProduct

            document = PurchaseMonTransaction.objects.filter(
                pk=self.document_id,
            ).values("company_id", "status").first()
            if document is None:
                errors["document"] = "Purchase document does not exist."
            elif document["status"] != PurchaseMonTransaction.Status.DRAFT:
                errors["document"] = "Only draft purchase lines can be edited."
            elif self.product_id and not MasterProduct.objects.filter(
                pk=self.product_id,
                company_id=document["company_id"],
            ).exists():
                errors["product"] = "Product must belong to the purchase company."

        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).values(
                "document_id",
            ).first()
            if previous and previous["document_id"] != self.document_id:
                errors["document"] = "The parent purchase cannot be changed."

        try:
            self.line_total = self.calculate_amount()
        except ValidationError as error:
            if hasattr(error, "message_dict"):
                errors.update(error.message_dict)
            else:
                errors["__all__"] = error.messages

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        from companies.models import MasterProduct

        previous = None
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).values(
                "product_id", "product_name", "product_code",
            ).first()
        if self.product_id:
            if previous and previous["product_id"] == self.product_id:
                self.product_name = previous["product_name"]
                self.product_code = previous["product_code"]
            else:
                product = MasterProduct.objects.filter(pk=self.product_id).first()
                if product is not None:
                    self.product_name = product.name
                    self.product_code = product.code or ""

        self.unit_name = "Mon"
        self.line_total = self.calculate_amount()
        self.full_clean()

        # Partial writes must not persist quantity/rate without their amount,
        # or a changed product without its corresponding snapshots.
        if kwargs.get("update_fields") is not None:
            fields = set(kwargs["update_fields"])
            if not fields:
                return super().save(*args, **kwargs)
            # Persist the complete validated row for consistency. The service
            # uses locked drafts and ordinary full-row saves.
            raise ValueError("Purchase Mon lines require a full save; omit update_fields.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.document_id and PurchaseMonTransaction.objects.filter(
            pk=self.document_id,
            status=PurchaseMonTransaction.Status.VOID,
        ).exists():
            raise ValueError("Voided purchase lines cannot be deleted.")
        return super().delete(*args, **kwargs)


# ============================================================
# T05-T27: SHARED TRANSACTION ARCHITECTURE
# ============================================================
# Existing T01-T04 models above are intentionally unchanged. The remaining
# registers share one typed document and one typed line table. The kind is
# immutable after issuance. No JSON/EAV storage is used for core amounts,
# quantities or master references. Drafts are not actual stock or ledger posts.
# The service layer must lock the company/document, validate the entire set
# of lines, recompute totals, allocate a reference, enforce permissions and
# record the audit event within a single atomic transaction.

from decimal import localcontext

from django.core.validators import MinValueValidator, MaxValueValidator


class TransactionKind(models.TextChoices):
    RATE_FIX = "RATE_FIX", "Post Purchase Rate Fixing"           # T05
    LABOUR = "LABOUR", "Labour Transaction"                     # T06
    BAG_PURCHASE = "BAG_PURCHASE", "Purchase Bag Rate"           # T07
    SERIAL_SALE = "SERIAL_SALE", "Serial Wise Sales"             # T08
    WAREHOUSE = "WAREHOUSE", "Purchase/Sales Warehouse"         # T09
    PROD_OLD = "PROD_OLD", "Old Production"                      # T10
    PROD_FORM = "PROD_FORM", "Production Form"                   # T11
    PROD_SERIAL = "PROD_SERIAL", "Serial Wise Production"        # T12
    PROD_IO = "PROD_IO", "Input / Output"                        # T13
    PROD_MULTI = "PROD_MULTI", "Multi Input Production"         # T14
    PROD_FACTOR = "PROD_FACTOR", "Production Factor"            # T15
    PROD_FACTORIZED = "PROD_FACTORIZED", "Factorized Production" # T16
    SALES_ORDER = "SALES_ORDER", "Sales Order"                   # T17
    DELIVERY_ORDER = "DELIVERY_ORDER", "Delivery Order"         # T17
    # T17 Purchase Order uses companies.PurchaseOrder and its existing lines.
    TRANSFER = "TRANSFER", "Godown Transfer"                     # T18
    TRANSPORT_OIL = "TRANSPORT_OIL", "Transport Oil"             # T19
    GATE_RECEIVE = "GATE_RECEIVE", "Gate Receive"                 # T20
    GATE_PASS = "GATE_PASS", "Gate Pass"                         # T21
    SCALE = "SCALE", "Scale / Weighment"                         # T22
    DELIVERY = "DELIVERY", "Delivery Register"                   # T23
    PROFIT = "PROFIT", "Profit Distribution"                    # T24
    PAYMENT = "PAYMENT", "Payment Schedule"                      # T25
    CHEQUE = "CHEQUE", "Advanced Cheque"                         # T25
    RATE_UPDATE = "RATE_UPDATE", "Product / Stock Rate Update"  # T26
    COMMISSION = "COMMISSION", "Customer Commission / Discount" # T27
    # T25 Cash/Inventory authorization: TransactionAuthorization below.


# TransactionSequence.kind currently has max_length=12. Keep all new
# sequence keys within that limit without altering the deployed sequence.
TRANSACTION_SEQUENCE_KEYS = {
    TransactionKind.RATE_FIX: "RATE_FIX",
    TransactionKind.LABOUR: "LABOUR",
    TransactionKind.BAG_PURCHASE: "BAG_PURCHASE",
    TransactionKind.SERIAL_SALE: "SERIAL_SALE",
    TransactionKind.WAREHOUSE: "WAREHOUSE",
    TransactionKind.PROD_OLD: "PROD_OLD",
    TransactionKind.PROD_FORM: "PROD_FORM",
    TransactionKind.PROD_SERIAL: "PROD_SERIAL",
    TransactionKind.PROD_IO: "PROD_IO",
    TransactionKind.PROD_MULTI: "PROD_MULTI",
    TransactionKind.PROD_FACTOR: "PROD_FACTOR",
    TransactionKind.PROD_FACTORIZED: "PROD_FACTZD",
    TransactionKind.SALES_ORDER: "SALES_ORDER",
    TransactionKind.DELIVERY_ORDER: "DELIV_ORDER",
    TransactionKind.TRANSFER: "TRANSFER",
    TransactionKind.TRANSPORT_OIL: "TRANSP_OIL",
    TransactionKind.GATE_RECEIVE: "GATE_RECEIVE",
    TransactionKind.GATE_PASS: "GATE_PASS",
    TransactionKind.SCALE: "SCALE",
    TransactionKind.DELIVERY: "DELIVERY",
    TransactionKind.PROFIT: "PROFIT",
    TransactionKind.PAYMENT: "PAYMENT",
    TransactionKind.CHEQUE: "CHEQUE",
    TransactionKind.RATE_UPDATE: "RATE_UPDATE",
    TransactionKind.COMMISSION: "COMMISSION",
}
POSTING_PLAN_SEQUENCE_KEY = "POST_PLAN"
POSTING_PLAN_REFERENCE_PREFIX = "PP"

TRANSACTION_REFERENCE_PREFIXES = dict(zip(TransactionKind.values, (
    "RF", "LB", "PB", "SS", "WH", "OP", "PF", "SP", "IO", "MP",
    "FT", "FP", "SO", "DO", "GT", "TO", "GR", "GP", "SC", "DR",
    "PD", "PS", "CH", "RU", "CD",
)))

PRODUCTION_KINDS = frozenset((
    TransactionKind.PROD_OLD, TransactionKind.PROD_FORM,
    TransactionKind.PROD_SERIAL, TransactionKind.PROD_IO,
    TransactionKind.PROD_MULTI, TransactionKind.PROD_FACTORIZED,
))
TRADE_KINDS = frozenset((
    TransactionKind.BAG_PURCHASE, TransactionKind.SERIAL_SALE,
    TransactionKind.WAREHOUSE, TransactionKind.SALES_ORDER,
    TransactionKind.DELIVERY_ORDER,
))

ZERO = Decimal("0")
MONEY_STEP = Decimal("0.01")


def _tx_decimal(*, digits=20, places=2, optional=False, nonnegative=True,
                editable=True, default=None):
    options = dict(max_digits=digits, decimal_places=places,
                   null=optional, blank=optional, editable=editable)
    if nonnegative:
        options["validators"] = [MinValueValidator(ZERO)]
    if default is not None:
        options["default"] = default
    elif not optional:
        options["default"] = ZERO
    return models.DecimalField(**options)


def _tx_fk(model, *, optional=True):
    # A '+' reverse relation avoids collisions across shared workflow models.
    return models.ForeignKey(model, on_delete=models.PROTECT,
                             null=optional, blank=optional, related_name="+")


def _tx_money(value):
    with localcontext() as ctx:
        ctx.prec = 64
        return value.quantize(MONEY_STEP, rounding=ROUND_HALF_UP)


def _tx_number(value):
    """Return a finite Decimal or None, including during invalid form cleaning."""
    try:
        result = Decimal(str(value))
    except (TypeError, ValueError, ArithmeticError):
        return None
    return result if result.is_finite() else None


def _tx_product_amount(quantity, rate):
    with localcontext() as ctx:
        ctx.prec = 64
        return _tx_money(quantity * rate)


def _tx_check_company(instance, fields, company_id, errors):
    if not company_id:
        return
    for field in fields:
        identifier = getattr(instance, field + "_id", None)
        if identifier is None:
            continue
        target = instance._meta.get_field(field).remote_field.model
        if not target._default_manager.filter(pk=identifier, company_id=company_id).exists():
            errors[field] = "Select a record from the current company."


def _tx_require(instance, fields, errors):
    for field in fields:
        value = getattr(instance, field + "_id", None) if instance._meta.get_field(field).is_relation else getattr(instance, field)
        if value is None or (isinstance(value, str) and not value.strip()):
            errors[field] = "This field is required for this transaction type."


def _tx_positive(instance, fields, errors):
    for field in fields:
        value = _tx_number(getattr(instance, field))
        if value is None or value <= ZERO:
            errors[field] = "Enter a value greater than zero."


def _tx_validate_derived(instance, fields, errors):
    for name in fields:
        try:
            instance._meta.get_field(name).clean(getattr(instance, name), instance)
        except ValidationError as exc:
            errors["__all__"] = [f"{name}: {message}" for message in exc.messages]
            return


class TransactionDraftStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft - not posted"
    VOID = "VOID", "Voided - not posted"


class TransactionDraftBase(models.Model):
    """Reusable identity, audit and draft/void guards for new registers.

    The owning service must enforce row locks and optimistic versions.
    QuerySet.update/delete and bulk operations bypass model methods; do not
    expose these write paths for transaction records.
    """
    id = models.BigAutoField(primary_key=True)
    company = _tx_fk("companies.Company", optional=False)
    reference = models.CharField(max_length=45)
    transaction_date = models.DateField()
    status = models.CharField(max_length=6, choices=TransactionDraftStatus.choices,
                              default=TransactionDraftStatus.DRAFT, db_index=True)
    version = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    external_reference = models.CharField(max_length=120, blank=True)
    notes = models.TextField(blank=True, max_length=3000)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name="+")
    voided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                  null=True, blank=True, related_name="+")
    created_by_username = models.CharField(max_length=150)
    updated_by_username = models.CharField(max_length=150)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    void_reason = models.CharField(max_length=300, blank=True)
    voided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        abstract = True

    def clean(self):
        super().clean()
        errors = {}
        if self.status == TransactionDraftStatus.VOID:
            if not 3 <= len((self.void_reason or "").strip()) <= 300:
                errors["void_reason"] = "Enter a void reason (3-300 characters)."
            if not self.voided_at or not self.voided_by_id:
                errors["__all__"] = "Voiding requires a user and timestamp."
        elif self.void_reason or self.voided_at or self.voided_by_id:
            errors["__all__"] = "A draft cannot contain void metadata."
        if self.pk:
            previous = type(self)._default_manager.filter(pk=self.pk).first()
            if previous:
                for field in ("company_id", "reference", "created_by_id", "created_by_username"):
                    if getattr(previous, field) != getattr(self, field):
                        errors["__all__"] = "Issued document identity cannot change."
                if (previous.transaction_date and hasattr(self.transaction_date, "year")
                        and previous.transaction_date.year != self.transaction_date.year):
                    errors["transaction_date"] = "The issued reference year cannot change."
                if previous.status == TransactionDraftStatus.VOID:
                    errors["status"] = "A void document cannot be modified."
                elif self.status == TransactionDraftStatus.VOID:
                    permitted = {"status", "void_reason", "voided_at", "voided_by",
                                 "updated_by_username", "updated_at", "version"}
                    if any(getattr(previous, f.attname) != getattr(self, f.attname)
                           for f in self._meta.concrete_fields if f.name not in permitted):
                        errors["__all__"] = "Document data cannot change while voiding."
        elif self.status != TransactionDraftStatus.DRAFT:
            errors["status"] = "New documents must be created as drafts."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if kwargs.get("update_fields") is not None:
            raise ValueError("Transaction documents require a full validated save.")
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Transaction documents are retained for audit. Void instead.")


class LabourWorkRate(models.Model):
    """T06: Company-specific labour rate catalogue, independent of payroll."""
    id = models.BigAutoField(primary_key=True)
    company = _tx_fk("companies.Company", optional=False)
    work_name = models.CharField(max_length=200)
    unit_name = models.CharField(max_length=80)
    rate = _tx_decimal(digits=18, places=4)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name="+")
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("work_name", "pk")
        constraints = [models.UniqueConstraint(fields=("company", "work_name", "unit_name"),
                                                name="erp_tx_work_rate_uniq")]
        indexes = [models.Index(fields=("company", "is_active", "work_name"),
                                name="erp_tx_work_rate_lookup")]

    def __str__(self):
        return self.work_name

    def clean(self):
        super().clean()
        if self.pk and type(self).objects.filter(pk=self.pk).exclude(company_id=self.company_id).exists():
            raise ValidationError({"company": "The company cannot be changed."})

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Deactivate labour rates instead of deleting them.")


class TransactionDocument(TransactionDraftBase):
    """Typed shared header for T05-T27; no side effects on existing masters."""
    class Direction(models.TextChoices):
        PURCHASE = "PURCHASE", "Purchase"
        SALE = "SALE", "Sale"
        INPUT = "INPUT", "Input"
        OUTPUT = "OUTPUT", "Output"
        BOTH = "BOTH", "Input and output"
        RECEIVE = "RECEIVE", "Receive"
        ISSUE = "ISSUE", "Issue / pay"

    class PaymentMode(models.TextChoices):
        CASH = "CASH", "Cash"
        CREDIT = "CREDIT", "Credit"

    class ChequeType(models.TextChoices):
        ACCOUNT_PAYEE = "ACCOUNT_PAYEE", "Account payee"
        CROSSED = "CROSSED", "Crossed"
        POST_DATED = "POST_DATED", "Post-dated"
        SELF = "SELF", "Self"
        BLANK = "BLANK", "Blank"

    class RateBasis(models.TextChoices):
        UNIT = "UNIT", "Unit"
        BAG = "BAG", "Bag"
        MON = "MON", "Mon"
        KG = "KG", "Kilogram"
        PIECE = "PIECE", "Piece"

    kind = models.CharField(max_length=20, choices=TransactionKind.choices)
    direction = models.CharField(max_length=8, choices=Direction.choices, blank=True)
    payment_mode = models.CharField(max_length=6, choices=PaymentMode.choices, blank=True)
    account = _tx_fk("erp_accounting.AccountInformation")
    supplier = _tx_fk("companies.MasterSupplier")
    godown = _tx_fk("companies.MasterGodown")
    destination_godown = _tx_fk("companies.MasterGodown")
    transport = _tx_fk("erp_accounting.TransportInformation")
    unit_project = _tx_fk("erp_accounting.AccountingUnitProject")
    batch = _tx_fk(BatchTransaction)
    purchase_order = _tx_fk("companies.PurchaseOrder")
    source_purchase = _tx_fk(PurchaseSaleTransaction)
    source_purchase_mon = _tx_fk(PurchaseMonTransaction)
    source_document = _tx_fk("self")
    source_version = models.PositiveIntegerField(null=True, blank=True, editable=False)
    production_factor = _tx_fk("self")
    factor_version = models.PositiveIntegerField(null=True, blank=True, editable=False)
    serial_number = models.CharField(max_length=120, blank=True)
    input_number = models.CharField(max_length=120, blank=True)
    dryer_number = models.CharField(max_length=120, blank=True)
    vehicle_number = models.CharField(max_length=80, blank=True)
    driver_name = models.CharField(max_length=150, blank=True)
    challan_number = models.CharField(max_length=120, blank=True)
    gate_number = models.CharField(max_length=80, blank=True)
    contact_name = models.CharField(max_length=150, blank=True)
    contact_phone = models.CharField(max_length=60, blank=True)
    address = models.CharField(max_length=300, blank=True)
    scheduled_date = models.DateField(null=True, blank=True)
    arrival_at = models.DateTimeField(null=True, blank=True)
    departure_at = models.DateTimeField(null=True, blank=True)
    period_from = models.DateField(null=True, blank=True)
    period_to = models.DateField(null=True, blank=True)
    target_year = models.PositiveSmallIntegerField(null=True, blank=True,
                                                  validators=[MinValueValidator(1900), MaxValueValidator(9999)])
    # Weight is recorded in kg only when explicitly measured in kg.
    gross_weight_kg = _tx_decimal(digits=20, places=3, optional=True)
    tare_weight_kg = _tx_decimal(digits=20, places=3, optional=True)
    net_weight_kg = _tx_decimal(digits=20, places=3, optional=True, editable=False)
    weigh_in_at = models.DateTimeField(null=True, blank=True)
    weigh_out_at = models.DateTimeField(null=True, blank=True)
    scale_ticket = models.CharField(max_length=120, blank=True)
    # Factor definitions use an explicit basis; no implicit recipe conversion.
    factor_basis_product = _tx_fk("companies.MasterProduct")
    factor_basis_quantity = _tx_decimal(digits=20, places=6, optional=True)
    factor_basis_unit = models.CharField(max_length=5, choices=RateBasis.choices, blank=True)
    factor_name = models.CharField(max_length=160, blank=True)
    # Cost/settlement and proposed values, not actual payments or stock value.
    subtotal = _tx_decimal(editable=False)
    discount_amount = _tx_decimal()
    freight_amount = _tx_decimal()
    loading_amount = _tx_decimal()
    milling_cost = _tx_decimal()
    labour_cost = _tx_decimal()
    electricity_cost = _tx_decimal()
    other_cost = _tx_decimal()
    total_amount = _tx_decimal(editable=False, nonnegative=False)
    settlement_amount = _tx_decimal()
    original_amount = _tx_decimal(editable=False)
    revised_amount = _tx_decimal(editable=False)
    difference_amount = _tx_decimal(editable=False, nonnegative=False)
    available_profit = _tx_decimal(optional=True)
    # Payment and cheque drafts record intended amounts and dates only.
    scheduled_amount = _tx_decimal(optional=True)
    cheque_number = models.CharField(max_length=100, blank=True)
    cheque_date = models.DateField(null=True, blank=True)
    bank_name = models.CharField(max_length=160, blank=True)
    cheque_type = models.CharField(max_length=20, choices=ChequeType.choices, blank=True)
    probable_collection_date = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at", "-pk")
        constraints = [models.UniqueConstraint(fields=("company", "reference"),
                                                name="erp_tx_doc_ref_uniq")]
        indexes = [
            models.Index(fields=("company", "kind", "status", "-transaction_date"), name="erp_tx_doc_kind_date_idx"),
            models.Index(fields=("company", "kind", "-created_at"), name="erp_tx_doc_created_idx"),
            models.Index(fields=("company", "account", "transaction_date"), name="erp_tx_doc_account_idx"),
        ]

    def __str__(self):
        return f"{self.reference} - {self.get_kind_display()}"

    def clean(self):
        super().clean()
        errors = {}
        _tx_check_company(self, (
            "account", "supplier", "godown", "destination_godown", "transport",
            "unit_project", "batch", "purchase_order", "source_purchase",
            "source_purchase_mon", "source_document", "production_factor", "factor_basis_product",
        ), self.company_id, errors)
        if self.status == TransactionDraftStatus.VOID:
            # Base clean already checked that only void metadata changed.
            if errors:
                raise ValidationError(errors)
            return
        if self.pk and type(self).objects.filter(pk=self.pk).exclude(kind=self.kind).exists():
            errors["kind"] = "Transaction type cannot be changed."
        if self.pk and self.kind in (TransactionKind.RATE_FIX, TransactionKind.PROD_FACTORIZED):
            previous = type(self).objects.filter(pk=self.pk).first()
            immutable = ("source_purchase_id", "source_purchase_mon_id", "source_document_id", "source_version") if self.kind == TransactionKind.RATE_FIX else ("production_factor_id", "factor_version")
            if previous and any(getattr(previous, f) != getattr(self, f) for f in immutable):
                errors["__all__"] = "The selected source and its captured version cannot change."
        if self.pk and self.source_document_id == self.pk:
            errors["source_document"] = "A document cannot reference itself."
        if self.pk and self.production_factor_id == self.pk:
            errors["production_factor"] = "A document cannot reference itself."
        if self.period_from and self.period_to and self.period_to < self.period_from:
            errors["period_to"] = "End date must not precede start date."
        if self.arrival_at and self.departure_at and self.departure_at < self.arrival_at:
            errors["departure_at"] = "Departure must not precede arrival."
        if self.weigh_in_at and self.weigh_out_at and self.weigh_out_at < self.weigh_in_at:
            errors["weigh_out_at"] = "Weigh-out must not precede weigh-in."
        if self.kind in TRADE_KINDS:
            _tx_require(self, ("account", "godown"), errors)
        if self.kind == TransactionKind.BAG_PURCHASE and self.direction != self.Direction.PURCHASE:
            errors["direction"] = "Select Purchase."
        if self.kind in (TransactionKind.SERIAL_SALE, TransactionKind.SALES_ORDER, TransactionKind.DELIVERY_ORDER) and self.direction != self.Direction.SALE:
            errors["direction"] = "Select Sale."
        if self.kind == TransactionKind.WAREHOUSE and self.direction not in (self.Direction.PURCHASE, self.Direction.SALE):
            errors["direction"] = "Select Purchase or Sale."
        if self.kind in (TransactionKind.BAG_PURCHASE, TransactionKind.SERIAL_SALE, TransactionKind.WAREHOUSE):
            _tx_require(self, ("payment_mode",), errors)
        if self.kind == TransactionKind.SERIAL_SALE:
            _tx_require(self, ("serial_number",), errors)
        if self.kind == TransactionKind.LABOUR:
            _tx_require(self, ("account",), errors)
        if self.kind in PRODUCTION_KINDS:
            if self.direction not in (self.Direction.INPUT, self.Direction.OUTPUT, self.Direction.BOTH):
                errors["direction"] = "Select the production input/output direction."
            _tx_require(self, ("godown",), errors)
            if self.kind == TransactionKind.PROD_SERIAL:
                _tx_require(self, ("serial_number",), errors)
        if self.kind == TransactionKind.PROD_FACTOR:
            _tx_require(self, ("factor_name", "factor_basis_product", "factor_basis_unit"), errors)
            _tx_positive(self, ("factor_basis_quantity",), errors)
        if self.kind == TransactionKind.PROD_FACTORIZED:
            _tx_require(self, ("production_factor",), errors)
        if self.production_factor_id and "production_factor" not in errors:
            factor = type(self).objects.filter(pk=self.production_factor_id, company_id=self.company_id).first()
            if not factor or factor.kind != TransactionKind.PROD_FACTOR or factor.status != TransactionDraftStatus.DRAFT:
                errors["production_factor"] = "Select an available production factor definition."
            elif self.pk and self.factor_version != factor.version:
                errors["production_factor"] = "The factor version changed; create a fresh production proposal."
            else:
                self.factor_version = factor.version
        if self.kind == TransactionKind.RATE_FIX:
            source_ids = (self.source_purchase_id, self.source_purchase_mon_id, self.source_document_id)
            if sum(x is not None for x in source_ids) != 1:
                errors["__all__"] = "Select exactly one original purchase document."
            elif not any(f in errors for f in ("source_purchase", "source_purchase_mon", "source_document")):
                if self.source_purchase_id:
                    source = PurchaseSaleTransaction.objects.filter(pk=self.source_purchase_id).first()
                    valid = source and source.document_type == PurchaseSaleTransaction.DocumentType.PURCHASE
                elif self.source_purchase_mon_id:
                    source = PurchaseMonTransaction.objects.filter(pk=self.source_purchase_mon_id).first()
                    valid = bool(source)
                else:
                    source = type(self).objects.filter(pk=self.source_document_id).first()
                    valid = source and (source.kind == TransactionKind.BAG_PURCHASE or
                              (source.kind == TransactionKind.WAREHOUSE and source.direction == self.Direction.PURCHASE))
                if not valid or source.status != TransactionDraftStatus.DRAFT:
                    errors["__all__"] = "Select a valid, non-void purchase."
                elif self.pk and self.source_version != source.version:
                    errors["__all__"] = "The source purchase changed; create a fresh rate-fixing proposal."
                elif self.transaction_date and hasattr(self.transaction_date, "year"):
                    self.source_version = source.version
                    source_date = source.purchase_date if isinstance(source, PurchaseMonTransaction) else source.transaction_date
                    if self.transaction_date < source_date:
                        errors["transaction_date"] = "Rate fixing cannot predate the purchase."
        if self.kind == TransactionKind.TRANSFER:
            _tx_require(self, ("godown", "destination_godown"), errors)
            if self.godown_id and self.godown_id == self.destination_godown_id:
                errors["destination_godown"] = "Destination must differ from the source godown."
        if self.kind == TransactionKind.TRANSPORT_OIL:
            _tx_require(self, ("transport",), errors)
        if self.kind in (TransactionKind.GATE_RECEIVE, TransactionKind.GATE_PASS, TransactionKind.SCALE, TransactionKind.DELIVERY):
            if not self.transport_id and not (self.vehicle_number or "").strip():
                errors["vehicle_number"] = "Select a transport or enter a vehicle number."
        if self.kind == TransactionKind.SCALE:
            _tx_require(self, ("scale_ticket",), errors)
            _tx_positive(self, ("gross_weight_kg",), errors)
            gross = _tx_number(self.gross_weight_kg)
            tare = _tx_number(self.tare_weight_kg)
            if tare is not None and gross is not None and tare > gross:
                errors["tare_weight_kg"] = "Tare cannot exceed gross weight."
        if self.kind == TransactionKind.PROFIT:
            _tx_require(self, ("period_from", "period_to", "available_profit"), errors)
        if self.kind in (TransactionKind.PAYMENT, TransactionKind.CHEQUE):
            _tx_require(self, ("account",), errors)
            _tx_positive(self, ("scheduled_amount",), errors)
            if self.direction not in (self.Direction.RECEIVE, self.Direction.ISSUE):
                errors["direction"] = "Choose receive or pay."
        if self.kind == TransactionKind.PAYMENT:
            _tx_require(self, ("scheduled_date",), errors)
        if self.kind == TransactionKind.CHEQUE:
            _tx_require(self, ("cheque_number", "cheque_date", "bank_name", "cheque_type"), errors)
        if self.kind == TransactionKind.RATE_UPDATE:
            _tx_require(self, ("period_from", "period_to"), errors)
        if self.kind == TransactionKind.COMMISSION:
            _tx_require(self, ("target_year",), errors)
        if self.source_document_id and "source_document" not in errors:
            source = type(self).objects.filter(pk=self.source_document_id, company_id=self.company_id).first()
            if source and source.status == TransactionDraftStatus.VOID:
                errors["source_document"] = "A void document cannot be selected as the source."
        if self.kind != TransactionKind.RATE_FIX:
            if self.source_purchase_id and self.source_purchase_mon_id:
                errors["__all__"] = "Select only one purchase source."
        _tx_validate_derived(self, ("subtotal", "total_amount", "original_amount",
                                   "revised_amount", "difference_amount", "net_weight_kg"), errors)
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        gross = _tx_number(self.gross_weight_kg)
        tare = _tx_number(self.tare_weight_kg)
        self.net_weight_kg = gross - tare if gross is not None and tare is not None else None
        return super().save(*args, **kwargs)


class TransactionLineRole(models.TextChoices):
    PRODUCT = "PRODUCT", "Product"
    RATE_FIX = "RATE_FIX", "Purchase rate adjustment"
    LABOUR = "LABOUR", "Labour work"
    INPUT = "INPUT", "Production input"
    OUTPUT = "OUTPUT", "Production output"
    COST = "COST", "Additional cost"
    FACTOR_INPUT = "FACTOR_INPUT", "Factor input"
    FACTOR_OUTPUT = "FACTOR_OUTPUT", "Factor output"
    ALLOCATION = "ALLOCATION", "Profit allocation"
    RATE_UPDATE = "RATE_UPDATE", "Product rate proposal"
    COMMISSION = "COMMISSION", "Customer commission / discount"


TRANSACTION_LINE_ROLES = {
    TransactionKind.RATE_FIX: (TransactionLineRole.RATE_FIX,),
    TransactionKind.LABOUR: (TransactionLineRole.LABOUR,),
    TransactionKind.PROD_FACTOR: (TransactionLineRole.FACTOR_INPUT, TransactionLineRole.FACTOR_OUTPUT),
    TransactionKind.PROFIT: (TransactionLineRole.ALLOCATION,),
    TransactionKind.RATE_UPDATE: (TransactionLineRole.RATE_UPDATE,),
    TransactionKind.COMMISSION: (TransactionLineRole.COMMISSION,),
    TransactionKind.PAYMENT: (),
    TransactionKind.CHEQUE: (),
    TransactionKind.SCALE: (TransactionLineRole.PRODUCT,),
    **{kind: (TransactionLineRole.INPUT, TransactionLineRole.OUTPUT, TransactionLineRole.COST)
       for kind in PRODUCTION_KINDS},
    **{kind: (TransactionLineRole.PRODUCT,) for kind in (
        *TRADE_KINDS, TransactionKind.TRANSFER, TransactionKind.TRANSPORT_OIL,
        TransactionKind.GATE_RECEIVE, TransactionKind.GATE_PASS, TransactionKind.DELIVERY,
    )},
}


class TransactionLine(models.Model):
    """Typed product, work, cost, factor, allocation or adjustment row.

    Quantities and rates use an explicitly selected pricing basis. Physical
    quantities, bag counts and conversion observations are independent fields.
    The line service must set authoritative source snapshots for rate fixing;
    no master rates, purchase documents or financial balances are modified.
    """
    id = models.BigAutoField(primary_key=True)
    document = models.ForeignKey(TransactionDocument, on_delete=models.PROTECT, related_name="lines")
    role = models.CharField(max_length=16, choices=TransactionLineRole.choices,
                            default=TransactionLineRole.PRODUCT)
    product = _tx_fk("companies.MasterProduct")
    account = _tx_fk("erp_accounting.AccountInformation")
    godown = _tx_fk("companies.MasterGodown")
    labour_work = _tx_fk(LabourWorkRate)
    source_purchase_line = _tx_fk(PurchaseSaleLine)
    source_mon_line = _tx_fk(PurchaseMonLine)
    source_line = _tx_fk("self")
    product_name = models.CharField(max_length=180, blank=True, editable=False)
    product_code = models.CharField(max_length=90, blank=True, editable=False)
    unit_name = models.CharField(max_length=80, blank=True, editable=False)
    work_name = models.CharField(max_length=200, blank=True, editable=False)
    serial_number = models.CharField(max_length=120, blank=True)
    description = models.CharField(max_length=255, blank=True)
    quantity = _tx_decimal(digits=20, places=3, optional=True)
    rate = _tx_decimal(digits=18, places=4, optional=True)
    rate_basis = models.CharField(max_length=5, choices=TransactionDocument.RateBasis.choices, blank=True)
    bag_quantity = _tx_decimal(digits=20, places=3, optional=True)
    mon_quantity = _tx_decimal(digits=20, places=3, optional=True)
    unit_quantity = _tx_decimal(digits=20, places=3, optional=True)
    bag_size = _tx_decimal(digits=12, places=3, optional=True)
    mon_size = _tx_decimal(digits=12, places=3, optional=True)
    bag_rate = _tx_decimal(digits=18, places=4, optional=True)
    mon_rate = _tx_decimal(digits=18, places=4, optional=True)
    unit_rate = _tx_decimal(digits=18, places=4, optional=True)
    empty_bag_product = _tx_fk("companies.MasterProduct")
    counted_bags = _tx_decimal(digits=20, places=3, optional=True)
    previous_empty_bags = _tx_decimal(digits=20, places=3, optional=True)
    returned_empty_bags = _tx_decimal(digits=20, places=3, optional=True)
    due_empty_bags = _tx_decimal(digits=20, places=3, optional=True)
    empty_bag_rate = _tx_decimal(digits=18, places=4, optional=True)
    discount_amount = _tx_decimal()
    # Original values are derived from the selected source, not browser input.
    original_quantity = _tx_decimal(digits=20, places=3, optional=True, editable=False)
    original_rate = _tx_decimal(digits=18, places=4, optional=True, editable=False)
    original_discount = _tx_decimal(editable=False)
    original_amount = _tx_decimal(editable=False)
    revised_amount = _tx_decimal(editable=False)
    difference_amount = _tx_decimal(editable=False, nonnegative=False)
    # Stock rate changes are proposed only, not written to the product master.
    previous_rate = _tx_decimal(digits=18, places=4, optional=True)
    proposed_rate = _tx_decimal(digits=18, places=4, optional=True)
    stock_quantity_snapshot = _tx_decimal(digits=20, places=3, optional=True)
    stock_value_snapshot = _tx_decimal(optional=True)
    current_rate = _tx_decimal(digits=18, places=4, optional=True)
    # Factor quantity is per explicit document basis; not an inferred yield.
    factor_quantity = _tx_decimal(digits=20, places=6, optional=True)
    allocation_amount = _tx_decimal(optional=True)
    allocation_percent = _tx_decimal(digits=7, places=4, optional=True)
    sales_amount = _tx_decimal(optional=True)
    sales_return_amount = _tx_decimal(optional=True)
    net_sales = _tx_decimal(editable=False, nonnegative=False)
    commission_percent = _tx_decimal(digits=7, places=4, optional=True)
    commission_amount = _tx_decimal(editable=False)
    line_total = _tx_decimal(editable=False, nonnegative=False)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("sort_order", "pk")
        indexes = [models.Index(fields=("document", "sort_order"), name="erp_tx_doc_line_order_idx"),
                   models.Index(fields=("product", "document"), name="erp_tx_doc_line_prod_idx")]

    def __str__(self):
        return f"{self.get_role_display()} - {self.product_name or self.work_name or self.description or self.pk}"

    def _source_values(self, document):
        """Resolve a rate-fix line from the matching source document."""
        if document.source_purchase_id:
            parent = PurchaseSaleTransaction.objects.filter(pk=document.source_purchase_id, company_id=document.company_id).first()
            valid_parent = parent and parent.document_type == PurchaseSaleTransaction.DocumentType.PURCHASE
        elif document.source_purchase_mon_id:
            parent = PurchaseMonTransaction.objects.filter(pk=document.source_purchase_mon_id, company_id=document.company_id).first()
            valid_parent = bool(parent)
        else:
            parent = TransactionDocument.objects.filter(pk=document.source_document_id, company_id=document.company_id).first()
            valid_parent = parent and (parent.kind == TransactionKind.BAG_PURCHASE or (parent.kind == TransactionKind.WAREHOUSE and parent.direction == TransactionDocument.Direction.PURCHASE))
        if not valid_parent or parent.status != TransactionDraftStatus.DRAFT or (document.pk and parent.version != document.source_version):
            raise ValidationError("The source purchase is invalid, void or has changed.")
        sources = (self.source_purchase_line_id, self.source_mon_line_id, self.source_line_id)
        if sum(value is not None for value in sources) != 1:
            raise ValidationError("Select exactly one original purchase line.")
        if self.source_purchase_line_id:
            source = PurchaseSaleLine.objects.filter(pk=self.source_purchase_line_id,
                        document_id=document.source_purchase_id,
                        document__company_id=document.company_id).first()
            if source:
                basis = {"PRODUCT": "UNIT", "BAG": "BAG", "MON": "MON"}[source.quantity_unit]
                return source, source.quantity, source.rate, source.discount_amount, source.line_total, basis
        elif self.source_mon_line_id:
            source = PurchaseMonLine.objects.filter(pk=self.source_mon_line_id,
                        document_id=document.source_purchase_mon_id,
                        document__company_id=document.company_id).first()
            if source:
                return source, source.quantity_mon, source.rate_per_mon, ZERO, source.line_total, "MON"
        else:
            source = type(self).objects.filter(pk=self.source_line_id,
                        document_id=document.source_document_id,
                        document__company_id=document.company_id,
                        role=TransactionLineRole.PRODUCT).first()
            if source and source.quantity is not None and source.rate is not None:
                return source, source.quantity, source.rate, source.discount_amount, source.line_total, source.rate_basis
        raise ValidationError("Original line must belong to the selected purchase.")

    def calculate_values(self, document):
        """Compute only explicit draft arithmetic; no physical/financial posting."""
        errors = {}
        self.line_total = ZERO
        self.revised_amount = ZERO
        self.difference_amount = ZERO
        self.net_sales = ZERO
        self.commission_amount = ZERO
        role = self.role
        quantity, rate = _tx_number(self.quantity), _tx_number(self.rate)
        discount = _tx_number(self.discount_amount)
        if discount is None or discount < ZERO:
            errors["discount_amount"] = "Enter a nonnegative discount."
        if role == TransactionLineRole.RATE_FIX:
            try:
                source, qty, old_rate, old_discount, old_amount, basis = self._source_values(document)
            except ValidationError as exc:
                errors["__all__"] = exc.messages
            else:
                self.product_id = source.product_id
                self.product_name = source.product_name
                self.product_code = source.product_code
                self.unit_name = source.unit_name
                self.original_quantity = qty
                self.original_rate = old_rate
                self.original_discount = old_discount
                self.original_amount = old_amount
                self.quantity = qty
                self.rate_basis = basis
                if rate is None or rate <= ZERO:
                    errors["rate"] = "Enter a positive revised rate."
                else:
                    # Keep the original line discount unchanged; header-level
                    # discounts/freight and settlement are outside this proposal.
                    revised = _tx_product_amount(qty, rate) - old_discount
                    if revised < ZERO:
                        errors["rate"] = "Revised gross amount is below the original line discount."
                    else:
                        self.revised_amount = revised
                        self.difference_amount = revised - old_amount
                        self.line_total = self.difference_amount
        elif role in (TransactionLineRole.FACTOR_INPUT, TransactionLineRole.FACTOR_OUTPUT):
            _tx_positive(self, ("factor_quantity",), errors)
        elif role == TransactionLineRole.ALLOCATION:
            amount = _tx_number(self.allocation_amount)
            if amount is None or amount <= ZERO:
                errors["allocation_amount"] = "Enter a positive proposed allocation."
            else:
                self.line_total = amount
            # Percentage is descriptive until distribution rules are approved.
        elif role == TransactionLineRole.RATE_UPDATE:
            _tx_require(self, ("previous_rate", "proposed_rate"), errors)
            _tx_positive(self, ("proposed_rate",), errors)
        elif role == TransactionLineRole.COMMISSION:
            sales, returns, percent = map(_tx_number, (self.sales_amount, self.sales_return_amount, self.commission_percent))
            if sales is None or returns is None or percent is None:
                errors["__all__"] = "Enter sales, returns and commission percentage."
            elif returns > sales or returns < ZERO or sales < ZERO:
                errors["sales_return_amount"] = "Returns must be between zero and gross sales."
            elif not ZERO <= percent <= 100:
                errors["commission_percent"] = "Enter a percentage from 0 to 100."
            else:
                self.net_sales = sales - returns
                with localcontext() as ctx:
                    ctx.prec = 64
                    self.commission_amount = _tx_money(self.net_sales * percent / 100)
                # Discount and commission are separate proposed amounts.
                self.line_total = self.commission_amount
        else:
            if quantity is None or quantity <= ZERO:
                errors["quantity"] = "Enter a positive quantity."
            if role == TransactionLineRole.LABOUR or document.kind in TRADE_KINDS or role == TransactionLineRole.COST:
                if rate is None or rate < ZERO:
                    errors["rate"] = "Enter a nonnegative rate."
            if rate is not None and rate < ZERO:
                errors["rate"] = "Rate cannot be negative."
            if quantity is not None and quantity > ZERO and rate is not None and rate >= ZERO and discount is not None and discount >= ZERO:
                gross = _tx_product_amount(quantity, rate)
                if discount > gross:
                    errors["discount_amount"] = "Discount exceeds gross line amount."
                else:
                    self.line_total = gross - discount
        for field in ("allocation_percent", "commission_percent"):
            value = _tx_number(getattr(self, field))
            if value is not None and not ZERO <= value <= 100:
                errors[field] = "Enter a percentage from 0 to 100."
        _tx_validate_derived(self, ("original_quantity", "original_rate", "original_amount", "original_discount",
                                   "revised_amount", "difference_amount", "net_sales", "commission_amount", "line_total"), errors)
        if errors:
            raise ValidationError(errors)
        return self.line_total

    def clean(self):
        super().clean()
        errors = {}
        # For ModelForms, the parent may be unsaved; formset must supply it.
        document = self._state.fields_cache.get("document")
        if self.document_id:
            document = TransactionDocument.objects.filter(pk=self.document_id).first()
        if document is None:
            raise ValidationError("A transaction document is required.")
        if document.status != TransactionDraftStatus.DRAFT:
            errors["document"] = "Only draft lines may be changed."
        if self.role not in TRANSACTION_LINE_ROLES.get(document.kind, ()):
            errors["role"] = "This line type is not allowed in this transaction."
        if self.pk and type(self).objects.filter(pk=self.pk).exclude(document_id=self.document_id).exists():
            errors["document"] = "The parent document cannot be changed."
        if self.pk and self.source_line_id == self.pk:
            errors["source_line"] = "A line cannot reference itself."
        if self.role != TransactionLineRole.RATE_FIX and any((self.source_purchase_line_id, self.source_mon_line_id, self.source_line_id)):
            errors["__all__"] = "Purchase source lines are only valid for rate fixing."
        if self.role in (TransactionLineRole.PRODUCT, TransactionLineRole.INPUT, TransactionLineRole.OUTPUT,
                         TransactionLineRole.FACTOR_INPUT, TransactionLineRole.FACTOR_OUTPUT, TransactionLineRole.RATE_UPDATE):
            _tx_require(self, ("product", "rate_basis"), errors)
        if self.role in (TransactionLineRole.LABOUR,):
            _tx_require(self, ("labour_work",), errors)
        if self.role in (TransactionLineRole.ALLOCATION, TransactionLineRole.COMMISSION, TransactionLineRole.COST):
            _tx_require(self, ("account",), errors)
        if document.kind == TransactionKind.BAG_PURCHASE and self.rate_basis != TransactionDocument.RateBasis.BAG:
            errors["rate_basis"] = "Purchase Bag Rate requires bag pricing."
        if document.kind == TransactionKind.SERIAL_SALE and self.rate_basis != TransactionDocument.RateBasis.MON:
            errors["rate_basis"] = "Serial Wise Sales requires Mon pricing."
        if document.kind in (TransactionKind.BAG_PURCHASE, TransactionKind.SERIAL_SALE):
            measured = self.bag_quantity if document.kind == TransactionKind.BAG_PURCHASE else self.mon_quantity
            if measured is not None and _tx_number(measured) != _tx_number(self.quantity):
                errors["quantity"] = "Pricing quantity must match the entered bag or Mon quantity."
        if document.kind in PRODUCTION_KINDS:
            if self.role == TransactionLineRole.INPUT and document.direction == TransactionDocument.Direction.OUTPUT:
                errors["role"] = "Input lines are not allowed on output-only production."
            if self.role == TransactionLineRole.OUTPUT and document.direction == TransactionDocument.Direction.INPUT:
                errors["role"] = "Output lines are not allowed on input-only production."
        if not errors:
            try:
                self.calculate_values(document)
            except ValidationError as exc:
                if hasattr(exc, "message_dict"):
                    errors.update(exc.message_dict)
                else:
                    errors["__all__"] = exc.messages
        _tx_check_company(self, ("product", "account", "godown", "labour_work", "empty_bag_product"),
                          document.company_id, errors)
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if kwargs.get("update_fields") is not None:
            raise ValueError("Transaction lines require a full validated save.")
        # Recalculate before checking the derived DecimalFields. In ModelForms
        # the formset must bind the trusted parent and exclude derived fields.
        if not self.document_id:
            raise ValidationError("Save the transaction header first.")
        self.clean()
        previous = type(self).objects.filter(pk=self.pk).first() if self.pk else None
        if self.product_id:
            product = self.product
            if self.role == TransactionLineRole.RATE_FIX:
                pass  # Source snapshots were resolved in clean().
            elif previous and previous.product_id == self.product_id:
                self.product_name = previous.product_name
                self.product_code = previous.product_code
                self.unit_name = previous.unit_name
            else:
                self.product_name = product.name
                self.product_code = product.code or ""
                self.unit_name = product.unit.symbol or product.unit.name
        else:
            self.product_name = self.product_code = self.unit_name = ""
        if self.labour_work_id:
            work = self.labour_work
            self.work_name = previous.work_name if previous and previous.labour_work_id == self.labour_work_id else work.work_name
            self.unit_name = previous.unit_name if previous and previous.labour_work_id == self.labour_work_id else work.unit_name
        else:
            self.work_name = ""
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if not self.document_id or not TransactionDocument.objects.filter(pk=self.document_id, status=TransactionDraftStatus.DRAFT).exists():
            raise ValueError("Only draft transaction lines may be deleted.")
        return super().delete(*args, **kwargs)


# ============================================================
# T25: AUTHORIZATION, T28: POSTING PLAN AND RECONCILIATION
# ============================================================

class TransactionTargetBase(models.Model):
    """Explicit, tenant-checked links to deployed and new transaction types.

    This is intentionally not a GenericForeignKey: every target has a real
    database FK, and exactly one target must be supplied.
    """
    company = _tx_fk("companies.Company", optional=False)
    cash_transaction = _tx_fk(CashTransaction)
    purchase_sale = _tx_fk(PurchaseSaleTransaction)
    batch_transaction = _tx_fk(BatchTransaction)
    purchase_mon = _tx_fk(PurchaseMonTransaction)
    document = _tx_fk(TransactionDocument)
    target_version = models.PositiveIntegerField(validators=[MinValueValidator(1)])

    TARGET_FIELDS = ("cash_transaction", "purchase_sale", "batch_transaction", "purchase_mon", "document")

    class Meta:
        abstract = True

    def get_target(self):
        names = [name for name in self.TARGET_FIELDS if getattr(self, name + "_id") is not None]
        if len(names) != 1:
            raise ValidationError("Select exactly one transaction target.")
        name = names[0]
        model = self._meta.get_field(name).remote_field.model
        target = model._default_manager.filter(pk=getattr(self, name + "_id"), company_id=self.company_id).first()
        if target is None:
            raise ValidationError("The target must belong to this company.")
        return name, target

    def clean(self):
        super().clean()
        self.get_target()
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).first()
            if previous and any(getattr(previous, field) != getattr(self, field)
                                for field in ("company_id", "target_version", *(name + "_id" for name in self.TARGET_FIELDS))):
                raise ValidationError("An issued target and its version cannot be changed.")


class TransactionAuthorization(TransactionTargetBase):
    """Version-specific cash/inventory approval request; never posts a target.

    The future service enforces separate approval permission and maker/checker
    separation and locks the target and request before a decision.
    """
    class Kind(models.TextChoices):
        CASH = "CASH", "Cash authorization"
        INVENTORY = "INVENTORY", "Inventory authorization"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        CANCELLED = "CANCELLED", "Cancelled"

    id = models.BigAutoField(primary_key=True)
    kind = models.CharField(max_length=12, choices=Kind.choices)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    requested_at = models.DateTimeField(auto_now_add=True)
    request_note = models.TextField(blank=True, max_length=3000)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True, max_length=3000)

    class Meta:
        ordering = ("-requested_at", "-pk")
        indexes = [models.Index(fields=("company", "kind", "status", "-requested_at"), name="erp_tx_auth_queue_idx")]

    def __str__(self):
        return f"{self.get_kind_display()} - {self.get_status_display()} #{self.pk}"

    def clean(self):
        super().clean()
        name, target = self.get_target()
        errors = {}
        if self.kind == self.Kind.CASH and name != "cash_transaction":
            errors["kind"] = "Cash authorization requires a cash transaction."
        if self.kind == self.Kind.INVENTORY:
            allowed = name in ("purchase_sale", "batch_transaction", "purchase_mon") or (
                name == "document" and target.kind in (TRADE_KINDS | PRODUCTION_KINDS | {TransactionKind.TRANSFER}))
            if not allowed:
                errors["kind"] = "Select an inventory-related transaction."
        if self.status in (self.Status.PENDING, self.Status.APPROVED):
            if target.status != TransactionDraftStatus.DRAFT or target.version != self.target_version:
                errors["__all__"] = "The target is void or its version has changed."
        if self.status == self.Status.PENDING:
            if self.decided_by_id or self.decided_at or self.decision_note:
                errors["status"] = "Pending requests cannot contain decision metadata."
        else:
            if not self.decided_by_id or not self.decided_at:
                errors["__all__"] = "A decision requires a user and timestamp."
            if self.status in (self.Status.APPROVED, self.Status.REJECTED) and self.requested_by_id == self.decided_by_id:
                errors["decided_by"] = "The requester cannot approve or reject their own request."
            if self.status in (self.Status.REJECTED, self.Status.CANCELLED) and not (self.decision_note or "").strip():
                errors["decision_note"] = "Enter the decision reason."
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).first()
            if previous:
                if previous.status != self.Status.PENDING:
                    errors["status"] = "A completed decision cannot be changed."
                if any(getattr(previous, field) != getattr(self, field) for field in ("kind", "requested_by_id", "request_note", "requested_at")):
                    errors["__all__"] = "Request metadata cannot be changed."
        elif self.status != self.Status.PENDING:
            errors["status"] = "New authorization requests must be pending."
        if self.status == self.Status.PENDING and type(self).objects.filter(
            company_id=self.company_id, kind=self.kind, target_version=self.target_version,
            status=self.Status.PENDING, **{name + "_id": target.pk}
        ).exclude(pk=self.pk).exists():
            errors["__all__"] = "A pending request already exists for this target version."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if kwargs.get("update_fields") is not None:
            raise ValueError("Authorization requires a full validated save.")
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Authorization decisions must be retained for audit.")


class TransactionPostingPlan(TransactionTargetBase):
    """T28: A proposed posting, not a ledger or an inventory posting engine.

    No POSTED state is exposed until the posting rules, account mappings,
    valuation, idempotency and reversal behavior are implemented and tested.
    Existing companies.StockMovement/StockBalance remain authoritative.
    """
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft plan"
        REVIEWED = "REVIEWED", "Reviewed plan - not posted"
        CANCELLED = "CANCELLED", "Cancelled plan"

    id = models.BigAutoField(primary_key=True)
    reference = models.CharField(max_length=45)
    posting_date = models.DateField()
    rule_version = models.CharField(max_length=80, help_text="Identifier of the explicit proposed rule set.")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    version = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)])
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True, max_length=3000)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at", "-pk")
        constraints = [models.UniqueConstraint(fields=("company", "reference"), name="erp_tx_plan_ref_uniq")]
        indexes = [models.Index(fields=("company", "status", "-posting_date"), name="erp_tx_plan_status_idx")]

    def __str__(self):
        return self.reference

    def clean(self):
        super().clean()
        _, target = self.get_target()
        errors = {}
        if self.status != self.Status.CANCELLED and (target.status != TransactionDraftStatus.DRAFT or target.version != self.target_version):
            errors["__all__"] = "The target is void or its version has changed."
        if self.status == self.Status.DRAFT:
            if self.reviewed_by_id or self.reviewed_at or self.decision_note:
                errors["status"] = "Draft plans cannot contain review metadata."
        else:
            if not self.reviewed_by_id or not self.reviewed_at or not (self.decision_note or "").strip():
                errors["__all__"] = "Record the reviewing user, timestamp and decision note."
            if self.status == self.Status.REVIEWED and self.reviewed_by_id == self.created_by_id:
                errors["reviewed_by"] = "A different user must review the proposed posting."
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).first()
            if previous:
                if previous.status != self.Status.DRAFT:
                    errors["status"] = "A closed plan cannot be changed."
                if previous.reference != self.reference or previous.created_by_id != self.created_by_id:
                    errors["__all__"] = "Plan identity cannot change."
                if self.status != self.Status.DRAFT and (previous.rule_version != self.rule_version or previous.posting_date != self.posting_date):
                    errors["__all__"] = "Plan content cannot change during review."
            if self.status == self.Status.REVIEWED:
                from django.db.models import Sum
                totals = self.entries.aggregate(debits=Sum("debit"), credits=Sum("credit"))
                if not self.entries.exists():
                    errors["__all__"] = "A reviewed plan requires at least one entry."
                elif (totals["debits"] or ZERO) != (totals["credits"] or ZERO):
                    errors["__all__"] = "Proposed accounting debits and credits must balance."
        elif self.status != self.Status.DRAFT:
            errors["status"] = "New plans must be drafts."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if kwargs.get("update_fields") is not None:
            raise ValueError("Posting plans require a full validated save.")
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Posting plans must be retained for audit.")


class TransactionPostingEntry(models.Model):
    """T28: Proposed accounting or stock movement, not an actual entry."""
    class Kind(models.TextChoices):
        ACCOUNT = "ACCOUNT", "Proposed account entry"
        STOCK = "STOCK", "Proposed stock movement"

    id = models.BigAutoField(primary_key=True)
    plan = models.ForeignKey(TransactionPostingPlan, on_delete=models.PROTECT, related_name="entries")
    kind = models.CharField(max_length=8, choices=Kind.choices)
    account = _tx_fk("erp_accounting.AccountInformation")
    product = _tx_fk("companies.MasterProduct")
    godown = _tx_fk("companies.MasterGodown")
    stock_unit = models.CharField(max_length=80, blank=True)
    quantity_delta = _tx_decimal(digits=20, places=3, nonnegative=False)
    debit = _tx_decimal()
    credit = _tx_decimal()
    explanation = models.CharField(max_length=255)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("sort_order", "pk")
        indexes = [models.Index(fields=("plan", "sort_order"), name="erp_tx_plan_entry_idx")]

    def clean(self):
        super().clean()
        errors = {}
        plan = TransactionPostingPlan.objects.filter(pk=self.plan_id).first() if self.plan_id else self._state.fields_cache.get("plan")
        if not plan or plan.status != TransactionPostingPlan.Status.DRAFT:
            errors["plan"] = "Only draft posting plans may have entries changed."
        if plan:
            _tx_check_company(self, ("account", "product", "godown"), plan.company_id, errors)
        if self.pk and type(self).objects.filter(pk=self.pk).exclude(plan_id=self.plan_id).exists():
            errors["plan"] = "The parent plan cannot be changed."
        debit, credit, qty = map(_tx_number, (self.debit, self.credit, self.quantity_delta))
        if self.kind == self.Kind.ACCOUNT:
            _tx_require(self, ("account",), errors)
            if debit is None or credit is None or not ((debit > ZERO and credit == ZERO) or (credit > ZERO and debit == ZERO)):
                errors["__all__"] = "Use one positive debit or credit, not both."
            if self.product_id or self.godown_id or qty != ZERO or self.stock_unit:
                errors["__all__"] = "An account entry must not contain stock movement fields."
        elif self.kind == self.Kind.STOCK:
            _tx_require(self, ("product", "godown", "stock_unit"), errors)
            if qty is None or qty == ZERO:
                errors["quantity_delta"] = "Enter a nonzero signed stock movement."
            if self.account_id or debit != ZERO or credit != ZERO:
                errors["__all__"] = "A stock entry must not contain an accounting debit or credit."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if kwargs.get("update_fields") is not None:
            raise ValueError("Posting entries require a full validated save.")
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if not TransactionPostingPlan.objects.filter(pk=self.plan_id, status=TransactionPostingPlan.Status.DRAFT).exists():
            raise ValueError("Only draft posting plan entries may be deleted.")
        return super().delete(*args, **kwargs)


class TransactionReconciliation(models.Model):
    """T28: Recorded comparison with external or existing system evidence.

    The row records a comparison, not proof that a plan was executed. Only
    quantities in the same explicit unit or values on the same basis may be
    compared. No balances or ledger records are modified by this model.
    """
    class Basis(models.TextChoices):
        QUANTITY = "QUANTITY", "Quantity"
        AMOUNT = "AMOUNT", "Amount"

    id = models.BigAutoField(primary_key=True)
    company = _tx_fk("companies.Company", optional=False)
    plan = _tx_fk(TransactionPostingPlan, optional=False)
    entry = _tx_fk(TransactionPostingEntry, optional=False)
    basis = models.CharField(max_length=8, choices=Basis.choices)
    comparison_unit = models.CharField(max_length=80)
    expected_value = _tx_decimal(digits=21, places=3, nonnegative=False, editable=False)
    observed_value = _tx_decimal(digits=21, places=3, nonnegative=False)
    difference = _tx_decimal(digits=22, places=3, nonnegative=False, editable=False)
    evidence_reference = models.CharField(max_length=160)
    notes = models.TextField(blank=True, max_length=3000)
    checked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    checked_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-checked_at", "-pk")
        indexes = [models.Index(fields=("company", "-checked_at"), name="erp_tx_recon_date_idx")]

    def clean(self):
        super().clean()
        errors = {}
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise ValidationError("Reconciliation history is immutable. Record a new comparison instead.")
        _tx_check_company(self, ("plan",), self.company_id, errors)
        entry = TransactionPostingEntry.objects.filter(pk=self.entry_id, plan_id=self.plan_id, plan__company_id=self.company_id).first()
        if not entry:
            errors["entry"] = "Select an entry from this company's posting plan."
        elif entry.plan.status != TransactionPostingPlan.Status.REVIEWED:
            errors["plan"] = "Reconciliation requires a reviewed plan."
        elif self.basis == self.Basis.QUANTITY and entry.kind == TransactionPostingEntry.Kind.STOCK:
            self.expected_value = entry.quantity_delta
            if self.comparison_unit != entry.stock_unit:
                errors["comparison_unit"] = "Comparison unit must match the proposed stock unit."
        elif self.basis == self.Basis.AMOUNT and entry.kind == TransactionPostingEntry.Kind.ACCOUNT:
            self.expected_value = entry.debit - entry.credit
        else:
            errors["basis"] = "Comparison basis must match the proposed entry type."
        observed = _tx_number(self.observed_value)
        if observed is not None and not errors:
            self.difference = observed - self.expected_value
        _tx_validate_derived(self, ("expected_value", "difference"), errors)
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Reconciliation history cannot be deleted.")
