"""Rice mill books: vouchers, money ledger and stock ledger.

Every business event is ONE Voucher. Posting a voucher writes LedgerEntry and
StockEntry rows, which are append-only: a correction is written as an opposite
entry, never as an edit. AccountBalance, StockCost and StockPosition hold the
running totals, so no screen has to add up the whole history.

Signs: account balance > 0 means the party owes us (Dr), < 0 means we owe them.
Weight is always stored in kg. Mon and bag figures are kept as typed.
"""
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone

from companies.models import Company, MasterGodown, MasterProduct
from erp_accounting.models import AccountInformation

ZERO = Decimal("0")


def money(**kw):
    return models.DecimalField(max_digits=20, decimal_places=2, default=ZERO, **kw)


def weight(**kw):
    return models.DecimalField(max_digits=18, decimal_places=3, default=ZERO, **kw)


class MillSettings(models.Model):
    company = models.OneToOneField(Company, on_delete=models.CASCADE, related_name="mill_settings")
    business_date = models.DateField(default=timezone.localdate)
    books_start = models.DateField(default=timezone.localdate)
    mon_kg = models.DecimalField(max_digits=8, decimal_places=3, default=Decimal("40"))
    output_rate_diff_pct = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("3"))
    memo_note = models.CharField(max_length=255, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by_username = models.CharField(max_length=150, blank=True)


class Bank(models.Model):
    """A bank branch the company deals with (name list only; money is on accounts)."""

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="mill_banks")
    name = models.CharField(max_length=120)
    branch = models.CharField(max_length=120, blank=True)
    contact = models.CharField(max_length=120, blank=True)
    enabled = models.BooleanField(default=True)

    class Meta:
        ordering = ("name", "branch")
        constraints = [models.UniqueConstraint(fields=("company", "name", "branch"), name="mill_bank_uniq")]


class SystemAccount(models.Model):
    """Which account the system uses by itself for cash, stock, sales..."""

    class Role(models.TextChoices):
        CASH = "cash", "Cash in hand"
        STOCK = "stock", "Stock in godown"
        SALES = "sales", "Sales"
        COGS = "cogs", "Cost of goods sold"
        TRANSPORT = "transport", "Transport"
        LOADING = "loading", "Load / unload"
        DISCOUNT_GIVEN = "discount_given", "Discount given"
        PRODUCTION_DIFF = "production_diff", "Production profit / loss"
        PRODUCTION_COST = "production_cost", "Production cost added to rice"
        STOCK_DIFF = "stock_diff", "Stock difference"
        OPENING = "opening", "Opening balance (capital)"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="mill_system_accounts")
    role = models.CharField(max_length=24, choices=Role.choices)
    account = models.ForeignKey(AccountInformation, on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=("company", "role"), name="mill_sysacc_uniq")]


class NumberSequence(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="+")
    kind = models.CharField(max_length=24)
    last = models.PositiveBigIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("company", "kind"), name="mill_seq_uniq")]


