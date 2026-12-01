"""T01: connected, tenant-scoped transaction documents; NO financial posting.

The Accounts master-data module stores account registration/opening balances.
A CashTransaction is explicitly a DRAFT, not a receipt/payment ledger entry.
Neither this model nor its service modifies AccountInformation.opening_balance,
StockBalance, StockMovement, or any other posted financial state.
"""

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class TransactionSequence(models.Model):
    """Per-company/year sequence allocated under a company row lock."""

    company = models.ForeignKey(
        "companies.Company", on_delete=models.PROTECT,
        related_name="erp_transaction_sequences",
    )
    year = models.PositiveSmallIntegerField()
    kind = models.CharField(max_length=12, default="CASH")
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


class CashTransaction(models.Model):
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
        "companies.Company", on_delete=models.PROTECT,
        related_name="erp_cash_transactions",
    )
    reference = models.CharField(max_length=45)
    transaction_date = models.DateField()
    entry_type = models.CharField(
        max_length=10, choices=EntryType.choices, default=EntryType.CASH,
    )
    direction = models.CharField(
        max_length=10, choices=Direction.choices, default=Direction.PAYMENT,
    )
    account = models.ForeignKey(
        "erp_accounting.AccountInformation", on_delete=models.PROTECT,
        related_name="cash_transactions_primary",
    )
    transfer_account = models.ForeignKey(
        "erp_accounting.AccountInformation", on_delete=models.PROTECT,
        null=True, blank=True, related_name="cash_transactions_destination",
    )
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    description = models.TextField(blank=True)
    status = models.CharField(
        max_length=8, choices=Status.choices, default=Status.DRAFT,
        db_index=True,
    )
    version = models.PositiveIntegerField(default=1)
    void_reason = models.CharField(max_length=300, blank=True)
    voided_at = models.DateTimeField(null=True, blank=True)
    voided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="erp_cash_transactions_voided",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="erp_cash_transactions_created",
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
                pk=self.account_id, company_id=self.company_id,
            ).exists():
                errors["account"] = "Account must belong to this company."
        if self.company_id and self.transfer_account_id:
            from erp_accounting.models import AccountInformation
            if not AccountInformation.objects.filter(
                pk=self.transfer_account_id, company_id=self.company_id,
            ).exists():
                errors["transfer_account"] = "Destination account must belong to this company."
        if self.entry_type == self.EntryType.TRANSFER:
            if self.direction != self.Direction.TRANSFER:
                errors["direction"] = "Transfer entries must use transfer direction."
            if not self.transfer_account_id:
                errors["transfer_account"] = "Destination account is required for transfers."
            elif self.transfer_account_id == self.account_id:
                errors["transfer_account"] = "Choose a different destination account."
        elif self.entry_type == self.EntryType.CASH:
            if self.direction not in (self.Direction.PAYMENT, self.Direction.RECEIVE):
                errors["direction"] = "Cash entry must be Payment or Receive."
            if self.transfer_account_id:
                errors["transfer_account"] = "Cash entry must not have a transfer destination."
        if self.amount is not None and self.amount <= Decimal("0"):
            errors["amount"] = "Amount must be greater than zero."
        if self.description and len(self.description) > 3000:
            errors["description"] = "Description must be 3,000 characters or fewer."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Transaction documents are retained for audit. Void drafts instead.")
