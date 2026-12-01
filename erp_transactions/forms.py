
"""T01 Cash, T02 Purchase/Sales, and T03 Batch draft forms.

All forms are company-scoped. None post accounting or inventory entries.
Purchase/Sales totals are recalculated by the service layer.
"""

from decimal import Decimal, ROUND_HALF_UP

from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.forms import BaseInlineFormSet, inlineformset_factory

from companies.models import (
    MasterGodown,
    MasterProduct,
    MasterSupplier,
    PurchaseOrder,
)

from erp_accounting.models import (
    AccountInformation,
    TransportInformation,
)

from .models import (
    BatchLine,
    BatchTransaction,
    CashTransaction,
    PurchaseSaleLine,
    PurchaseSaleTransaction,
    PurchaseMonLine,
    PurchaseMonTransaction,
)


# ============================================================
# T01: EXISTING CASH TRANSACTION FORM — PRESERVED
# ============================================================

class CashDraftForm(forms.ModelForm):

    class Meta:
        model = CashTransaction

        fields = (
            "transaction_date",
            "entry_type",
            "direction",
            "account",
            "transfer_account",
            "amount",
            "description",
        )

        widgets = {
            "transaction_date": forms.DateInput(
                attrs={"type": "date"},
                format="%Y-%m-%d",
            ),
            "description": forms.Textarea(
                attrs={"rows": 3},
            ),
        }

    def __init__(self, *args, company, **kwargs):
        self.company = company
        super().__init__(*args, **kwargs)

        selected = [
            self.instance.account_id,
            self.instance.transfer_account_id,
        ]

        valid_accounts = AccountInformation.objects.filter(
            company=company
        ).filter(
            Q(is_active=True)
            | Q(pk__in=[pk for pk in selected if pk])
        )

        self.fields["account"].queryset = valid_accounts
        self.fields["transfer_account"].queryset = valid_accounts
        self.fields["transfer_account"].required = False
        self.fields["description"].required = False

    def clean(self):
        cleaned = super().clean()

        entry_type = cleaned.get("entry_type")
        direction = cleaned.get("direction")
        origin = cleaned.get("account")
        destination = cleaned.get("transfer_account")

        if entry_type == CashTransaction.EntryType.TRANSFER:
            cleaned["direction"] = CashTransaction.Direction.TRANSFER

            if not destination:
                self.add_error(
                    "transfer_account",
                    "Select a destination account.",
                )

            elif origin and origin.pk == destination.pk:
                self.add_error(
                    "transfer_account",
                    "Destination must differ from source.",
                )

        elif entry_type == CashTransaction.EntryType.CASH:
            cleaned["transfer_account"] = None

            if direction not in (
                CashTransaction.Direction.PAYMENT,
                CashTransaction.Direction.RECEIVE,
            ):
                self.add_error(
                    "direction",
                    "Choose Payment or Receive.",
                )

        if (
            cleaned.get("amount") is not None
            and cleaned["amount"] <= 0
        ):
            self.add_error(
                "amount",
                "Amount must be greater than zero.",
            )

        return cleaned


# ============================================================
# T02: COMPANY-SCOPED QUERYSET HELPER
# ============================================================

def _company_choices(
    model,
    company,
    selected_pk=None,
    *,
    extra_filters=None,
):
    """Return active company records plus the selected edit record."""

    queryset = model.objects.filter(company=company)

    if extra_filters:
        queryset = queryset.filter(**extra_filters)

    allowed = Q(is_active=True)

    if selected_pk:
        allowed |= Q(pk=selected_pk)

    return queryset.filter(allowed).order_by("pk")


def _two_decimals(value):
    """Round monetary values using decimal arithmetic."""

    return value.quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP,
    )


# ============================================================
# T02: PURCHASE / SALES HEADER FORM
# ============================================================

class PurchaseSaleDraftForm(forms.ModelForm):
    """Validate T02 headers using a server-calculated line subtotal.

    The model's clean() validates the 'total' field.

    Registering 'total' on this ModelForm allows Django to attach
    model validation errors to the correct field instead of raising
    ValueError when an invalid submission is received.

    This field is not trusted as browser input. clean() always
    replaces it with a calculated amount.
    """

    total = forms.DecimalField(
        max_digits=20,
        decimal_places=2,
        required=False,
        widget=forms.HiddenInput(),
    )

    class Meta:
        model = PurchaseSaleTransaction

        fields = (
            "document_type",
            "transaction_date",
            "account",
            "supplier",
            "source_purchase_order",
            "godown",
            "transport",
            "payment_mode",
            "external_reference",
            "discount_amount",
            "freight_amount",
            "total",
            "settlement_amount",
            "notes",
        )

        widgets = {
            "transaction_date": forms.DateInput(
                attrs={
                    "type": "date",
                    "class": "erp-field",
                },
                format="%Y-%m-%d",
            ),
            "notes": forms.Textarea(
                attrs={
                    "rows": 3,
                    "class": "erp-field",
                }
            ),
            "discount_amount": forms.NumberInput(
                attrs={
                    "min": "0",
                    "step": "0.01",
                    "class": "erp-field",
                }
            ),
            "freight_amount": forms.NumberInput(
                attrs={
                    "min": "0",
                    "step": "0.01",
                    "class": "erp-field",
                }
            ),
            "settlement_amount": forms.NumberInput(
                attrs={
                    "min": "0",
                    "step": "0.01",
                    "class": "erp-field",
                }
            ),
        }

    def __init__(
        self,
        *args,
        company,
        line_subtotal=None,
        **kwargs,
    ):
        if company is None or company.pk is None:
            raise ValueError(
                "A saved company is required."
            )

        self.company = company

        super().__init__(*args, **kwargs)

        if (
            self.instance.pk
            and self.instance.company_id != company.pk
        ):
            raise ValueError(
                "Cannot edit another company's transaction."
            )

        self.instance.company = company

        if line_subtotal is not None:
            subtotal = Decimal(str(line_subtotal))

            if not subtotal.is_finite() or subtotal < 0:
                raise ValueError(
                    "Line subtotal must be finite and nonnegative."
                )

            self.line_subtotal = _two_decimals(subtotal)

        else:
            self.line_subtotal = (
                self.instance.subtotal or Decimal("0.00")
            )

        self.fields["account"].queryset = _company_choices(
            AccountInformation,
            company,
            self.instance.account_id,
        )

        self.fields["supplier"].queryset = _company_choices(
            MasterSupplier,
            company,
            self.instance.supplier_id,
        )

        self.fields["godown"].queryset = _company_choices(
            MasterGodown,
            company,
            self.instance.godown_id,
        )

        self.fields["transport"].queryset = _company_choices(
            TransportInformation,
            company,
            self.instance.transport_id,
        )

        self.fields["source_purchase_order"].queryset = (
            PurchaseOrder.objects.filter(
                company=company
            ).filter(
                ~Q(status=PurchaseOrder.Status.CANCELLED)
                | Q(pk=self.instance.source_purchase_order_id)
            ).order_by("-pk")
        )

        for optional in (
            "supplier",
            "source_purchase_order",
            "transport",
            "notes",
        ):
            self.fields[optional].required = False

        for field in self.fields.values():
            field.widget.attrs.setdefault(
                "class",
                "erp-field",
            )

    def clean(self):
        cleaned = super().clean()

        if (
            self.instance.pk
            and self.instance.status
            != PurchaseSaleTransaction.Status.DRAFT
        ):
            raise ValidationError(
                "Only draft Purchase/Sales documents can be edited."
            )

        document_type = cleaned.get("document_type")
        order = cleaned.get("source_purchase_order")
        supplier = cleaned.get("supplier")
        godown = cleaned.get("godown")

        if order:
            if (
                document_type
                != PurchaseSaleTransaction.DocumentType.PURCHASE
            ):
                self.add_error(
                    "source_purchase_order",
                    "Only purchases can reference a purchase order.",
                )

            if godown and godown.pk != order.godown_id:
                self.add_error(
                    "godown",
                    "Godown must match the selected purchase order.",
                )

            if supplier and supplier.pk != order.supplier_id:
                self.add_error(
                    "supplier",
                    "Supplier must match the selected purchase order.",
                )

        discount = cleaned.get("discount_amount")
        freight = cleaned.get("freight_amount")
        settlement = cleaned.get("settlement_amount")

        subtotal = self.line_subtotal

        if (
            discount is not None
            and discount > subtotal
        ):
            self.add_error(
                "discount_amount",
                "Discount cannot exceed line subtotal.",
            )

        if (
            discount is not None
            and freight is not None
        ):
            total = _two_decimals(
                subtotal - discount + freight
            )

            if (
                settlement is not None
                and settlement > total
            ):
                self.add_error(
                    "settlement_amount",
                    "Draft settlement exceeds the total.",
                )

            cleaned["total"] = total

            self.instance.subtotal = subtotal
            self.instance.total = total

        return cleaned