class Voucher(models.Model):
    class Kind(models.TextChoices):
        OPEN_BALANCE = "open_balance", "Opening balance"
        OPEN_STOCK = "open_stock", "Opening stock"
        PURCHASE = "purchase", "Purchase"
        SALE = "sale", "Sale"
        PURCHASE_RETURN = "purchase_return", "Purchase return"
        SALE_RETURN = "sale_return", "Sales return"
        RATE_FIX = "rate_fix", "Rate fixing"
        RECEIVE = "receive", "Cash receive"
        PAYMENT = "payment", "Cash payment"
        TRANSFER = "transfer", "Account transfer"
        PRODUCTION = "production", "Production"
        GODOWN_TRANSFER = "godown_transfer", "Godown transfer"
        STOCK_ADJUST = "stock_adjust", "Stock adjustment"

    class Mode(models.TextChoices):
        CASH = "cash", "Cash"
        CREDIT = "credit", "Credit"

    class Status(models.TextChoices):
        POSTED = "posted", "Posted"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="mill_vouchers")
    kind = models.CharField(max_length=24, choices=Kind.choices)
    number = models.PositiveBigIntegerField()
    date = models.DateField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.POSTED)
    mode = models.CharField(max_length=8, choices=Mode.choices, blank=True)
    party = models.ForeignKey(AccountInformation, on_delete=models.PROTECT, null=True, blank=True, related_name="mill_vouchers")
    other_account = models.ForeignKey(AccountInformation, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    party_name = models.CharField(max_length=200, blank=True)
    manual_memo = models.CharField(max_length=60, blank=True)
    vehicle_no = models.CharField(max_length=60, blank=True)
    contact = models.CharField(max_length=60, blank=True)      # typed on a cash memo
    address = models.CharField(max_length=255, blank=True)
    rent_advance = money()                                      # recorded only, no ledger entry
    dryer_no = models.CharField(max_length=40, blank=True)
    unit_name = models.CharField(max_length=80, blank=True)
    goods_total = money()
    discount = money()
    transport = money()
    loading = money()
    extra_cost = money()
    total = money()
    paid = money()
    party_balance_after = money()
    rate_pending = models.BooleanField(default=False)
    related = models.ForeignKey("self", on_delete=models.PROTECT, null=True, blank=True, related_name="followups")
    comment = models.CharField(max_length=255, blank=True)
    revision = models.PositiveIntegerField(default=1)
    # Sent by the form: a double click or a repeated request posts only once.
    token = models.CharField(max_length=40)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+")
    created_by_username = models.CharField(max_length=150, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    cancelled_by_username = models.CharField(max_length=150, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=255, blank=True)
    # An authorized entry is locked for staff.
    authorized_at = models.DateTimeField(null=True, blank=True)
    authorized_by_username = models.CharField(max_length=150, blank=True)

    class Meta:
        ordering = ("-date", "-id")
        constraints = [
            models.UniqueConstraint(fields=("company", "kind", "number"), name="mill_v_number_uniq"),
            models.UniqueConstraint(fields=("company", "token"), name="mill_v_token_uniq"),
        ]
        indexes = [
            models.Index(fields=("company", "kind", "date", "id"), name="mill_v_kind_date"),
            models.Index(fields=("company", "party", "date"), name="mill_v_party_date"),
            models.Index(fields=("company", "date", "id"), name="mill_v_date"),
            models.Index(fields=("company", "rate_pending", "date"), name="mill_v_pending"),
            models.Index(fields=("company", "dryer_no"), name="mill_v_dryer"),
        ]


class CashParty(models.Model):
    """Someone who buys or sells for cash. Kept apart from Account Information: no ledger."""

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="mill_cash_parties")
    name = models.CharField(max_length=200)
    contact = models.CharField(max_length=60, blank=True)
    address = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("name", "id")
        indexes = [models.Index(fields=("company", "name"), name="mill_cashparty_name")]

    @classmethod
    def remember(cls, company, name, contact="", address=""):
        """Use the matching name if there is one, otherwise save a new one."""
        name = name.strip()
        if not name or name.lower() in ("cash", "নগদ"):
            return None
        rows = cls.objects.filter(company=company, name__iexact=name).order_by("id")
        row = (rows.filter(contact=contact).first() or rows.filter(contact="").first()) if contact else rows.first()
        if row is None:
            return cls.objects.create(company=company, name=name, contact=contact, address=address)
        row.contact, row.address = contact or row.contact, address or row.address
        row.save(update_fields=("contact", "address"))
        return row


class VoucherLine(models.Model):
    class Side(models.TextChoices):
        IN = "in", "In"
        OUT = "out", "Out"

    voucher = models.ForeignKey(Voucher, on_delete=models.CASCADE, related_name="lines")
    position = models.PositiveSmallIntegerField(default=0)
    side = models.CharField(max_length=3, choices=Side.choices)
    product = models.ForeignKey(MasterProduct, on_delete=models.PROTECT, related_name="+")
    godown = models.ForeignKey(MasterGodown, on_delete=models.PROTECT, related_name="+")
    bags = weight()
    bag_kg = weight()
    kg = weight()
    mon_rate = models.DecimalField(max_digits=18, decimal_places=4, default=ZERO)
    bag_rate = models.DecimalField(max_digits=18, decimal_places=4, default=ZERO)
    rate_kg = models.DecimalField(max_digits=20, decimal_places=6, default=ZERO)
    amount = money()
    cost = money()
    is_main = models.BooleanField(default=False)
    rate_fixed = models.BooleanField(default=False)
    note = models.CharField(max_length=160, blank=True)

    class Meta:
        ordering = ("position", "id")


class VoucherRevision(models.Model):
    """What a memo looked like before it was edited or cancelled."""

    voucher = models.ForeignKey(Voucher, on_delete=models.CASCADE, related_name="revisions")
    revision = models.PositiveIntegerField()
    action = models.CharField(max_length=12)
    snapshot = models.JSONField()
    username = models.CharField(max_length=150, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-id",)


class LedgerEntry(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="+")
    voucher = models.ForeignKey(Voucher, on_delete=models.PROTECT, related_name="ledger")
    revision = models.PositiveIntegerField(default=1)
    is_reversal = models.BooleanField(default=False)
    account = models.ForeignKey(AccountInformation, on_delete=models.PROTECT, related_name="mill_ledger")
    date = models.DateField()
    debit = money()
    credit = money()
    note = models.CharField(max_length=160, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=("company", "account", "date", "id"), name="mill_l_account"),
            models.Index(fields=("company", "date"), name="mill_l_date"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(debit__gte=0, credit__gte=0) & (models.Q(debit=0) | models.Q(credit=0)),
                name="mill_l_one_side",
            ),
        ]


class AccountBalance(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="+")
    account = models.OneToOneField(AccountInformation, on_delete=models.CASCADE, related_name="mill_balance")
    balance = money()
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=("company", "balance"), name="mill_ab_balance")]


