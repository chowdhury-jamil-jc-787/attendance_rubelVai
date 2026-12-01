
"""Atomic, audited ERP transaction draft operations.

T01: Cash Transaction drafts (existing public service API unchanged).
T02: Purchase/Sales drafts with company-scoped product lines.
T03: Batch drafts with company-scoped product quantities.
T04: Purchase Mon Rate drafts with server-calculated amounts.

No function in this module posts to accounting ledgers, account balances,
StockBalance, or StockMovement. Views must authorize company module actions.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from companies.activity_audit import record_company_activity
from companies.models import Company

from .models import (
    BatchLine,
    BatchTransaction,
    CashTransaction,
    PurchaseMonLine,
    PurchaseMonTransaction,
    PurchaseSaleLine,
    PurchaseSaleTransaction,
    TransactionSequence,
)

MODULE_KEY = "transaction"


# ============================================================
# T01: EXISTING CASH TRANSACTION SERVICES — UNCHANGED
# ============================================================


def _username(actor):
    return str(actor.get_username())[:150]


def snapshot(row):
    return {
        "reference": row.reference,
        "transaction_date": row.transaction_date.isoformat(),
        "entry_type": row.entry_type,
        "direction": row.direction,
        "account_id": row.account_id,
        "transfer_account_id": row.transfer_account_id,
        "amount": str(row.amount),
        "description": row.description,
        "status": row.status,
        "version": row.version,
        "void_reason": row.void_reason,
    }


def _audit(row, actor, action, before=None):
    record_company_activity(
        company=row.company, actor=actor, module_key=MODULE_KEY,
        entity_type="cash_transaction", record_pk=row.pk,
        record_label=row.reference, action=action,
        before=before, after=snapshot(row),
    )


@transaction.atomic
def save_draft(*, company, actor, form, row=None, before=None):
    # Lock parent consistently before sequence creation; safe across concurrent
    # inserts for the same company on transactional engines such as InnoDB.
    if row is None:
        Company.objects.select_for_update().get(pk=company.pk)
        item = form.save(commit=False)
        item.company = company
        sequence, _ = TransactionSequence.objects.select_for_update().get_or_create(
            company=company, year=item.transaction_date.year, kind="CASH",
        )
        sequence.last_number += 1
        sequence.save(update_fields=["last_number"])
        item.reference = (
            f"CT-{company.code[:10]}-{item.transaction_date.year}-{sequence.last_number:06d}"
        )
        item.created_by = actor
        item.created_by_username = _username(actor)
        item.updated_by_username = _username(actor)
        item.save()
        _audit(item, actor, "create")
        return item
    # Caller must select and lock the existing row; never edit a VOID document.
    before = before if before is not None else snapshot(row)
    item = form.save(commit=False)
    item.company = company
    item.reference = row.reference
    item.created_by_id = row.created_by_id
    item.created_by_username = row.created_by_username
    item.updated_by_username = _username(actor)
    item.version = row.version + 1
    item.save()
    _audit(item, actor, "update", before)
    return item


@transaction.atomic
def void_draft(*, row, actor, reason):
    if row.status != CashTransaction.Status.DRAFT:
        raise ValueError("Only draft transactions can be voided.")
    before = snapshot(row)
    row.status = CashTransaction.Status.VOID
    row.void_reason = reason.strip()
    row.voided_at = timezone.now()
    row.voided_by = actor
    row.updated_by_username = _username(actor)
    row.version += 1
    row.save()
    _audit(row, actor, "void", before)
    return row


# ============================================================
# T02: PURCHASE / SALES DRAFT SERVICES
# ============================================================


def purchase_sale_snapshot(row):
    """Read a complete, JSON-safe document snapshot for audit/history."""
    lines = PurchaseSaleLine.objects.filter(document_id=row.pk).order_by(
        "sort_order", "pk"
    ).values(
        "id", "product_id", "product_name", "product_code", "unit_name",
        "quantity_unit", "quantity", "rate", "discount_amount",
        "line_total", "sort_order",
    )
    return {
        "reference": row.reference,
        "document_type": row.document_type,
        "transaction_date": row.transaction_date.isoformat(),
        "account_id": row.account_id,
        "supplier_id": row.supplier_id,
        "source_purchase_order_id": row.source_purchase_order_id,
        "godown_id": row.godown_id,
        "transport_id": row.transport_id,
        "payment_mode": row.payment_mode,
        "external_reference": row.external_reference,
        "subtotal": str(row.subtotal),
        "discount_amount": str(row.discount_amount),
        "freight_amount": str(row.freight_amount),
        "total": str(row.total),
        "settlement_amount": str(row.settlement_amount),
        "notes": row.notes,
        "status": row.status,
        "version": row.version,
        "void_reason": row.void_reason,
        "lines": [
            {
                **{
                    key: value for key, value in line.items()
                    if key not in (
                        "quantity", "rate", "discount_amount", "line_total"
                    )
                },
                "quantity": str(line["quantity"]),
                "rate": str(line["rate"]),
                "discount_amount": str(line["discount_amount"]),
                "line_total": str(line["line_total"]),
            }
            for line in lines
        ],
    }


def _audit_purchase_sale(row, actor, action, before=None):
    record_company_activity(
        company=row.company,
        actor=actor,
        module_key=MODULE_KEY,
        entity_type="purchase_sale_transaction",
        record_pk=row.pk,
        record_label=row.reference,
        action=action,
        before=before,
        after=purchase_sale_snapshot(row),
    )


def _check_purchase_sale_form_context(*, company, form, line_formset, row):
    """Reject mismatched company/document instances before touching records."""
    if not company or not company.pk:
        raise ValueError("A saved company is required.")
    if form.company.pk != company.pk or line_formset.company.pk != company.pk:
        raise ValueError("The submitted forms belong to a different company.")
    if row is None:
        if form.instance.pk or line_formset.instance.pk:
            raise ValueError("New documents must use new form instances.")
    elif (
        not row.pk
        or form.instance.pk != row.pk
        or line_formset.instance.pk != row.pk
    ):
        raise ValueError("The submitted forms must reference the same document.")


@transaction.atomic
def save_purchase_sale_draft(*, company, actor, form, line_formset, row=None):
    """Create/update a draft with all product lines in one database transaction.

    Bind PurchaseSaleLineFormSet to a new/saved PurchaseSaleTransaction and
    PurchaseSaleDraftForm to the SAME document. Pass both bound forms here.
    This function validates lines first and recalculates header totals before
    save; it never trusts subtotal/total sent by the browser.

    For updates, row is the version read before the save attempt. The service
    locks a fresh row and rejects stale versions to prevent lost updates.
    """
    _check_purchase_sale_form_context(
        company=company, form=form, line_formset=line_formset, row=row,
    )

    if row is None:
        Company.objects.select_for_update().get(pk=company.pk)
        existing = None
        before = None
    else:
        existing = PurchaseSaleTransaction.objects.select_for_update().get(
            pk=row.pk, company_id=company.pk,
        )
        if existing.version != row.version:
            raise ValidationError(
                "This draft was modified by another user. Reload and try again."
            )
        if existing.status != PurchaseSaleTransaction.Status.DRAFT:
            raise ValidationError("Only draft documents may be edited.")
        before = purchase_sale_snapshot(existing)
        form.instance = existing
        line_formset.instance = existing

    if not line_formset.is_valid():
        raise ValidationError(
            "Product lines are invalid. Check the line formset errors."
        )

    if line_formset.subtotal is None:
        raise ValidationError("Cannot calculate the product subtotal.")

    # Force form re-validation after assigning the trusted line subtotal;
    # Django's ModelForm._post_clean validates the derived header totals.
    form.line_subtotal = line_formset.subtotal
    form.full_clean()
    if not form.is_valid():
        raise ValidationError(
            "The document header is invalid. Check the header form errors."
        )

    item = form.save(commit=False)
    item.company = company
    item.subtotal = line_formset.subtotal
    item.total = (
        item.subtotal - item.discount_amount + item.freight_amount
    )
    item.updated_by_username = _username(actor)

    if existing is None:
        kind = item.document_type
        if kind not in (
            PurchaseSaleTransaction.DocumentType.PURCHASE,
            PurchaseSaleTransaction.DocumentType.SALE,
        ):
            raise ValidationError("Invalid document type.")
        sequence, _ = TransactionSequence.objects.select_for_update().get_or_create(
            company=company, year=item.transaction_date.year, kind=kind,
        )
        sequence.last_number += 1
        sequence.save(update_fields=["last_number"])
        prefix = (
            "PU" if kind == PurchaseSaleTransaction.DocumentType.PURCHASE
            else "SA"
        )
        item.reference = (
            f"{prefix}-{company.code[:10]}-"
            f"{item.transaction_date.year}-{sequence.last_number:06d}"
        )
        item.created_by = actor
        item.created_by_username = _username(actor)
        item.status = PurchaseSaleTransaction.Status.DRAFT
        item.version = 1
    else:
        item.reference = existing.reference
        item.document_type = existing.document_type
        item.created_by_id = existing.created_by_id
        item.created_by_username = existing.created_by_username
        item.status = existing.status
        item.version = existing.version + 1

    item.save()

    line_formset.instance = item
    changed_lines = line_formset.save(commit=False)
    deleted_lines = list(line_formset.deleted_objects)

    for line in deleted_lines:
        if line.document_id != item.pk:
            raise ValidationError("Cannot delete a line from another document.")
        line.delete()

    for line in changed_lines:
        if line.pk and line.document_id != item.pk:
            raise ValidationError("Cannot change a line from another document.")
        line.document = item
        line.save()

    persisted = PurchaseSaleLine.objects.filter(document_id=item.pk)
    if not persisted.exists():
        raise ValidationError("At least one product line is required.")
    if persisted.exclude(product__company_id=company.pk).exists():
        raise ValidationError("All products must belong to the company.")

    stored_total = persisted.aggregate(value=Sum("line_total"))["value"]
    if stored_total is None or stored_total != item.subtotal:
        raise ValidationError(
            "Product totals did not match. No changes were saved."
        )

    _audit_purchase_sale(
        item, actor, "create" if existing is None else "update", before,
    )
    return item


@transaction.atomic
def void_purchase_sale_draft(*, company, actor, row, reason):
    """Void a draft without deleting its lines or reversing posted data."""
    if not company or not company.pk or not row or not row.pk:
        raise ValueError("A company and a saved document are required.")
    reason = (reason or "").strip()
    if not reason or len(reason) > 300:
        raise ValidationError("A void reason of 1–300 characters is required.")

    item = PurchaseSaleTransaction.objects.select_for_update().get(
        pk=row.pk, company_id=company.pk,
    )
    if item.version != row.version:
        raise ValidationError(
            "This draft was modified by another user. Reload and try again."
        )
    if item.status != PurchaseSaleTransaction.Status.DRAFT:
        raise ValidationError("Only draft documents can be voided.")

    before = purchase_sale_snapshot(item)
    item.status = PurchaseSaleTransaction.Status.VOID
    item.void_reason = reason
    item.voided_at = timezone.now()
    item.voided_by = actor
    item.updated_by_username = _username(actor)
    item.version += 1
    item.save()
    _audit_purchase_sale(item, actor, "void", before)
    return item


# ============================================================
# T03: BATCH TRANSACTION DRAFT SERVICES
# ============================================================


def batch_snapshot(row):
    """Capture a JSON-safe batch header and all persisted product lines."""
    lines = BatchLine.objects.filter(batch_id=row.pk).order_by(
        "sort_order", "pk"
    ).values(
        "id", "product_id", "product_name", "product_code",
        "unit_name", "quantity", "line_note", "sort_order",
    )
    return {
        "reference": row.reference,
        "batch_date": row.batch_date.isoformat(),
        "batch_label": row.batch_label,
        "godown_id": row.godown_id,
        "notes": row.notes,
        "status": row.status,
        "version": row.version,
        "void_reason": row.void_reason,
        "voided_at": row.voided_at.isoformat() if row.voided_at else None,
        "voided_by_id": row.voided_by_id,
        "created_by_username": row.created_by_username,
        "updated_by_username": row.updated_by_username,
        "lines": [
            {**line, "quantity": str(line["quantity"])}
            for line in lines
        ],
    }


def _audit_batch(row, actor, action, before=None):
    record_company_activity(
        company=row.company,
        actor=actor,
        module_key=MODULE_KEY,
        entity_type="batch_transaction",
        record_pk=row.pk,
        record_label=row.reference,
        action=action,
        before=before,
        after=batch_snapshot(row),
    )


def _check_batch_form_context(*, company, form, line_formset, row):
    """Ensure header, lines, and requested batch belong to the same tenant."""
    if company is None or company.pk is None:
        raise ValueError("A saved company is required.")

    if (
        getattr(form, "company", None) is None
        or getattr(line_formset, "company", None) is None
        or form.company.pk != company.pk
        or line_formset.company.pk != company.pk
    ):
        raise ValueError("The forms belong to another company.")

    if row is None:
        if form.instance.pk or line_formset.instance.pk:
            raise ValueError("New batches must use unsaved form instances.")
        if (
            form.instance.company_id not in (None, company.pk)
            or line_formset.instance.company_id not in (None, company.pk)
        ):
            raise ValueError("New batch instances belong to another company.")
    elif (
        not row.pk
        or row.company_id != company.pk
        or form.instance.pk != row.pk
        or line_formset.instance.pk != row.pk
    ):
        raise ValueError("Both forms must reference this company's batch.")


@transaction.atomic
def save_batch_draft(*, company, actor, form, line_formset, row=None):
    """Atomically create/edit one batch and its products, with audit history.

    Supply BatchDraftForm and BatchLineFormSet for the same batch instance.
    For edits, row is the version originally loaded by the caller.
    Authorization is the responsibility of the calling view.
    This service does not create stock movements or financial entries.
    """
    _check_batch_form_context(
        company=company, form=form, line_formset=line_formset, row=row,
    )

    if row is None:
        # Lock the company before allocating a per-company/year sequence.
        Company.objects.select_for_update().get(pk=company.pk)
        existing = None
        before = None
    else:
        existing = BatchTransaction.objects.select_for_update().get(
            pk=row.pk, company_id=company.pk,
        )
        if existing.version != row.version:
            raise ValidationError(
                "This batch changed since you opened it. Reload and try again."
            )
        if existing.status != BatchTransaction.Status.DRAFT:
            raise ValidationError("Only draft batches may be edited.")
        before = batch_snapshot(existing)
        form.instance = existing
        line_formset.instance = existing

    if not line_formset.is_valid():
        raise ValidationError(
            "Batch product lines are invalid. Check the line formset errors."
        )
    if line_formset.line_count < 1:
        raise ValidationError("At least one batch product line is required.")

    # Revalidate the header after assigning the locked instance, as with T02.
    form.full_clean()
    if not form.is_valid():
        raise ValidationError(
            "The batch header is invalid. Check the header form errors."
        )

    item = form.save(commit=False)
    item.company = company
    item.updated_by_username = _username(actor)

    if existing is None:
        sequence, _ = TransactionSequence.objects.select_for_update().get_or_create(
            company=company, year=item.batch_date.year, kind="BATCH",
        )
        sequence.last_number += 1
        sequence.save(update_fields=["last_number"])
        item.reference = (
            f"BA-{company.code[:10]}-{item.batch_date.year}-"
            f"{sequence.last_number:06d}"
        )
        item.created_by = actor
        item.created_by_username = _username(actor)
        item.status = BatchTransaction.Status.DRAFT
        item.version = 1
    else:
        item.reference = existing.reference
        item.created_by_id = existing.created_by_id
        item.created_by_username = existing.created_by_username
        item.status = existing.status
        item.version = existing.version + 1

    item.save()

    line_formset.instance = item
    changed_lines = line_formset.save(commit=False)
    deleted_lines = list(line_formset.deleted_objects)

    for line in deleted_lines:
        if line.batch_id != item.pk:
            raise ValidationError("Cannot delete a line from another batch.")
        line.delete()

    for line in changed_lines:
        if line.pk and line.batch_id != item.pk:
            raise ValidationError("Cannot move a line from another batch.")
        line.batch = item
        line.save()

    persisted = BatchLine.objects.filter(batch_id=item.pk)
    if not persisted.exists():
        raise ValidationError("At least one batch product line is required.")
    if persisted.exclude(product__company_id=company.pk).exists():
        raise ValidationError("Batch products must belong to the company.")
    if persisted.count() > 100:
        raise ValidationError("A batch cannot contain more than 100 product lines.")

    _audit_batch(item, actor, "create" if existing is None else "update", before)
    return item


@transaction.atomic
def void_batch_draft(*, company, actor, row, reason):
    """Void a draft batch; preserve its line items and audit trail."""
    if company is None or company.pk is None or row is None or not row.pk:
        raise ValueError("A company and a saved batch are required.")

    reason = (reason or "").strip()
    if not 3 <= len(reason) <= 300:
        raise ValidationError("A void reason of 3-300 characters is required.")

    item = BatchTransaction.objects.select_for_update().get(
        pk=row.pk, company_id=company.pk,
    )
    if item.version != row.version:
        raise ValidationError(
            "This batch changed since you opened it. Reload and try again."
        )
    if item.status != BatchTransaction.Status.DRAFT:
        raise ValidationError("Only draft batches may be voided.")

    before = batch_snapshot(item)
    item.status = BatchTransaction.Status.VOID
    item.void_reason = reason
    item.voided_at = timezone.now()
    item.voided_by = actor
    item.updated_by_username = _username(actor)
    item.version += 1
    item.save()
    _audit_batch(item, actor, "void", before)
    return item

# ============================================================
# T04: PURCHASE MON RATE DRAFT SERVICES
# ============================================================

PURCHASE_MON_SEQUENCE_KIND = "PURCHASE_MON"


def purchase_mon_snapshot(row):
    """Return the complete persisted draft as JSON-safe audit data."""
    lines = PurchaseMonLine.objects.filter(
        document_id=row.pk,
    ).order_by("sort_order", "pk").values(
        "id", "product_id", "product_name", "product_code", "unit_name",
        "quantity_mon", "rate_per_mon", "line_total", "line_note", "sort_order",
    )
    return {
        "reference": row.reference,
        "purchase_date": row.purchase_date.isoformat(),
        "account_id": row.account_id,
        "supplier_id": row.supplier_id,
        "godown_id": row.godown_id,
        "transport_id": row.transport_id,
        "external_reference": row.external_reference,
        "total_amount": str(row.total_amount),
        "notes": row.notes,
        "status": row.status,
        "version": row.version,
        "void_reason": row.void_reason,
        "voided_at": row.voided_at.isoformat() if row.voided_at else None,
        "voided_by_id": row.voided_by_id,
        "created_by_username": row.created_by_username,
        "updated_by_username": row.updated_by_username,
        "lines": [
            {
                **line,
                "quantity_mon": str(line["quantity_mon"]),
                "rate_per_mon": str(line["rate_per_mon"]),
                "line_total": str(line["line_total"]),
            }
            for line in lines
        ],
    }


def _audit_purchase_mon(row, actor, action, before=None):
    record_company_activity(
        company=row.company,
        actor=actor,
        module_key=MODULE_KEY,
        entity_type="purchase_mon_transaction",
        record_pk=row.pk,
        record_label=row.reference,
        action=action,
        before=before,
        after=purchase_mon_snapshot(row),
    )


def _check_purchase_mon_form_context(*, company, form, line_formset, row):
    """Require bound forms for one tenant and one document identity."""
    from .forms import PurchaseMonDraftForm, BasePurchaseMonLineFormSet

    if company is None or company.pk is None:
        raise ValueError("A saved company is required.")
    if not isinstance(form, PurchaseMonDraftForm) or not isinstance(
        line_formset, BasePurchaseMonLineFormSet,
    ):
        raise ValueError("Purchase Mon header and line forms are required.")
    if not form.is_bound or not line_formset.is_bound:
        raise ValidationError("Both purchase forms must contain submitted data.")
    if form.company.pk != company.pk or line_formset.company.pk != company.pk:
        raise ValidationError("The purchase forms belong to another company.")
    for instance in (form.instance, line_formset.instance):
        if instance.company_id not in (None, company.pk):
            raise ValidationError("The purchase belongs to another company.")
    if row is None:
        if form.instance.pk is not None or line_formset.instance.pk is not None:
            raise ValidationError("New purchases require unsaved form instances.")
    elif (
        not isinstance(row, PurchaseMonTransaction)
        or row.pk is None
        or row.company_id != company.pk
        or form.instance.pk != row.pk
        or line_formset.instance.pk != row.pk
    ):
        raise ValidationError("Both forms must reference the same company's purchase.")


@transaction.atomic
def save_purchase_mon_draft(*, company, actor, form, line_formset, row=None):
    """Atomically save a purchase priced in Mon, its lines and audit event.

    The calling view must authorize the operation and check the client version
    on edits. Supply the original loaded row as `row` for an edit, not a row
    with a version overwritten from the browser. This service checks that
    version again after locking the persisted document.

    Forms are rebound under the lock so previously cached validation cannot
    bypass current line identities or company-scoped master-data validation.
    Totals are derived from rounded line amounts, not submitted totals.
    No conversions, stock movements or financial postings are made.
    """
    _check_purchase_mon_form_context(
        company=company, form=form, line_formset=line_formset, row=row,
    )

    creating = row is None
    before = None
    if creating:
        # The parent lock serializes creation of tenant/year sequence rows.
        Company.objects.select_for_update().get(pk=company.pk)
        item = PurchaseMonTransaction(company=company)
        locked_lines = PurchaseMonLine.objects.none()
    else:
        expected_version = row.version
        item = PurchaseMonTransaction.objects.select_for_update().filter(
            pk=row.pk, company_id=company.pk,
        ).first()
        if item is None:
            raise ValidationError("Purchase no longer exists in this company.")
        if item.version != expected_version:
            raise ValidationError(
                "This purchase was modified by another user. Reload and try again."
            )
        if item.status != PurchaseMonTransaction.Status.DRAFT:
            raise ValidationError("Only draft Mon purchases may be edited.")

        # Lock existing child rows in a stable order as well. Supported writes
        # to this document must acquire the parent lock before changing lines.
        locked_lines = PurchaseMonLine.objects.select_for_update().filter(
            document_id=item.pk,
        ).order_by("pk")
        list(locked_lines.values_list("pk", flat=True))
        before = purchase_mon_snapshot(item)

    # Construct fresh bound forms using the submitted data but the trusted
    # document instance. Do not rely on cached cleaned_data/instance values.
    checked_lines = type(line_formset)(
        data=line_formset.data,
        files=line_formset.files,
        instance=item,
        prefix=line_formset.prefix,
        company=company,
        queryset=locked_lines,
    )
    if not checked_lines.is_valid():
        messages = list(checked_lines.non_form_errors())
        for index, line_form in enumerate(checked_lines.forms, start=1):
            if checked_lines.can_delete and checked_lines._should_delete_form(line_form):
                continue
            for field, errors in line_form.errors.items():
                messages.extend(f"Line {index}, {field}: {error}" for error in errors)
        raise ValidationError(messages or ["Purchase product lines are invalid."])

    if not 1 <= checked_lines.line_count <= 100:
        raise ValidationError("A purchase requires between 1 and 100 product lines.")
    if checked_lines.total_amount is None or checked_lines.total_quantity_mon is None:
        raise ValidationError("Cannot calculate the purchase totals.")

    item.total_amount = checked_lines.total_amount
    checked_form = type(form)(
        data=form.data,
        files=form.files,
        instance=item,
        prefix=form.prefix,
        company=company,
    )
    if not checked_form.is_valid():
        raise ValidationError([
            f"{field}: {error}"
            for field, errors in checked_form.errors.items()
            for error in errors
        ] or ["The purchase header is invalid."])

    item = checked_form.save(commit=False)
    item.company = company
    item.total_amount = checked_lines.total_amount
    item.updated_by_username = _username(actor)

    if creating:
        sequence, _ = TransactionSequence.objects.select_for_update().get_or_create(
            company=company,
            year=item.purchase_date.year,
            kind=PURCHASE_MON_SEQUENCE_KIND,
        )
        sequence.last_number += 1
        sequence.save(update_fields=["last_number"])
        item.reference = (
            f"PM-{company.code[:10]}-{item.purchase_date.year}-"
            f"{sequence.last_number:06d}"
        )
        item.created_by = actor
        item.created_by_username = _username(actor)
        item.status = PurchaseMonTransaction.Status.DRAFT
        item.version = 1
    else:
        item.version = expected_version + 1

    item.save()

    checked_lines.instance = item
    changed_lines = checked_lines.save(commit=False)
    for line in checked_lines.deleted_objects:
        if line.document_id != item.pk:
            raise ValidationError("Cannot delete a line from another purchase.")
        line.delete()

    for line in changed_lines:
        if line.pk and line.document_id != item.pk:
            raise ValidationError("Cannot move a line from another purchase.")
        line.document = item
        line.save()

    # Reconcile stored rows against the validated request before committing.
    # The entire transaction, including the sequence and audit, rolls back
    # if the count, tenant, quantity or amount does not match.
    persisted = PurchaseMonLine.objects.filter(document_id=item.pk)
    if persisted.exclude(product__company_id=company.pk).exists():
        raise ValidationError("All purchase products must belong to the company.")
    totals = persisted.aggregate(
        amount=Sum("line_total"), quantity=Sum("quantity_mon"),
    )
    if (
        persisted.count() != checked_lines.line_count
        or totals["amount"] != item.total_amount
        or totals["quantity"] != checked_lines.total_quantity_mon
    ):
        raise ValidationError("Stored purchase lines do not match the validated totals.")

    _audit_purchase_mon(item, actor, "create" if creating else "update", before)
    return item


@transaction.atomic
def void_purchase_mon_draft(*, company, actor, row, reason):
    """Void a saved draft without changing its purchase amounts or lines."""
    if company is None or company.pk is None or row is None or not row.pk:
        raise ValueError("A company and a saved purchase are required.")
    if not isinstance(row, PurchaseMonTransaction) or row.company_id != company.pk:
        raise ValidationError("The purchase belongs to another company.")

    reason = (reason or "").strip()
    if not 3 <= len(reason) <= 300:
        raise ValidationError("A void reason of 3-300 characters is required.")

    item = PurchaseMonTransaction.objects.select_for_update().filter(
        pk=row.pk, company_id=company.pk,
    ).first()
    if item is None:
        raise ValidationError("Purchase no longer exists in this company.")
    if item.version != row.version:
        raise ValidationError(
            "This purchase was modified by another user. Reload and try again."
        )
    if item.status != PurchaseMonTransaction.Status.DRAFT:
        raise ValidationError("Only draft Mon purchases can be voided.")

    before = purchase_mon_snapshot(item)
    item.status = PurchaseMonTransaction.Status.VOID
    item.void_reason = reason
    item.voided_at = timezone.now()
    item.voided_by = actor
    item.updated_by_username = _username(actor)
    item.version += 1
    item.save()
    _audit_purchase_mon(item, actor, "void", before)
    return item


# ============================================================
# T05-T28: CONSOLIDATED, AUDITED DRAFT WORKFLOWS
# ============================================================
# The existing T01-T04 service APIs above are unchanged. All new writes use
# company-first locks, followed by affected documents and child rows. The company lock also
# serializes sequence allocation and duplicate approval requests. The older
# services retain their existing locking protocol; see integration notes.
# Approval and reconciliation are proposal workflows, NEVER ledger posting.

from datetime import date, datetime, time
from decimal import localcontext
from django.core.exceptions import PermissionDenied
from django.db.models.deletion import ProtectedError

from companies.company_access import CompanyAccess
from companies.models import CompanyMembership, CompanyModule
from .models import (
    LabourWorkRate, TransactionDocument, TransactionLine, TransactionKind,
    TransactionDraftStatus, TransactionLineRole, TransactionAuthorization,
    TransactionPostingPlan, TransactionPostingEntry, TransactionReconciliation,
    TRANSACTION_SEQUENCE_KEYS, TRANSACTION_REFERENCE_PREFIXES,
    POSTING_PLAN_SEQUENCE_KEY, POSTING_PLAN_REFERENCE_PREFIX,
    PRODUCTION_KINDS, TRADE_KINDS,
)
from .forms import (
    TransactionDocumentForm, BaseTransactionLineFormSet, LabourWorkRateForm,
    TransactionAuthorizationForm, TransactionAuthorizationDecisionForm,
    TransactionPostingPlanForm, BaseTransactionPostingEntryFormSet,
    TransactionPostingReviewForm, TransactionReconciliationForm,
    TransactionVoidForm, HEADER_ONLY_KINDS,
)


class TransactionConflict(ValidationError):
    """A stale version or closed workflow; callers should return HTTP 409."""


def _tx_access(company, actor, action, *, checker=False):
    """Enforce existing company grants, even for non-HTTP callers.

    Until dedicated approval grants exist, reviewers require roles.manage
    AND transaction edit/view. Maker/checker separation is checked separately.
    """
    if not getattr(company, 'pk', None) or not getattr(actor, 'pk', None):
        raise PermissionDenied('A saved company and authenticated user are required.')
    if not getattr(actor, 'is_authenticated', False) or not getattr(actor, 'is_active', False):
        raise PermissionDenied('An active authenticated user is required.')
    membership = None
    if not actor.is_superuser:
        membership = CompanyMembership.objects.select_related('role').filter(
            company_id=company.pk, user_id=actor.pk, is_active=True,
        ).first()
        if membership is None or membership.role.company_id != company.pk:
            raise PermissionDenied('Company membership is required.')
    access = CompanyAccess(company=company, user=actor, membership=membership)
    if (not company.is_active or not CompanyModule.objects.filter(
        company_id=company.pk, module_key=MODULE_KEY, is_active=True,
    ).exists() or not access.can_module(MODULE_KEY, 'view')
            or not access.can_module(MODULE_KEY, action)
            or (checker and not access.can('roles.manage'))):
        raise PermissionDenied('You do not have permission for this transaction operation.')
    return access


def _tx_lock_company(company, actor, action, *, checker=False):
    if not getattr(company, 'pk', None):
        raise PermissionDenied('A saved company is required.')
    current = Company.objects.select_for_update().filter(pk=company.pk).first()
    if current is None:
        raise PermissionDenied('Company is unavailable.')
    _tx_access(current, actor, action, checker=checker)
    return current


def _tx_lock_row(model, company, row):
    if not isinstance(row, model) or not row.pk or row.company_id != company.pk:
        raise ValidationError('Select a saved record from the current company.')
    current = model.objects.select_for_update().filter(pk=row.pk, company_id=company.pk).first()
    if current is None:
        raise TransactionConflict('The record no longer exists. Reload and retry.')
    return current


def _tx_version(current, expected):
    if current.version != expected:
        raise TransactionConflict('This record has changed. Reload and try again.')


def _tx_draft(current):
    if current.status != TransactionDraftStatus.DRAFT:
        raise TransactionConflict('Only draft documents can be changed.')


def _tx_json(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime, time)):
        return value.isoformat()
    return value


def _tx_fields_snapshot(row):
    return {field.attname: _tx_json(getattr(row, field.attname))
            for field in row._meta.concrete_fields}


def transaction_document_snapshot(row):
    result = _tx_fields_snapshot(row)
    result['lines'] = [_tx_fields_snapshot(line) for line in
                       TransactionLine.objects.filter(document_id=row.pk).order_by('sort_order', 'pk')]
    return result


def transaction_posting_plan_snapshot(row):
    result = _tx_fields_snapshot(row)
    result['entries'] = [_tx_fields_snapshot(entry) for entry in
                         TransactionPostingEntry.objects.filter(plan_id=row.pk).order_by('sort_order', 'pk')]
    return result


def _tx_audit(row, actor, action, before=None, *, snapshot_fn=_tx_fields_snapshot):
    record_company_activity(
        company=row.company, actor=actor, module_key=MODULE_KEY,
        entity_type={
            TransactionDocument: "transaction_document",
            LabourWorkRate: "labour_work_rate",
            TransactionAuthorization: "transaction_authorization",
            TransactionPostingPlan: "transaction_posting_plan",
            TransactionReconciliation: "transaction_reconciliation",
        }[type(row)], record_pk=row.pk,
        record_label=getattr(row, 'reference', None) or str(row)[:255],
        action=action, before=before, after=snapshot_fn(row),
    )


def _tx_reference(company, year, sequence_key, prefix):
    sequence, _ = TransactionSequence.objects.select_for_update().get_or_create(
        company=company, year=year, kind=sequence_key,
    )
    sequence.last_number += 1
    sequence.save(update_fields=['last_number'])
    return f'{prefix}-{company.code[:10]}-{year}-{sequence.last_number:06d}'


def _tx_check_form(form, form_class, company, row, *, instance=True):
    if not isinstance(form, form_class) or not form.is_bound:
        raise ValidationError('A bound form of the expected type is required.')
    if getattr(getattr(form, 'company', None), 'pk', None) != company.pk:
        raise ValidationError('The form belongs to another company.')
    if instance:
        expected = row.pk if row is not None else None
        if form.instance.pk != expected or form.instance.company_id != company.pk:
            raise ValidationError('The form does not match the requested record.')


def _tx_check_formset(formset, formset_class, company, row):
    if not isinstance(formset, formset_class) or not formset.is_bound:
        raise ValidationError('A bound line formset of the expected type is required.')
    if formset.company.pk != company.pk or formset.instance.company_id != company.pk:
        raise ValidationError('The lines belong to another company.')
    if formset.instance.pk != (row.pk if row is not None else None):
        raise ValidationError('The lines do not match the requested record.')


def _tx_form_errors(form):
    return [f'{field}: {message}' for field, messages in form.errors.items() for message in messages]


def _tx_require_valid(form):
    if not form.is_valid():
        raise ValidationError(_tx_form_errors(form) or ['Invalid form submission.'])


def _tx_require_valid_lines(formset):
    if not formset.is_valid():
        errors = list(formset.non_form_errors())
        for index, form in enumerate(formset.forms, 1):
            if formset.can_delete and formset._should_delete_form(form):
                continue
            errors.extend(f'Line {index}, {message}' for message in _tx_form_errors(form))
        raise ValidationError(errors or ['Invalid line submission.'])


def _tx_rebind(form, instance, **kwargs):
    return type(form)(data=form.data, files=form.files, prefix=form.prefix,
                      instance=instance, **kwargs)


def _tx_rebind_lines(formset, instance, company):
    return type(formset)(data=formset.data, files=formset.files,
                         prefix=formset.prefix, instance=instance, company=company)


def _tx_lock_children(model, parent_field, parent):
    if parent.pk:
        list(model.objects.select_for_update().filter(**{parent_field: parent.pk}).order_by('pk').values_list('pk', flat=True))


def _tx_save_lines(formset, parent, parent_field):
    """Persist the validated formset; preserve existing IDs and protected links."""
    formset.instance = parent
    changed = formset.save(commit=False)
    for line in formset.deleted_objects:
        if getattr(line, parent_field + '_id') != parent.pk:
            raise ValidationError('Cannot delete a line from another record.')
        try:
            line.delete()
        except ProtectedError as exc:
            raise ValidationError('This line is retained by a dependent transaction for audit and cannot be deleted.') from exc
    for line in changed:
        if line.pk and getattr(line, parent_field + '_id') != parent.pk:
            raise ValidationError('Cannot move a line from another record.')
        setattr(line, parent_field, parent)
        line.save()
    return formset.model.objects.filter(**{parent_field + '_id': parent.pk})


def _tx_lock_sources(item):
    """Lock referenced transaction headers before validating source snapshots.

    No inference of conversion factors, costs, serial inventory or rates.
    Model/form validators check source kinds and their captured versions.
    """
    for field in ('source_purchase', 'source_purchase_mon', 'source_document', 'production_factor', 'batch'):
        pk = getattr(item, field + '_id')
        if pk is None:
            continue
        model = item._meta.get_field(field).remote_field.model
        source = model.objects.select_for_update().filter(pk=pk, company_id=item.company_id).first()
        if source is None or source.status != TransactionDraftStatus.DRAFT:
            raise TransactionConflict('A linked source is unavailable or void. Reload and retry.')
        if field in ('source_purchase', 'source_purchase_mon', 'source_document') and item.kind == TransactionKind.RATE_FIX:
            if item.source_version != source.version:
                raise TransactionConflict('The original purchase changed. Create a fresh rate-fixing proposal.')
            line_model = {PurchaseSaleTransaction: PurchaseSaleLine, PurchaseMonTransaction: PurchaseMonLine,
                          TransactionDocument: TransactionLine}[model]
            _tx_lock_children(line_model, 'document', source)
        if field == 'production_factor' and item.factor_version != source.version:
            raise TransactionConflict('The production factor changed. Create a fresh proposal.')


def _tx_totals_from_rows(document, rows):
    """Independent aggregation of stored values using the approved draft math.

    Values in incompatible physical units are never summed. Header charges
    are included only where the form contract defines them.
    """
    with localcontext() as ctx:
        ctx.prec = 64
        zero = Decimal('0.00')
        original = sum((r.original_amount for r in rows), zero)
        revised = sum((r.revised_amount for r in rows), zero)
        difference = sum((r.difference_amount for r in rows), zero)
        subtotal = sum((r.line_total for r in rows if r.line_total >= 0), zero)
        kind = document.kind
        if kind == TransactionKind.RATE_FIX:
            subtotal, total = original, difference
        elif kind in PRODUCTION_KINDS:
            subtotal = sum((r.line_total for r in rows if r.role == TransactionLineRole.COST), zero)
            total = subtotal + document.milling_cost + document.labour_cost + document.electricity_cost + document.other_cost
        elif kind in HEADER_ONLY_KINDS:
            total = document.scheduled_amount or zero
        elif kind in TRADE_KINDS:
            total = subtotal - document.discount_amount + document.freight_amount + document.loading_amount
        else:
            total = subtotal
        result = dict(subtotal=subtotal, original_amount=original, revised_amount=revised,
                      difference_amount=difference, total_amount=total)
        for name, value in result.items():
            document._meta.get_field(name).clean(value, document)
        return result


@transaction.atomic
def save_transaction_document(*, company, actor, form, line_formset, row=None):
    """T05-T27: save one complete typed draft; return the persisted document.

    Views must validate the client's version before passing the original loaded
    row. Bind the header first and then the formset to its validated instance.
    All forms are rebuilt and validated here using locked data.
    """
    company = _tx_lock_company(company, actor, 'create' if row is None else 'edit')
    _tx_check_form(form, TransactionDocumentForm, company, row)
    _tx_check_formset(line_formset, BaseTransactionLineFormSet, company, row)
    kind = form.kind
    if kind not in TRANSACTION_SEQUENCE_KEYS or line_formset.instance.kind != kind:
        raise ValidationError('Invalid or mismatched transaction type.')
    creating = row is None
    before = None
    if creating:
        item = TransactionDocument(company=company, kind=kind)
    else:
        item = _tx_lock_row(TransactionDocument, company, row)
        _tx_version(item, row.version)
        _tx_draft(item)
        if item.kind != kind:
            raise ValidationError('Transaction type cannot change.')
        _tx_lock_children(TransactionLine, 'document', item)
        before = transaction_document_snapshot(item)
    previous_direction = item.direction
    checked = _tx_rebind(form, item, company=company, kind=kind)
    _tx_require_valid(checked)
    item = checked.save(commit=False)
    _tx_lock_sources(item)
    # Validate again after acquiring source locks. Capture versions only from
    # current source rows, never from a posted field.
    item.clean()
    # TransactionLine.clean() reads the saved parent on edits. A change of
    # production direction must be visible to that validation, including new
    # output lines on a former input-only document. This interim write is
    # inside the same atomic transaction and is rolled back on any error.
    if not creating and item.direction != previous_direction:
        item.save()
    checked_lines = _tx_rebind_lines(line_formset, item, company)
    _tx_require_valid_lines(checked_lines)
    if checked_lines.total_amount is None:
        raise ValidationError('Cannot calculate the transaction totals.')
    totals = _tx_totals_from_rows(item, [f.instance for f in checked_lines.active_forms])
    for name, value in totals.items():
        if value != getattr(checked_lines, name):
            raise ValidationError('Validated transaction totals do not agree.')
        setattr(item, name, value)
    if creating:
        item.reference = _tx_reference(company, item.transaction_date.year,
                                       TRANSACTION_SEQUENCE_KEYS[kind], TRANSACTION_REFERENCE_PREFIXES[kind])
        item.created_by = actor
        item.created_by_username = _username(actor)
        item.version = 1
    else:
        item.version = row.version + 1
    item.updated_by_username = _username(actor)
    item.save()
    stored = list(_tx_save_lines(checked_lines, item, 'document').order_by('sort_order', 'pk'))
    if len(stored) != checked_lines.line_count or _tx_totals_from_rows(item, stored) != totals:
        raise ValidationError('Stored transaction lines do not match the validated request.')
    # Check each persisted derived value, not only the grand total. This also
    # catches unchanged rows whose source or header assumptions changed.
    for line in stored:
        values = (line.line_total, line.original_amount, line.revised_amount, line.difference_amount)
        line.calculate_values(item)
        if values != (line.line_total, line.original_amount, line.revised_amount, line.difference_amount):
            raise ValidationError('A stored line no longer matches its calculated values.')
    _tx_audit(item, actor, 'create' if creating else 'update', before,
              snapshot_fn=transaction_document_snapshot)
    return item


@transaction.atomic
def void_transaction_document(*, company, actor, row, reason):
    company = _tx_lock_company(company, actor, 'delete')
    item = _tx_lock_row(TransactionDocument, company, row)
    _tx_version(item, row.version)
    _tx_draft(item)
    form = TransactionVoidForm({'version': row.version, 'reason': reason})
    _tx_require_valid(form)
    before = transaction_document_snapshot(item)
    item.status = TransactionDraftStatus.VOID
    item.void_reason = form.cleaned_data['reason']
    item.voided_at = timezone.now()
    item.voided_by = actor
    item.updated_by_username = _username(actor)
    item.version += 1
    item.save()
    _tx_audit(item, actor, 'void', before, snapshot_fn=transaction_document_snapshot)
    return item


# ============================================================
# T06: LABOUR WORK RATE CATALOGUE (NO PAYROLL POSTING)
# ============================================================

@transaction.atomic
def save_labour_work_rate(*, company, actor, form, row=None, expected_updated_at=None):
    company = _tx_lock_company(company, actor, 'create' if row is None else 'edit')
    _tx_check_form(form, LabourWorkRateForm, company, row)
    before = None
    if row is None:
        item = LabourWorkRate(company=company, created_by=actor)
    else:
        item = _tx_lock_row(LabourWorkRate, company, row)
        expected = expected_updated_at if expected_updated_at is not None else row.updated_at
        if str(_tx_json(expected)) != item.updated_at.isoformat():
            raise TransactionConflict('The labour rate changed. Reload and retry.')
        before = _tx_fields_snapshot(item)
    checked = _tx_rebind(form, item, company=company)
    _tx_require_valid(checked)
    item = checked.save(commit=False)
    item.updated_by = actor
    item.save()
    _tx_audit(item, actor, 'create' if row is None else 'update', before)
    return item


@transaction.atomic
def deactivate_labour_work_rate(*, company, actor, row):
    company = _tx_lock_company(company, actor, 'delete')
    item = _tx_lock_row(LabourWorkRate, company, row)
    if row.updated_at != item.updated_at:
        raise TransactionConflict('The labour rate changed. Reload and retry.')
    if not item.is_active:
        return item
    before = _tx_fields_snapshot(item)
    item.is_active = False
    item.updated_by = actor
    item.save()
    _tx_audit(item, actor, 'deactivate', before)
    return item


# ============================================================
# T25: CASH / INVENTORY AUTHORIZATION
# ============================================================

def _tx_lock_target(workflow, *, require_current=True):
    name, target = workflow.get_target()
    target = _tx_lock_row(type(target), workflow.company, target)
    if require_current:
        _tx_draft(target)
        _tx_version(target, workflow.target_version)
    return name, target


def _tx_same_target(workflow, target_name, target):
    return dict(company_id=workflow.company_id, target_version=workflow.target_version,
                **{target_name + '_id': target.pk})


@transaction.atomic
def request_transaction_authorization(*, company, actor, form):
    company = _tx_lock_company(company, actor, 'create')
    _tx_check_form(form, TransactionAuthorizationForm, company, None)
    if form.actor.pk != actor.pk:
        raise PermissionDenied('The requesting user must match the authenticated user.')
    # Preserve a route-fixed kind if the original form disabled its choice.
    fixed_kind = form.instance.kind if form.fields['kind'].disabled else None
    checked = _tx_rebind(form, TransactionAuthorization(company=company),
                         company=company, actor=actor, kind=fixed_kind)
    _tx_require_valid(checked)
    item = checked.save(commit=False)
    name, target = _tx_lock_target(item)
    if TransactionAuthorization.objects.filter(
        **_tx_same_target(item, name, target), kind=item.kind,
        status__in=(TransactionAuthorization.Status.PENDING, TransactionAuthorization.Status.APPROVED),
    ).exists():
        raise TransactionConflict('A pending or approved request already exists for this target version.')
    item.save()
    _tx_audit(item, actor, 'create')
    return item


@transaction.atomic
def decide_transaction_authorization(*, company, actor, row, decision, reason=''):
    # Requester may cancel; all other decisions require elevated checker grants.
    company = _tx_lock_company(company, actor, 'edit')
    item = _tx_lock_row(TransactionAuthorization, company, row)
    if item.status != TransactionAuthorization.Status.PENDING:
        raise TransactionConflict('The request already has a decision.')
    form = TransactionAuthorizationDecisionForm({'decision': decision, 'reason': reason})
    _tx_require_valid(form)
    decision, reason = form.cleaned_data['decision'], form.cleaned_data['reason']
    own_cancellation = decision == TransactionAuthorization.Status.CANCELLED and item.requested_by_id == actor.pk
    if not own_cancellation:
        _tx_access(company, actor, 'edit', checker=True)
    if decision in (TransactionAuthorization.Status.APPROVED, TransactionAuthorization.Status.REJECTED) and item.requested_by_id == actor.pk:
        raise PermissionDenied('A different user must approve or reject this request.')
    # Stale requests may be rejected/cancelled but never approved.
    _tx_lock_target(item, require_current=decision == TransactionAuthorization.Status.APPROVED)
    before = _tx_fields_snapshot(item)
    item.status = decision
    item.decided_by = actor
    item.decided_at = timezone.now()
    item.decision_note = reason
    item.save()
    _tx_audit(item, actor, decision.lower(), before)
    return item


# ============================================================
# T28: PROPOSED POSTING, REVIEW AND EVIDENCE RECONCILIATION
# ============================================================

@transaction.atomic
def save_transaction_posting_plan(*, company, actor, form, entry_formset, row=None):
    company = _tx_lock_company(company, actor, 'create' if row is None else 'edit')
    _tx_check_form(form, TransactionPostingPlanForm, company, row)
    _tx_check_formset(entry_formset, BaseTransactionPostingEntryFormSet, company, row)
    if form.actor.pk != actor.pk:
        raise PermissionDenied('The plan author must match the authenticated user.')
    creating = row is None
    before = None
    if creating:
        item = TransactionPostingPlan(company=company, created_by=actor)
    else:
        item = _tx_lock_row(TransactionPostingPlan, company, row)
        _tx_version(item, row.version)
        _tx_draft(item)
        _tx_lock_children(TransactionPostingEntry, 'plan', item)
        before = transaction_posting_plan_snapshot(item)
    issued_year = item.posting_date.year if not creating else None
    checked = _tx_rebind(form, item, company=company, actor=actor)
    _tx_require_valid(checked)
    item = checked.save(commit=False)
    _tx_lock_target(item)
    checked_entries = _tx_rebind_lines(entry_formset, item, company)
    _tx_require_valid_lines(checked_entries)
    if checked_entries.debit_total is None or not 1 <= checked_entries.line_count <= 100:
        raise ValidationError('Enter between 1 and 100 proposed entries.')
    if creating:
        item.reference = _tx_reference(company, item.posting_date.year,
                                       POSTING_PLAN_SEQUENCE_KEY, POSTING_PLAN_REFERENCE_PREFIX)
    else:
        if item.posting_date.year != issued_year:
            raise ValidationError('The issued reference year cannot change.')
        item.version = row.version + 1
    item.save()
    stored = _tx_save_lines(checked_entries, item, 'plan')
    # Independent aggregate check; unbalanced drafts may be saved but cannot
    # be reviewed. No accounting or stock entries are executed.
    totals = stored.aggregate(debit=Sum('debit'), credit=Sum('credit'))
    if (stored.count() != checked_entries.line_count or totals['debit'] != checked_entries.debit_total
            or totals['credit'] != checked_entries.credit_total):
        raise ValidationError('Stored posting entries do not match the validated proposal.')
    _tx_audit(item, actor, 'create' if creating else 'update', before,
              snapshot_fn=transaction_posting_plan_snapshot)
    return item


@transaction.atomic
def review_transaction_posting_plan(*, company, actor, row, decision, reason, version):
    company = _tx_lock_company(company, actor, 'edit')
    item = _tx_lock_row(TransactionPostingPlan, company, row)
    form = TransactionPostingReviewForm({'decision': decision, 'reason': reason, 'version': version})
    _tx_require_valid(form)
    data = form.cleaned_data
    _tx_version(item, row.version)
    _tx_version(item, data['version'])
    _tx_draft(item)
    reviewing = data['decision'] == TransactionPostingPlan.Status.REVIEWED
    if reviewing or item.created_by_id != actor.pk:
        _tx_access(company, actor, 'edit', checker=True)
    if reviewing and item.created_by_id == actor.pk:
        raise PermissionDenied('A different user must review this proposal.')
    _tx_lock_target(item, require_current=reviewing)
    _tx_lock_children(TransactionPostingEntry, 'plan', item)
    before = transaction_posting_plan_snapshot(item)
    if reviewing:
        # The plan is still DRAFT while entry validation runs.
        entries = list(item.entries.all())
        if not 1 <= len(entries) <= 100:
            raise ValidationError('A reviewed plan requires 1 to 100 entries.')
        for entry in entries:
            entry.full_clean()
        with localcontext() as ctx:
            ctx.prec = 64
            if sum((entry.debit for entry in entries), Decimal('0')) != sum((entry.credit for entry in entries), Decimal('0')):
                raise ValidationError('Proposed accounting debits and credits must balance.')
    item.status = data['decision']
    item.reviewed_by = actor
    item.reviewed_at = timezone.now()
    item.decision_note = data['reason']
    item.version += 1
    item.save()
    _tx_audit(item, actor, 'review' if reviewing else 'cancel', before,
              snapshot_fn=transaction_posting_plan_snapshot)
    return item


@transaction.atomic
def record_transaction_reconciliation(*, company, actor, form):
    company = _tx_lock_company(company, actor, 'create')
    _tx_check_form(form, TransactionReconciliationForm, company, None)
    if form.actor.pk != actor.pk:
        raise PermissionDenied('The checking user must match the authenticated user.')
    checked = _tx_rebind(form, TransactionReconciliation(company=company),
                         company=company, actor=actor)
    _tx_require_valid(checked)
    item = checked.save(commit=False)
    plan = TransactionPostingPlan.objects.select_for_update().filter(
        pk=item.plan_id, company_id=company.pk, status=TransactionPostingPlan.Status.REVIEWED,
    ).first()
    if plan is None:
        raise TransactionConflict('A reviewed plan is required.')
    entry = TransactionPostingEntry.objects.select_for_update().filter(pk=item.entry_id, plan_id=plan.pk).first()
    if entry is None:
        raise ValidationError('The entry must belong to the selected plan.')
    # Expected value and difference are derived by the model; browser values
    # are never accepted. Evidence is user-entered, not automatic proof of posting.
    item.plan = plan
    item.entry = entry
    item.save()
    _tx_audit(item, actor, 'create')
    return item