# ============================================================
# T02: PURCHASE / SALES PRODUCT LINE FORM
# ============================================================

class PurchaseSaleLineForm(forms.ModelForm):
    """One company-scoped product line in a draft document."""

    class Meta:
        model = PurchaseSaleLine

        fields = (
            "product",
            "quantity_unit",
            "quantity",
            "rate",
            "discount_amount",
            "sort_order",
        )

        widgets = {
            "quantity": forms.NumberInput(
                attrs={
                    "min": "0.001",
                    "step": "0.001",
                    "class": "erp-field",
                }
            ),
            "rate": forms.NumberInput(
                attrs={
                    "min": "0",
                    "step": "0.0001",
                    "class": "erp-field",
                }
            ),
            "discount_amount": forms.NumberInput(
                attrs={
                    "min": "0",
                    "step": "0.01",
                    "class": "erp-field",
                }
            ),
            "sort_order": forms.HiddenInput(),
        }

    def __init__(
        self,
        *args,
        company,
        **kwargs,
    ):
        if company is None or company.pk is None:
            raise ValueError(
                "A saved company is required."
            )

        self.company = company

        super().__init__(*args, **kwargs)

        if (
            self.instance.pk
            and self.instance.document.company_id != company.pk
        ):
            raise ValueError(
                "Cannot edit a line belonging to another company."
            )

        self.fields["product"].queryset = (
            _company_choices(
                MasterProduct,
                company,
                self.instance.product_id,
            ).select_related("unit")
        )

        self.fields["sort_order"].required = False

        for field in self.fields.values():
            field.widget.attrs.setdefault(
                "class",
                "erp-field",
            )

    def clean(self):
        cleaned = super().clean()

        if (
            self.instance.document_id
            and self.instance.document.status
            != PurchaseSaleTransaction.Status.DRAFT
        ):
            raise ValidationError(
                "Only draft document lines can be edited."
            )

        quantity = cleaned.get("quantity")
        rate = cleaned.get("rate")
        discount = cleaned.get("discount_amount")

        if quantity is not None and quantity <= 0:
            self.add_error(
                "quantity",
                "Quantity must be greater than zero.",
            )

        if rate is not None and rate < 0:
            self.add_error(
                "rate",
                "Rate cannot be negative.",
            )

        if (
            discount is not None
            and discount < 0
        ):
            self.add_error(
                "discount_amount",
                "Discount cannot be negative.",
            )

        if (
            quantity is not None
            and quantity > 0
            and rate is not None
            and rate >= 0
            and discount is not None
            and discount >= 0
        ):
            gross = _two_decimals(
                quantity * rate
            )

            if discount > gross:
                self.add_error(
                    "discount_amount",
                    "Discount exceeds the line amount.",
                )

            else:
                self.instance.line_total = (
                    gross - discount
                )

        return cleaned


# ============================================================
# T02: MULTIPLE PRODUCT LINE FORMSET
# ============================================================

class BasePurchaseSaleLineFormSet(BaseInlineFormSet):
    """Validate company-scoped Purchase/Sales product lines."""

    def __init__(
        self,
        *args,
        company,
        **kwargs,
    ):
        self.company = company

        document = kwargs.get("instance")

        if document is None:
            raise ValueError(
                "Purchase/Sales document instance is required."
            )

        if (
            document.pk
            and document.company_id != company.pk
        ):
            raise ValueError(
                "Cannot edit another company's document lines."
            )

        kwargs["form_kwargs"] = {
            **kwargs.get("form_kwargs", {}),
            "company": company,
        }

        super().__init__(*args, **kwargs)

        self.subtotal = None

    def clean(self):
        super().clean()

        if any(
            form.errors
            for form in self.forms
            if not self._should_delete_form(form)
        ):
            return

        if (
            self.instance.pk
            and self.instance.status
            != PurchaseSaleTransaction.Status.DRAFT
        ):
            raise ValidationError(
                "Only draft documents may have their lines changed."
            )

        active = [
            form
            for form in self.forms
            if form.cleaned_data
            and not self._should_delete_form(form)
        ]

        if not active:
            raise ValidationError(
                "At least one valid product line is required."
            )

        self.subtotal = sum(
            (
                form.instance.line_total
                for form in active
            ),
            Decimal("0.00"),
        ).quantize(
            Decimal("0.01"),
            rounding=ROUND_HALF_UP,
        )


# ============================================================
# T02: PRODUCT LINE FORMSET FACTORY
# ============================================================

PurchaseSaleLineFormSet = inlineformset_factory(
    PurchaseSaleTransaction,
    PurchaseSaleLine,

    fk_name="document",

    form=PurchaseSaleLineForm,
    formset=BasePurchaseSaleLineFormSet,

    fields=(
        "product",
        "quantity_unit",
        "quantity",
        "rate",
        "discount_amount",
        "sort_order",
    ),

    extra=1,
    can_delete=True,

    min_num=1,
    validate_min=True,

    max_num=100,
    validate_max=True,
    absolute_max=125,
)


# ============================================================
# T03: BATCH TRANSACTION HEADER FORM
# ============================================================

class BatchDraftForm(forms.ModelForm):
    """Company-scoped draft header. Batch posting is not implemented."""

    class Meta:
        model = BatchTransaction

        fields = (
            "batch_date",
            "batch_label",
            "godown",
            "notes",
        )

        widgets = {
            "batch_date": forms.DateInput(
                attrs={
                    "type": "date",
                    "class": "erp-field",
                },
                format="%Y-%m-%d",
            ),

            "batch_label": forms.TextInput(
                attrs={
                    "maxlength": "120",
                    "class": "erp-field",
                    "placeholder": "Optional mill batch identifier",
                },
            ),

            "notes": forms.Textarea(
                attrs={
                    "rows": 3,
                    "maxlength": "3000",
                    "class": "erp-field",
                },
            ),
        }

    def __init__(self, *args, company, **kwargs):
        if company is None or company.pk is None:
            raise ValueError("A saved company is required.")

        self.company = company

        super().__init__(*args, **kwargs)

        if (
            self.instance.pk
            and self.instance.company_id != company.pk
        ):
            raise ValueError(
                "Cannot edit another company's batch."
            )

        # The company is supplied by the server.
        # Never accept it from submitted form data.
        self.instance.company = company

        self.fields["godown"].queryset = _company_choices(
            MasterGodown,
            company,
            self.instance.godown_id,
        )

        self.fields["batch_label"].required = False
        self.fields["notes"].required = False

        self.fields["godown"].widget.attrs.setdefault(
            "class",
            "erp-field",
        )

    def clean(self):
        cleaned = super().clean()

        if (
            self.instance.pk
            and self.instance.status != BatchTransaction.Status.DRAFT
        ):
            raise ValidationError(
                "Only draft batches may be edited."
            )

        return cleaned


# ============================================================
# T03: BATCH PRODUCT LINE FORM
# ============================================================