class AccountDay(models.Model):
    """One row per account per day, so any past balance is a short sum."""

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="+")
    account = models.ForeignKey(AccountInformation, on_delete=models.CASCADE, related_name="+")
    date = models.DateField()
    debit = money()
    credit = money()

    class Meta:
        constraints = [models.UniqueConstraint(fields=("account", "date"), name="mill_ad_uniq")]
        indexes = [models.Index(fields=("company", "date", "account"), name="mill_ad_date")]


class StockEntry(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="+")
    voucher = models.ForeignKey(Voucher, on_delete=models.PROTECT, related_name="stock")
    revision = models.PositiveIntegerField(default=1)
    is_reversal = models.BooleanField(default=False)
    product = models.ForeignKey(MasterProduct, on_delete=models.PROTECT, related_name="mill_stock")
    godown = models.ForeignKey(MasterGodown, on_delete=models.PROTECT, related_name="mill_stock")
    date = models.DateField()
    bags = weight()
    kg = weight()
    value = money()

    class Meta:
        indexes = [
            models.Index(fields=("company", "product", "date", "id"), name="mill_s_product"),
            models.Index(fields=("company", "godown", "date"), name="mill_s_godown"),
        ]


class StockCost(models.Model):
    """Company-wide quantity and value of a product: average = value / kg."""

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="+")
    product = models.OneToOneField(MasterProduct, on_delete=models.CASCADE, related_name="mill_cost")
    bags = weight()
    kg = weight()
    value = money()
    updated_at = models.DateTimeField(auto_now=True)


class StockPosition(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="+")
    product = models.ForeignKey(MasterProduct, on_delete=models.CASCADE, related_name="mill_positions")
    godown = models.ForeignKey(MasterGodown, on_delete=models.CASCADE, related_name="mill_positions")
    bags = weight()
    kg = weight()

    class Meta:
        constraints = [models.UniqueConstraint(fields=("product", "godown"), name="mill_sp_uniq")]
        indexes = [models.Index(fields=("company", "godown"), name="mill_sp_godown")]


class StockDay(models.Model):
    """One row per product per day: past stock value without the full history."""

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="+")
    product = models.ForeignKey(MasterProduct, on_delete=models.CASCADE, related_name="+")
    date = models.DateField()
    kg_in = weight()
    kg_out = weight()
    value_in = money()
    value_out = money()

    class Meta:
        constraints = [models.UniqueConstraint(fields=("product", "date"), name="mill_sd_uniq")]
        indexes = [models.Index(fields=("company", "date"), name="mill_sd_date")]


class ProductRate(models.Model):
    """Today's price of a product: per bag and per kg / piece."""

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="+")
    product = models.ForeignKey(MasterProduct, on_delete=models.CASCADE, related_name="mill_rates")
    kind = models.CharField(max_length=8)   # sale / purchase
    bag_rate = money()
    unit_rate = money()
    updated_by_username = models.CharField(max_length=150, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("product", "kind"), name="mill_rate_uniq")]


class DayClose(models.Model):
    """What was counted in the cash box when a day was closed."""

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="+")
    date = models.DateField()
    next_date = models.DateField()
    opening = money()
    debit = money()
    credit = money()
    closing = money()
    notes = models.JSONField(default=dict)
    username = models.CharField(max_length=150, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-date", "-id")