class BatchLineForm(forms.ModelForm):
    """Draft product quantity in its original product master unit."""

    class Meta:
        model = BatchLine

        fields = (
            "product",
            "quantity",
            "line_note",
            "sort_order",
        )

        widgets = {
            "quantity": forms.NumberInput(
                attrs={
                    "min": "0.001",
                    "step": "0.001",
                    "class": "erp-field",
                },
            ),

            "line_note": forms.TextInput(
                attrs={
                    "maxlength": "255",
                    "class": "erp-field",
                    "placeholder": "Optional line note",
                },
            ),

            "sort_order": forms.HiddenInput(),
        }

    def __init__(self, *args, company, **kwargs):
        if company is None or company.pk is None:
            raise ValueError("A saved company is required.")

        self.company = company

        super().__init__(*args, **kwargs)

        if (
            self.instance.pk
            and self.instance.batch.company_id != company.pk
        ):
            raise ValueError(
                "Cannot edit a line belonging to another company."
            )

        self.fields["product"].queryset = _company_choices(
            MasterProduct,
            company,
            self.instance.product_id,
        ).select_related("unit")

        self.fields["product"].widget.attrs.setdefault(
            "class",
            "erp-field",
        )

        self.fields["line_note"].required = False
        self.fields["sort_order"].required = False

    def clean(self):
        cleaned = super().clean()

        if (
            self.instance.batch_id
            and self.instance.batch.status
            != BatchTransaction.Status.DRAFT
        ):
            raise ValidationError(
                "Only draft batch lines may be edited."
            )

        quantity = cleaned.get("quantity")

        if (
            quantity is not None
            and quantity <= Decimal("0")
        ):
            self.add_error(
                "quantity",
                "Quantity must be greater than zero.",
            )

        return cleaned


# ============================================================
# T03: MULTIPLE BATCH PRODUCT LINES
# ============================================================

class BaseBatchLineFormSet(BaseInlineFormSet):
    """Validate batch lines against one company and one draft batch."""

    def __init__(
        self,
        *args,
        company,
        **kwargs,
    ):
        if company is None or company.pk is None:
            raise ValueError(
                "A saved company is required."
            )

        self.company = company

        batch = kwargs.get("instance")

        if batch is None:
            raise ValueError(
                "A BatchTransaction instance is required."
            )

        if (
            batch.pk
            and batch.company_id != company.pk
        ):
            raise ValueError(
                "Cannot edit another company's batch lines."
            )

        kwargs["form_kwargs"] = {
            **kwargs.get("form_kwargs", {}),
            "company": company,
        }

        super().__init__(*args, **kwargs)

        self.line_count = 0

    def clean(self):
        super().clean()

        if (
            self.instance.pk
            and self.instance.status
            != BatchTransaction.Status.DRAFT
        ):
            raise ValidationError(
                "Only draft batches may be edited."
            )

        # Preserve field-level errors rather than attempting
        # to calculate quantities from invalid rows.
        if any(
            form.errors
            for form in self.forms
            if not self._should_delete_form(form)
        ):
            return

        active = [
            form
            for form in self.forms
            if form.cleaned_data
            and not self._should_delete_form(form)
        ]

        if not active:
            raise ValidationError(
                "At least one product line is required."
            )

        # Quantities may have different units.
        # Never add kilograms, bags and mon together without
        # confirmed conversion rules.
        self.line_count = len(active)


# ============================================================
# T03: BATCH PRODUCT LINE FORMSET FACTORY
# ============================================================

BatchLineFormSet = inlineformset_factory(
    BatchTransaction,
    BatchLine,

    fk_name="batch",

    form=BatchLineForm,
    formset=BaseBatchLineFormSet,

    fields=(
        "product",
        "quantity",
        "line_note",
        "sort_order",
    ),

    extra=1,
    can_delete=True,

    min_num=1,
    validate_min=True,

    max_num=100,
    validate_max=True,
    absolute_max=125,
)

# ============================================================
# T04: PURCHASE MON RATE - DRAFT HEADER FORM
# ============================================================

class PurchaseMonDraftForm(forms.ModelForm):
    """Company-scoped purchase draft; total_amount is never browser input."""

    class Meta:
        model = PurchaseMonTransaction
        fields = (
            "purchase_date",
            "account",
            "supplier",
            "godown",
            "transport",
            "external_reference",
            "notes",
        )
        widgets = {
            "purchase_date": forms.DateInput(
                attrs={"type": "date"}, format="%Y-%m-%d",
            ),
            "external_reference": forms.TextInput(
                attrs={"maxlength": "120", "placeholder": "Supplier memo / reference"},
            ),
            "notes": forms.Textarea(attrs={"rows": 3, "maxlength": "3000"}),
        }

    def __init__(self, *args, company, **kwargs):
        if company is None or company.pk is None:
            raise ValueError("A saved company is required.")
        self.company = company
        super().__init__(*args, **kwargs)

        if self.instance.company_id not in (None, company.pk):
            raise ValueError("Cannot edit another company's purchase.")
        self.instance.company = company

        for name, model in (
            ("account", AccountInformation),
            ("supplier", MasterSupplier),
            ("godown", MasterGodown),
            ("transport", TransportInformation),
        ):
            self.fields[name].queryset = _company_choices(
                model, company, getattr(self.instance, f"{name}_id"),
            )

        for name in ("supplier", "transport", "external_reference", "notes"):
            self.fields[name].required = False
        self.fields["notes"].max_length = 3000
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "erp-field")

    def clean(self):
        cleaned = super().clean()
        if self.instance.status != PurchaseMonTransaction.Status.DRAFT:
            raise ValidationError("Only draft Mon purchases can be edited.")
        # Model validation also protects the issued reference and its year.
        # The service assigns total_amount from the validated line formset.
        return cleaned


# ============================================================
# T04: PURCHASE MON RATE - PRODUCT LINE FORM
# ============================================================

class PurchaseMonLineForm(forms.ModelForm):
    """Validate entered Mon quantities and positive rates; no unit conversion."""

    class Meta:
        model = PurchaseMonLine
        fields = (
            "product",
            "quantity_mon",
            "rate_per_mon",
            "line_note",
            "sort_order",
        )
        widgets = {
            "quantity_mon": forms.NumberInput(attrs={"min": "0.001", "step": "0.001"}),
            "rate_per_mon": forms.NumberInput(attrs={"min": "0.0001", "step": "0.0001"}),
            "line_note": forms.TextInput(attrs={"maxlength": "255", "placeholder": "Optional line note"}),
            "sort_order": forms.HiddenInput(),
        }

    def __init__(self, *args, company, **kwargs):
        if company is None or company.pk is None:
            raise ValueError("A saved company is required.")
        self.company = company
        super().__init__(*args, **kwargs)

        if self.instance.document_id and self.instance.document.company_id != company.pk:
            raise ValueError("Cannot edit another company's purchase line.")
        self.fields["product"].queryset = _company_choices(
            MasterProduct, company, self.instance.product_id,
        ).select_related("unit")
        self.fields["line_note"].required = False
        self.fields["sort_order"].required = False
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "erp-field")

    def clean_sort_order(self):
        value = self.cleaned_data.get("sort_order")
        if value is None:
            return self.instance.sort_order or 0
        return value

    def clean(self):
        cleaned = super().clean()
        if (
            self.instance.document_id
            and self.instance.document.status != PurchaseMonTransaction.Status.DRAFT
        ):
            raise ValidationError("Only draft purchase lines may be edited.")

        quantity = cleaned.get("quantity_mon")
        rate = cleaned.get("rate_per_mon")
        if quantity is not None and quantity <= 0:
            self.add_error("quantity_mon", "Quantity in Mon must be greater than zero.")
        if rate is not None and rate <= 0:
            self.add_error("rate_per_mon", "Rate per Mon must be greater than zero.")

        # PurchaseMonLine.clean() calculates and validates the derived
        # line_total during ModelForm._post_clean(), using Decimal arithmetic.
        # The browser cannot supply line_total or product snapshots.
        return cleaned


# ============================================================
# T04: PURCHASE MON RATE - MULTIPLE PRODUCT LINE FORMSET
# ============================================================

class BasePurchaseMonLineFormSet(BaseInlineFormSet):
    """Validate the complete submitted line set and calculate draft totals.

    Existing rows must each appear exactly once, even when marked DELETE.
    New rows must have no primary key. The service must repeat identity and
    version checks against locked database rows before committing changes.
    """

    def __init__(self, *args, company, **kwargs):
        if company is None or company.pk is None:
            raise ValueError("A saved company is required.")
        self.company = company
        document = kwargs.get("instance")
        if not isinstance(document, PurchaseMonTransaction):
            raise ValueError("A PurchaseMonTransaction instance is required.")
        if document.company_id not in (None, company.pk):
            raise ValueError("Cannot edit another company's purchase lines.")
        document.company = company
        kwargs["form_kwargs"] = {
            **kwargs.get("form_kwargs", {}),
            "company": company,
        }
        super().__init__(*args, **kwargs)
        self.total_amount = None
        self.total_quantity_mon = None
        self.line_count = 0

    def clean(self):
        super().clean()
        self.total_amount = None
        self.total_quantity_mon = None
        self.line_count = 0

        if not self.management_form.is_valid():
            return
        if self.instance.status != PurchaseMonTransaction.Status.DRAFT:
            raise ValidationError("Only draft Mon purchases can be edited.")

        # Do not trust INITIAL_FORMS, IDs or DELETE flags supplied by the browser.
        expected_ids = set()
        if self.instance.pk:
            expected_ids = {
                str(pk) for pk in PurchaseMonLine.objects.filter(
                    document_id=self.instance.pk,
                    document__company=self.company,
                ).values_list("pk", flat=True)
            }
        initial = self.initial_form_count()
        total = self.total_form_count()
        if initial != len(expected_ids) or not 0 <= initial <= total:
            raise ValidationError("The purchase line list has changed. Reload the draft.")

        seen = set()
        for index, form in enumerate(self.forms):
            raw_id = self.data.get(form.add_prefix("id"), "")
            submitted_id = str(raw_id or "").strip()
            if index < initial:
                if submitted_id not in expected_ids or submitted_id in seen:
                    raise ValidationError("Invalid, duplicate or foreign purchase line ID.")
                if str(form.instance.pk) != submitted_id:
                    raise ValidationError("Purchase line identity does not match. Reload the draft.")
                seen.add(submitted_id)
            elif submitted_id:
                raise ValidationError("A new purchase line cannot contain an existing ID.")
        if seen != expected_ids:
            raise ValidationError("Every existing line must be submitted once.")

        if any(form.errors for form in self.forms if not self._should_delete_form(form)):
            return

        active = [
            form for form in self.forms
            if form.cleaned_data and not self._should_delete_form(form)
        ]
        if not 1 <= len(active) <= 100:
            raise ValidationError("Enter between 1 and 100 valid purchase product lines.")

        # Line totals have already been rounded independently by the model.
        # Recalculate from validated input rather than trusting browser totals.
        amount = sum((form.instance.calculate_amount() for form in active), Decimal("0.00"))
        quantity = sum((form.cleaned_data["quantity_mon"] for form in active), Decimal("0.000"))
        try:
            PurchaseMonTransaction._meta.get_field("total_amount").clean(
                amount, self.instance,
            )
        except ValidationError as error:
            raise ValidationError("Purchase total exceeds the supported monetary precision.") from error

        self.total_amount = amount
        self.total_quantity_mon = quantity
        self.line_count = len(active)


PurchaseMonLineFormSet = inlineformset_factory(
    PurchaseMonTransaction,
    PurchaseMonLine,
    fk_name="document",
    form=PurchaseMonLineForm,
    formset=BasePurchaseMonLineFormSet,
    fields=("product", "quantity_mon", "rate_per_mon", "line_note", "sort_order"),
    extra=1,
    can_delete=True,
    min_num=1,
    validate_min=True,
    max_num=100,
    validate_max=True,
    absolute_max=125,
)


# ============================================================
# T05-T28: CONSOLIDATED TRANSACTION FORMS
# ============================================================
# The route supplies the transaction kind and the authenticated company.
# Validate the header before constructing the line formset. For writes,
# services must repeat these checks under locks and reconcile persisted totals.
# No form posts balances, inventory, master rates, or payroll.

from collections import Counter
from django.core.exceptions import FieldDoesNotExist
from types import MappingProxyType
from decimal import localcontext

from .models import (
    LabourWorkRate,
    TransactionKind,
    TransactionDraftStatus,
    TransactionDocument,
    TransactionLine,
    TransactionLineRole,
    TransactionAuthorization,
    TransactionPostingPlan,
    TransactionPostingEntry,
    TransactionReconciliation,
    TRANSACTION_LINE_ROLES,
    PRODUCTION_KINDS,
    TRADE_KINDS,
)


# These allow-lists are also the frontend schema contract. Values not exposed
# for the selected kind or role are never accepted as editable model fields.
_COMMON_HEADER = ("transaction_date", "external_reference", "notes")
_TRADE_HEADER = (
    "account", "supplier", "godown", "transport", "unit_project", "purchase_order",
    "discount_amount", "freight_amount", "loading_amount", "settlement_amount",
)
_PRODUCTION_HEADER = (
    "direction", "godown", "batch", "unit_project", "serial_number",
    "input_number", "dryer_number", "milling_cost", "labour_cost",
    "electricity_cost", "other_cost",
)
_VEHICLE_HEADER = (
    "transport", "vehicle_number", "driver_name", "challan_number", "gate_number",
)
_CONTACT_HEADER = ("contact_name", "contact_phone", "address")

TRANSACTION_HEADER_FIELDS = MappingProxyType({
    TransactionKind.RATE_FIX: _COMMON_HEADER + (
        "source_purchase", "source_purchase_mon", "source_document",
    ),
    TransactionKind.LABOUR: _COMMON_HEADER + ("account", "godown", "batch", "unit_project"),
    TransactionKind.BAG_PURCHASE: _COMMON_HEADER + _TRADE_HEADER + ("payment_mode",),
    TransactionKind.SERIAL_SALE: _COMMON_HEADER + _TRADE_HEADER + ("payment_mode", "serial_number"),
    TransactionKind.WAREHOUSE: _COMMON_HEADER + _TRADE_HEADER + ("direction", "payment_mode"),
    **{kind: _COMMON_HEADER + _PRODUCTION_HEADER for kind in PRODUCTION_KINDS},
    TransactionKind.PROD_FACTOR: _COMMON_HEADER + (
        "factor_name", "factor_basis_product", "factor_basis_quantity", "factor_basis_unit",
    ),
    TransactionKind.PROD_FACTORIZED: _COMMON_HEADER + _PRODUCTION_HEADER + ("production_factor",),
    TransactionKind.SALES_ORDER: _COMMON_HEADER + (
        "account", "godown", "unit_project", "scheduled_date", "discount_amount", "freight_amount",
    ) + _CONTACT_HEADER,
    TransactionKind.DELIVERY_ORDER: _COMMON_HEADER + (
        "account", "godown", "transport", "source_document", "scheduled_date",
        "discount_amount", "freight_amount",
    ) + _CONTACT_HEADER,
    TransactionKind.TRANSFER: _COMMON_HEADER + ("godown", "destination_godown", "transport", "batch"),
    TransactionKind.TRANSPORT_OIL: _COMMON_HEADER + ("transport", "account", "godown", "vehicle_number", "driver_name"),
    TransactionKind.GATE_RECEIVE: _COMMON_HEADER + _VEHICLE_HEADER + (
        "account", "supplier", "godown", "purchase_order", "arrival_at", "departure_at",
    ),
    TransactionKind.GATE_PASS: _COMMON_HEADER + _VEHICLE_HEADER + (
        "account", "godown", "source_document", "arrival_at", "departure_at",
    ),
    TransactionKind.SCALE: _COMMON_HEADER + _VEHICLE_HEADER + (
        "account", "godown", "gross_weight_kg", "tare_weight_kg", "weigh_in_at", "weigh_out_at", "scale_ticket",
    ),
    TransactionKind.DELIVERY: _COMMON_HEADER + _VEHICLE_HEADER + (
        "account", "godown", "source_document", "scheduled_date", "arrival_at", "departure_at",
    ) + _CONTACT_HEADER,
    TransactionKind.PROFIT: _COMMON_HEADER + ("period_from", "period_to", "available_profit"),
    TransactionKind.PAYMENT: _COMMON_HEADER + ("account", "direction", "scheduled_date", "scheduled_amount"),
    TransactionKind.CHEQUE: _COMMON_HEADER + (
        "account", "direction", "scheduled_amount", "cheque_number", "cheque_date", "bank_name",
        "cheque_type", "probable_collection_date",
    ),
    TransactionKind.RATE_UPDATE: _COMMON_HEADER + ("period_from", "period_to", "godown"),
    TransactionKind.COMMISSION: _COMMON_HEADER + ("target_year", "period_from", "period_to"),
})

_FIXED_DIRECTIONS = {
    TransactionKind.BAG_PURCHASE: TransactionDocument.Direction.PURCHASE,
    TransactionKind.SERIAL_SALE: TransactionDocument.Direction.SALE,
    TransactionKind.SALES_ORDER: TransactionDocument.Direction.SALE,
    TransactionKind.DELIVERY_ORDER: TransactionDocument.Direction.SALE,
}

_PRODUCT_FIELDS = ("product", "godown", "quantity", "rate_basis", "rate", "discount_amount")
_BAG_FIELDS = (
    "bag_quantity", "mon_quantity", "unit_quantity", "bag_size", "mon_size",
    "bag_rate", "mon_rate", "unit_rate", "empty_bag_product", "counted_bags",
    "previous_empty_bags", "returned_empty_bags", "due_empty_bags", "empty_bag_rate",
)
_COMMON_LINE = ("role", "description", "sort_order")
TRANSACTION_ROLE_FIELDS = MappingProxyType({
    TransactionLineRole.PRODUCT: _COMMON_LINE + _PRODUCT_FIELDS,
    TransactionLineRole.RATE_FIX: _COMMON_LINE + (
        "source_purchase_line", "source_mon_line", "source_line", "rate",
    ),
    TransactionLineRole.LABOUR: _COMMON_LINE + ("labour_work", "quantity", "rate", "discount_amount"),
    TransactionLineRole.INPUT: _COMMON_LINE + _PRODUCT_FIELDS + ("serial_number",),
    TransactionLineRole.OUTPUT: _COMMON_LINE + _PRODUCT_FIELDS + ("serial_number",),
    TransactionLineRole.COST: _COMMON_LINE + ("account", "quantity", "rate", "discount_amount"),
    TransactionLineRole.FACTOR_INPUT: _COMMON_LINE + ("product", "rate_basis", "factor_quantity"),
    TransactionLineRole.FACTOR_OUTPUT: _COMMON_LINE + ("product", "rate_basis", "factor_quantity"),
    TransactionLineRole.ALLOCATION: _COMMON_LINE + ("account", "allocation_amount", "allocation_percent"),
    TransactionLineRole.RATE_UPDATE: _COMMON_LINE + (
        "product", "godown", "rate_basis", "previous_rate", "proposed_rate", "current_rate",
        "stock_quantity_snapshot", "stock_value_snapshot",
    ),
    TransactionLineRole.COMMISSION: _COMMON_LINE + (
        "account", "sales_amount", "sales_return_amount", "commission_percent", "discount_amount",
    ),
})

OPTIONAL_LINE_KINDS = frozenset((
    TransactionKind.GATE_RECEIVE, TransactionKind.GATE_PASS, TransactionKind.SCALE,
))
HEADER_ONLY_KINDS = frozenset((TransactionKind.PAYMENT, TransactionKind.CHEQUE))


def transaction_line_fields(kind, role):
    """Return the explicit editable fields for one kind/role combination."""
    if role not in TRANSACTION_LINE_ROLES.get(kind, ()):
        raise ValueError("Unsupported transaction line role.")
    fields = TRANSACTION_ROLE_FIELDS[role]
    if role == TransactionLineRole.PRODUCT:
        if kind in (TransactionKind.BAG_PURCHASE, TransactionKind.SERIAL_SALE, TransactionKind.WAREHOUSE):
            fields += _BAG_FIELDS
        if kind == TransactionKind.SERIAL_SALE:
            fields += ("serial_number",)
    return fields


def _field_union(groups):
    return tuple(dict.fromkeys(field for group in groups for field in group))


_HEADER_FIELDS = _field_union(TRANSACTION_HEADER_FIELDS.values())
_LINE_FIELDS = _field_union(
    transaction_line_fields(kind, role)
    for kind, roles in TRANSACTION_LINE_ROLES.items() for role in roles
)


def _require_company(company):
    if company is None or company.pk is None:
        raise ValueError("A saved company is required.")


def _scope_form_fk(form, name, queryset=None, *, retain_selected=False):
    if name not in form.fields:
        return
    field = form.fields[name]
    model = field.queryset.model
    base = model._default_manager.filter(company_id=form.company.pk)
    if queryset is None:
        # Only models with an actual is_active field receive the active filter.
        if any(f.name == "is_active" for f in model._meta.concrete_fields):
            allowed = Q(is_active=True)
            selected = getattr(form.instance, name + "_id", None)
            if retain_selected and form.instance.pk and selected:
                allowed |= Q(pk=selected)
            base = base.filter(allowed)
        field.queryset = base.order_by("pk")
    else:
        field.queryset = base.filter(pk__in=queryset.order_by().values("pk")).order_by("pk")


def _style_transaction_fields(form):
    for name, field in form.fields.items():
        model_field = form._meta.model._meta.get_field(name) if name != "id" else None
        if isinstance(field, forms.DateTimeField):
            field.widget = forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"})
        elif isinstance(field, forms.DateField):
            field.widget = forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})
        elif isinstance(field, forms.DecimalField):
            step = format(Decimal(1).scaleb(-field.decimal_places), "f")
            field.widget.attrs.setdefault("step", step)
            if field.min_value is not None:
                field.widget.attrs.setdefault("min", str(field.min_value))
            # A defaulted monetary amount can be omitted; optional measures
            # remain None. Do not require zero-valued unused fields from clients.
            if model_field is not None and model_field.has_default() and not model_field.null:
                field.required = False
        if name == "sort_order":
            field.required = False
            field.widget = forms.HiddenInput()
        field.widget.attrs.setdefault("class", "erp-field")


class _ScopedTransactionModelForm(forms.ModelForm):
    """Keep model validation errors safe when a kind hides unrelated fields."""

    def _update_errors(self, errors):
        if hasattr(errors, "error_dict"):
            mapped = {}
            for name, messages in errors.error_dict.items():
                key = name if name in self.fields else "__all__"
                if key == "__all__" and name != "__all__":
                    messages = [ValidationError(f"{name}: {message}") for error in messages for message in error.messages]
                mapped.setdefault(key, []).extend(messages)
            errors = ValidationError(mapped)
        super()._update_errors(errors)

    def clean(self):
        cleaned = super().clean()
        # Decimal fields with default ZERO must never become NULL because a
        # blank widget was submitted. Retain optional None fields as-is.
        for name in self.fields:
            try:
                field = self._meta.model._meta.get_field(name)
            except FieldDoesNotExist:
                continue  # Inline formset DELETE and other synthetic fields.
            if name in cleaned and cleaned[name] is None and field.has_default() and not field.null:
                cleaned[name] = field.get_default()
        return cleaned


class TransactionDocumentForm(_ScopedTransactionModelForm):
    """Header form for all 25 typed registers. Kind is fixed by the route."""
    class Meta:
        model = TransactionDocument
        fields = _HEADER_FIELDS

    def __init__(self, *args, company, kind, **kwargs):
        _require_company(company)
        if kind not in TRANSACTION_HEADER_FIELDS:
            raise ValueError("Unsupported transaction kind.")
        self.company = company
        self.kind = kind
        super().__init__(*args, **kwargs)
        if self.instance.company_id not in (None, company.pk):
            raise ValueError("Cannot edit another company's transaction.")
        if self.instance.pk and self.instance.kind != kind:
            raise ValueError("Transaction kind does not match the selected register.")
        self.instance.company = company
        self.instance.kind = kind
        if kind in _FIXED_DIRECTIONS:
            self.instance.direction = _FIXED_DIRECTIONS[kind]
        allowed = TRANSACTION_HEADER_FIELDS[kind]
        self.fields = {name: self.fields[name] for name in allowed}
        for name, field in self.fields.items():
            if isinstance(field, forms.ModelChoiceField):
                _scope_form_fk(self, name, retain_selected=True)
        if "purchase_order" in self.fields:
            _scope_form_fk(self, "purchase_order", PurchaseOrder.objects.exclude(status=PurchaseOrder.Status.CANCELLED))
        if "batch" in self.fields:
            _scope_form_fk(self, "batch", BatchTransaction.objects.filter(status=BatchTransaction.Status.DRAFT))
        if "source_purchase" in self.fields:
            _scope_form_fk(self, "source_purchase", PurchaseSaleTransaction.objects.filter(
                status=PurchaseSaleTransaction.Status.DRAFT, document_type=PurchaseSaleTransaction.DocumentType.PURCHASE))
        if "source_purchase_mon" in self.fields:
            _scope_form_fk(self, "source_purchase_mon", PurchaseMonTransaction.objects.filter(status=PurchaseMonTransaction.Status.DRAFT))
        if "source_document" in self.fields:
            sources = TransactionDocument.objects.filter(status=TransactionDraftStatus.DRAFT).exclude(pk=self.instance.pk)
            if kind == TransactionKind.RATE_FIX:
                sources = sources.filter(Q(kind=TransactionKind.BAG_PURCHASE) | Q(kind=TransactionKind.WAREHOUSE, direction=TransactionDocument.Direction.PURCHASE))
            elif kind == TransactionKind.DELIVERY_ORDER:
                sources = sources.filter(kind=TransactionKind.SALES_ORDER)
            elif kind == TransactionKind.DELIVERY:
                sources = sources.filter(kind__in=(TransactionKind.DELIVERY_ORDER, TransactionKind.SALES_ORDER))
            elif kind == TransactionKind.GATE_PASS:
                sources = sources.filter(kind__in=(TransactionKind.GATE_RECEIVE, TransactionKind.DELIVERY_ORDER, TransactionKind.DELIVERY))
            _scope_form_fk(self, "source_document", sources)
        if "production_factor" in self.fields:
            _scope_form_fk(self, "production_factor", TransactionDocument.objects.filter(kind=TransactionKind.PROD_FACTOR, status=TransactionDraftStatus.DRAFT))
        if "direction" in self.fields:
            choices = TransactionDocument.Direction
            allowed_directions = ((choices.PURCHASE, choices.SALE) if kind == TransactionKind.WAREHOUSE else
                                  (choices.RECEIVE, choices.ISSUE) if kind in HEADER_ONLY_KINDS else
                                  (choices.INPUT, choices.OUTPUT, choices.BOTH))
            self.fields["direction"].choices = [(value, value.label) for value in allowed_directions]
            self.fields["direction"].required = True
        _style_transaction_fields(self)

    def clean(self):
        cleaned = super().clean()
        if self.instance.status != TransactionDraftStatus.DRAFT:
            raise ValidationError("Only draft transactions can be edited.")
        order = cleaned.get("purchase_order")
        if order:
            if cleaned.get("direction", self.instance.direction) == TransactionDocument.Direction.SALE:
                self.add_error("purchase_order", "A sales document cannot reference a purchase order.")
            for name in ("supplier", "godown"):
                selected = cleaned.get(name)
                if selected and selected.pk != getattr(order, name + "_id"):
                    self.add_error(name, "Must match the selected purchase order.")
        gross, tare = cleaned.get("gross_weight_kg"), cleaned.get("tare_weight_kg")
        if self.kind == TransactionKind.SCALE and tare is None:
            self.add_error("tare_weight_kg", "Enter the measured tare weight (zero is allowed).")
        if gross is not None and tare is not None and tare <= gross:
            self.instance.net_weight_kg = gross - tare
        return cleaned


class TransactionLineForm(_ScopedTransactionModelForm):
    """One role-specific line. Derived values and snapshots are server-only."""
    class Meta:
        model = TransactionLine
        fields = _LINE_FIELDS

    def __init__(self, *args, company, document, **kwargs):
        _require_company(company)
        if not isinstance(document, TransactionDocument) or document.company_id != company.pk:
            raise ValueError("A company-scoped transaction document is required.")
        self.company = company
        self.document = document
        super().__init__(*args, **kwargs)
        if self.instance.pk and self.instance.document_id != document.pk:
            raise ValueError("Cannot move a transaction line to another document.")
        self.instance.document = document
        roles = TRANSACTION_LINE_ROLES[document.kind]
        if not roles:
            self.fields = {"role": self.fields["role"]}
            self.fields["role"].choices = []
            self.fields["role"].required = True
            return
        supplied = self.data.get(self.add_prefix("role")) if self.is_bound else self.initial.get("role")
        role = supplied if supplied in roles else (self.instance.role if self.instance.role in roles else roles[0])
        # Role is required, even for one-role registers, for a stable payload.
        self.fields = {name: self.fields[name] for name in transaction_line_fields(document.kind, role)}
        self.fields["role"].choices = [(value, value.label) for value in roles]
        self.fields["role"].initial = role
        self.initial["role"] = role
        for name, field in self.fields.items():
            if isinstance(field, forms.ModelChoiceField) and name not in ("source_purchase_line", "source_mon_line", "source_line"):
                _scope_form_fk(self, name, retain_selected=True)
        # Source lines do not have direct company fields. Scope through their
        # parent document and the exact source chosen in the validated header.
        sources = {
            "source_purchase_line": PurchaseSaleLine.objects.filter(document_id=document.source_purchase_id, document__company_id=company.pk),
            "source_mon_line": PurchaseMonLine.objects.filter(document_id=document.source_purchase_mon_id, document__company_id=company.pk),
            "source_line": TransactionLine.objects.filter(document_id=document.source_document_id, document__company_id=company.pk, role=TransactionLineRole.PRODUCT),
        }
        for name, queryset in sources.items():
            if name in self.fields:
                self.fields[name].queryset = queryset.order_by("pk")
        if "rate_basis" in self.fields:
            basis = TransactionDocument.RateBasis
            if document.kind in (TransactionKind.BAG_PURCHASE, TransactionKind.SERIAL_SALE):
                value = basis.BAG if document.kind == TransactionKind.BAG_PURCHASE else basis.MON
                self.fields["rate_basis"].choices = [(value, value.label)]
            self.fields["rate_basis"].required = True
        _style_transaction_fields(self)

    def clean(self):
        cleaned = super().clean()
        if self.document.status != TransactionDraftStatus.DRAFT:
            raise ValidationError("Only draft transaction lines can be edited.")
        role = cleaned.get("role")
        if self.document.kind in HEADER_ONLY_KINDS:
            raise ValidationError("This register does not accept transaction lines.")
        if self.instance.pk and role and role != self.instance.role:
            self.add_error("role", "Remove this line and add a new one to change its type.")
        if role == TransactionLineRole.RATE_FIX and self.instance.pk:
            for name in ("source_purchase_line", "source_mon_line", "source_line"):
                source = cleaned.get(name)
                if (source.pk if source else None) != getattr(self.instance, name + "_id"):
                    self.add_error(name, "The original purchase line cannot be changed. Add a new line instead.")
        if role in (TransactionLineRole.INPUT, TransactionLineRole.OUTPUT):
            direction = self.document.direction
            if (role == TransactionLineRole.INPUT and direction == TransactionDocument.Direction.OUTPUT or
                role == TransactionLineRole.OUTPUT and direction == TransactionDocument.Direction.INPUT):
                self.add_error("role", "Line type does not match the production direction.")
        return cleaned


class _StrictTransactionInlineFormSet(BaseInlineFormSet):
    """Shared identity guard for both transaction lines and posting entries."""
    max_active_rows = 100

    def __init__(self, *args, company, **kwargs):
        _require_company(company)
        self.company = company
        parent = kwargs.get("instance")
        if not isinstance(parent, self.fk.remote_field.model) or parent.company_id != company.pk:
            raise ValueError("A company-scoped parent instance is required.")
        # A caller cannot narrow the formset to omit existing rows.
        kwargs.pop("queryset", None)
        super().__init__(*args, **kwargs)
        self.active_forms = []
        self.line_count = 0

    def add_fields(self, form, index):
        super().add_fields(form, index)
        pk_name = self.model._meta.pk.name
        if isinstance(form.fields.get(pk_name), forms.ModelChoiceField):
            form.fields[pk_name].queryset = self.get_queryset()

    def clean(self):
        super().clean()
        self.active_forms = []
        self.line_count = 0
        if not self.management_form.is_valid():
            return
        expected = {str(pk) for pk in self.get_queryset().values_list("pk", flat=True)}
        management = self.management_form.cleaned_data
        initial = management["INITIAL_FORMS"]
        total = management["TOTAL_FORMS"]
        if initial != len(expected) or not 0 <= initial <= total <= self.absolute_max or total != len(self.forms):
            raise ValidationError("Invalid line management data or changed line list. Reload and retry.")
        seen = set()
        pk_name = self.model._meta.pk.name
        for index, form in enumerate(self.forms):
            raw = str(self.data.get(form.add_prefix(pk_name), "") or "").strip()
            if index < initial:
                if raw not in expected or raw in seen or str(form.instance.pk) != raw:
                    raise ValidationError("Invalid, duplicate or foreign line ID.")
                seen.add(raw)
            elif raw:
                raise ValidationError("New lines cannot include existing IDs.")
        if seen != expected:
            raise ValidationError("Every existing line must be submitted exactly once.")
        if any(form.errors for form in self.forms if not self._should_delete_form(form)):
            return
        active = [form for form in self.forms if form.cleaned_data and not self._should_delete_form(form)]
        if len(active) > self.max_active_rows:
            raise ValidationError("A maximum of 100 active rows is allowed.")
        self.active_forms = active
        self.line_count = len(active)


class BaseTransactionLineFormSet(_StrictTransactionInlineFormSet):
    """Validate a complete draft line set; do not sum unlike physical units."""
    def __init__(self, *args, company, **kwargs):
        document = kwargs.get("instance")
        if not isinstance(document, TransactionDocument):
            raise ValueError("A TransactionDocument is required.")
        kwargs["form_kwargs"] = {**kwargs.get("form_kwargs", {}), "company": company, "document": document}
        super().__init__(*args, company=company, **kwargs)
        self.subtotal = None
        self.original_amount = None
        self.revised_amount = None
        self.difference_amount = None
        self.total_amount = None

    def clean(self):
        self.subtotal = self.original_amount = self.revised_amount = self.difference_amount = self.total_amount = None
        super().clean()
        if not self.management_form.is_valid() or any(form.errors for form in self.forms if not self._should_delete_form(form)):
            return
        document = self.instance
        if document.status != TransactionDraftStatus.DRAFT:
            raise ValidationError("Only draft documents may have lines changed.")
        if document.kind in HEADER_ONLY_KINDS:
            if self.total_form_count():
                raise ValidationError("This register does not accept lines.")
        elif document.kind not in OPTIONAL_LINE_KINDS and not self.line_count:
            raise ValidationError("Enter at least one valid transaction line.")
        rows = [form.instance for form in self.active_forms]
        roles = Counter(row.role for row in rows)
        if document.kind in PRODUCTION_KINDS:
            direction = document.direction
            if direction in (TransactionDocument.Direction.INPUT, TransactionDocument.Direction.BOTH) and not roles[TransactionLineRole.INPUT]:
                raise ValidationError("Enter at least one production input.")
            if direction in (TransactionDocument.Direction.OUTPUT, TransactionDocument.Direction.BOTH) and not roles[TransactionLineRole.OUTPUT]:
                raise ValidationError("Enter at least one production output.")
            if direction == TransactionDocument.Direction.INPUT and roles[TransactionLineRole.OUTPUT] or direction == TransactionDocument.Direction.OUTPUT and roles[TransactionLineRole.INPUT]:
                raise ValidationError("Production lines do not match the selected direction.")
        if document.kind == TransactionKind.PROD_FACTOR and not (roles[TransactionLineRole.FACTOR_INPUT] and roles[TransactionLineRole.FACTOR_OUTPUT]):
            raise ValidationError("A factor definition requires input and output lines.")
        if document.kind == TransactionKind.RATE_FIX:
            identities = [(row.source_purchase_line_id, row.source_mon_line_id, row.source_line_id) for row in rows]
            if len(set(identities)) != len(identities):
                raise ValidationError("An original purchase line may appear only once in a rate-fixing proposal.")
        with localcontext() as ctx:
            ctx.prec = 64
            # Re-evaluate derived amounts from the validated line data.
            for row in rows:
                row.calculate_values(document)
            subtotal = sum((row.line_total for row in rows if row.line_total >= 0), Decimal("0.00"))
            original = sum((row.original_amount for row in rows), Decimal("0.00"))
            revised = sum((row.revised_amount for row in rows), Decimal("0.00"))
            difference = sum((row.difference_amount for row in rows), Decimal("0.00"))
            if document.kind == TransactionKind.RATE_FIX:
                subtotal = original
            elif document.kind in PRODUCTION_KINDS:
                # Only explicitly recorded cost rows contribute to this draft
                # cost summary; input/output line values remain independent.
                subtotal = sum((row.line_total for row in rows if row.role == TransactionLineRole.COST), Decimal("0.00"))
            if document.kind == TransactionKind.PROFIT and document.available_profit is not None and subtotal > document.available_profit:
                raise ValidationError("Proposed allocations exceed the declared available profit.")
            total = subtotal
            if document.kind == TransactionKind.RATE_FIX:
                total = difference
            elif document.kind in PRODUCTION_KINDS:
                total = subtotal + document.milling_cost + document.labour_cost + document.electricity_cost + document.other_cost
            elif document.kind in HEADER_ONLY_KINDS:
                total = document.scheduled_amount or Decimal("0.00")
            if document.kind in TRADE_KINDS:
                if document.discount_amount > subtotal:
                    raise ValidationError("Header discount exceeds the line subtotal.")
                total = subtotal - document.discount_amount + document.freight_amount + document.loading_amount
                if document.settlement_amount > total:
                    raise ValidationError("Draft settlement exceeds the proposed total.")
            for name, value in (("subtotal", subtotal), ("total_amount", total), ("original_amount", original), ("revised_amount", revised), ("difference_amount", difference)):
                try:
                    document._meta.get_field(name).clean(value, document)
                except ValidationError as exc:
                    raise ValidationError(f"{name} exceeds the supported precision.") from exc
        self.subtotal, self.original_amount, self.revised_amount, self.difference_amount = subtotal, original, revised, difference
        self.total_amount = total


# Header-only documents submit zero rows (TOTAL_FORMS=INITIAL_FORMS=0).
# The same formset exposes the server-calculated scheduled amount.
TransactionLineFormSet = inlineformset_factory(
    TransactionDocument, TransactionLine, fk_name="document",
    form=TransactionLineForm, formset=BaseTransactionLineFormSet,
    fields=_LINE_FIELDS, extra=0, can_delete=True,
    min_num=0, validate_min=False, max_num=100, validate_max=True, absolute_max=125,
)


class LabourWorkRateForm(_ScopedTransactionModelForm):
    class Meta:
        model = LabourWorkRate
        fields = ("work_name", "unit_name", "rate", "is_active")

    def __init__(self, *args, company, **kwargs):
        _require_company(company)
        self.company = company
        super().__init__(*args, **kwargs)
        if self.instance.company_id not in (None, company.pk):
            raise ValueError("Cannot edit another company's labour rate.")
        self.instance.company = company
        _style_transaction_fields(self)
        self.fields["rate"].required = True

    def validate_unique(self):
        super().validate_unique()
        data = self.cleaned_data
        if data.get("work_name") and data.get("unit_name") and LabourWorkRate.objects.filter(
            company_id=self.company.pk, work_name=data["work_name"], unit_name=data["unit_name"],
        ).exclude(pk=self.instance.pk).exists():
            self.add_error(None, "This company already has a labour rate for that work and unit.")


_TARGET_FIELDS = TransactionAuthorization.TARGET_FIELDS


class _TransactionTargetForm(_ScopedTransactionModelForm):
    """Select a target within the tenant; never trust a submitted target version."""
    def __init__(self, *args, company, actor, **kwargs):
        _require_company(company)
        if actor is None or not actor.pk:
            raise ValueError("An authenticated saved user is required.")
        self.company, self.actor = company, actor
        super().__init__(*args, **kwargs)
        if self.instance.company_id not in (None, company.pk):
            raise ValueError("Cannot access another company's request.")
        self.instance.company = company
        for name in _TARGET_FIELDS:
            if name not in self.fields:
                continue
            model = self.fields[name].queryset.model
            _scope_form_fk(self, name, model.objects.filter(status=TransactionDraftStatus.DRAFT))
            if self.instance.pk:
                self.fields[name].disabled = True
        _style_transaction_fields(self)

    def clean(self):
        cleaned = super().clean()
        if self.instance.pk:
            return cleaned
        targets = [cleaned[name] for name in _TARGET_FIELDS if cleaned.get(name)]
        if len(targets) != 1:
            raise ValidationError("Select exactly one transaction target.")
        self.instance.target_version = targets[0].version
        return cleaned


class TransactionAuthorizationForm(_TransactionTargetForm):
    """T25: New pending approval request, with a server-owned requester."""
    class Meta:
        model = TransactionAuthorization
        fields = ("kind", *_TARGET_FIELDS, "request_note")

    def __init__(self, *args, company, actor, kind=None, **kwargs):
        super().__init__(*args, company=company, actor=actor, **kwargs)
        if self.instance.pk:
            raise ValueError("Issued authorization requests cannot be edited.")
        self.instance.requested_by = actor
        if kind is not None:
            if kind not in TransactionAuthorization.Kind.values:
                raise ValueError("Unsupported authorization kind.")
            self.instance.kind = kind
            self.fields["kind"].choices = [(kind, TransactionAuthorization.Kind(kind).label)]
            self.fields["kind"].initial = kind
            self.initial["kind"] = kind
            self.fields["kind"].disabled = True


class TransactionAuthorizationDecisionForm(forms.Form):
    decision = forms.ChoiceField(choices=[(x, x.label) for x in (
        TransactionAuthorization.Status.APPROVED, TransactionAuthorization.Status.REJECTED,
        TransactionAuthorization.Status.CANCELLED,
    )])
    reason = forms.CharField(required=False, max_length=3000, widget=forms.Textarea(attrs={"rows": 3}))

    def clean(self):
        data = super().clean()
        if data.get("decision") in (TransactionAuthorization.Status.REJECTED, TransactionAuthorization.Status.CANCELLED) and not data.get("reason"):
            self.add_error("reason", "Enter a decision reason.")
        return data


class TransactionPostingPlanForm(_TransactionTargetForm):
    """T28: Proposed entries only. Target/version fixed after creation."""
    class Meta:
        model = TransactionPostingPlan
        fields = (*_TARGET_FIELDS, "posting_date", "rule_version")

    def __init__(self, *args, company, actor, **kwargs):
        super().__init__(*args, company=company, actor=actor, **kwargs)
        if not self.instance.pk:
            self.instance.created_by = actor

    def clean(self):
        data = super().clean()
        if self.instance.status != TransactionPostingPlan.Status.DRAFT:
            raise ValidationError("Only draft posting plans can be edited.")
        return data


class TransactionPostingEntryForm(_ScopedTransactionModelForm):
    class Meta:
        model = TransactionPostingEntry
        fields = ("kind", "account", "product", "godown", "stock_unit", "quantity_delta", "debit", "credit", "explanation", "sort_order")

    def __init__(self, *args, company, plan, **kwargs):
        _require_company(company)
        if not isinstance(plan, TransactionPostingPlan) or plan.company_id != company.pk:
            raise ValueError("A company-scoped posting plan is required.")
        self.company, self.plan = company, plan
        super().__init__(*args, **kwargs)
        if self.instance.pk and self.instance.plan_id != plan.pk:
            raise ValueError("Cannot move a posting entry to another plan.")
        self.instance.plan = plan
        for name in ("account", "product", "godown"):
            _scope_form_fk(self, name, retain_selected=True)
        _style_transaction_fields(self)

    def clean(self):
        data = super().clean()
        if self.plan.status != TransactionPostingPlan.Status.DRAFT:
            raise ValidationError("Only draft posting plans accept entries.")
        return data


class BaseTransactionPostingEntryFormSet(_StrictTransactionInlineFormSet):
    def __init__(self, *args, company, **kwargs):
        plan = kwargs.get("instance")
        kwargs["form_kwargs"] = {**kwargs.get("form_kwargs", {}), "company": company, "plan": plan}
        super().__init__(*args, company=company, **kwargs)
        self.debit_total = self.credit_total = None

    def clean(self):
        self.debit_total = self.credit_total = None
        super().clean()
        if not self.management_form.is_valid() or any(form.errors for form in self.forms if not self._should_delete_form(form)):
            return
        if self.instance.status != TransactionPostingPlan.Status.DRAFT:
            raise ValidationError("Only draft plans can be edited.")
        if not self.line_count:
            raise ValidationError("Enter at least one proposed posting entry.")
        with localcontext() as ctx:
            ctx.prec = 64
            self.debit_total = sum((form.instance.debit for form in self.active_forms), Decimal("0.00"))
            self.credit_total = sum((form.instance.credit for form in self.active_forms), Decimal("0.00"))
        # Unbalanced proposals may be saved as drafts; review must reject them.


TransactionPostingEntryFormSet = inlineformset_factory(
    TransactionPostingPlan, TransactionPostingEntry, fk_name="plan",
    form=TransactionPostingEntryForm, formset=BaseTransactionPostingEntryFormSet,
    fields=TransactionPostingEntryForm.Meta.fields, extra=0, can_delete=True,
    min_num=1, validate_min=True, max_num=100, validate_max=True, absolute_max=125,
)


class TransactionPostingReviewForm(forms.Form):
    decision = forms.ChoiceField(choices=[(x, x.label) for x in (
        TransactionPostingPlan.Status.REVIEWED, TransactionPostingPlan.Status.CANCELLED,
    )])
    version = forms.IntegerField(min_value=1, max_value=2147483647)
    reason = forms.CharField(min_length=3, max_length=3000, widget=forms.Textarea(attrs={"rows": 3}))


class TransactionReconciliationForm(_ScopedTransactionModelForm):
    """Record evidence against a reviewed proposed entry, not a ledger post."""
    class Meta:
        model = TransactionReconciliation
        fields = ("plan", "entry", "basis", "comparison_unit", "observed_value", "evidence_reference", "notes")

    def __init__(self, *args, company, actor, **kwargs):
        _require_company(company)
        if actor is None or not actor.pk:
            raise ValueError("An authenticated saved user is required.")
        self.company, self.actor = company, actor
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            raise ValueError("Reconciliation records cannot be edited.")
        if self.instance.company_id not in (None, company.pk):
            raise ValueError("Cannot reconcile another company's entry.")
        self.instance.company = company
        self.instance.checked_by = actor
        plans = TransactionPostingPlan.objects.filter(company_id=company.pk, status=TransactionPostingPlan.Status.REVIEWED)
        self.fields["plan"].queryset = plans.order_by("-pk")
        self.fields["entry"].queryset = TransactionPostingEntry.objects.filter(plan__in=plans).order_by("plan_id", "sort_order", "pk")
        _style_transaction_fields(self)
        self.fields["observed_value"].required = True


class TransactionVoidForm(forms.Form):
    version = forms.IntegerField(min_value=1, max_value=2147483647)
    reason = forms.CharField(min_length=3, max_length=300, widget=forms.Textarea(attrs={"rows": 3}))
