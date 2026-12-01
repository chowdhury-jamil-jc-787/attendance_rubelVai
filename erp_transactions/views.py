
"""Company-isolated Transaction API views.

T01: Cash Transaction drafts.
T02: Purchase/Sales drafts.
T03: Batch registration drafts.
T04: Purchase Mon Rate drafts.

All operations use existing company master data.
No financial ledger or inventory posting occurs in these views.
"""

from datetime import date
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models.deletion import ProtectedError
from django.db.models import Exists, OuterRef, Q, Subquery, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_GET, require_POST

from companies.company_access import get_company_access
from companies.models import (
    CompanyModule,
    MasterGodown,
    MasterProduct,
    MasterSupplier,
    PurchaseOrder,
)
from erp_accounting.models import (
    AccountInformation,
    TransportInformation,
)

from .forms import (
    BatchDraftForm,
    BatchLineFormSet,
    CashDraftForm,
    PurchaseMonDraftForm,
    PurchaseMonLineFormSet,
    PurchaseSaleDraftForm,
    PurchaseSaleLineFormSet,
)
from .models import (
    BatchTransaction,
    CashTransaction,
    PurchaseMonLine,
    PurchaseMonTransaction,
    PurchaseSaleTransaction,
)
from .services import (
    MODULE_KEY,
    save_batch_draft,
    void_batch_draft,
    save_draft,
    void_draft,
    snapshot,
    save_purchase_mon_draft,
    void_purchase_mon_draft,
    save_purchase_sale_draft,
    void_purchase_sale_draft,
)

PAGE_SIZE = 20


# ============================================================
# SHARED COMPANY ACCESS AND VALIDATION
# ============================================================

def _access(request, slug, action="view"):
    access = get_company_access(request, slug)

    if (
        not access.company.is_active
        or not CompanyModule.objects.filter(
            company=access.company,
            module_key=MODULE_KEY,
            is_active=True,
        ).exists()
        or not access.can_module(MODULE_KEY, action)
    ):
        raise PermissionDenied

    return access


def _errors(form):
    return {
        name: [str(error) for error in errors]
        for name, errors in form.errors.items()
    }


# ============================================================
# T01: CASH TRANSACTION SERIALIZATION
# ============================================================

def _item_json(row):
    return {
        "id": row.pk,
        "reference": row.reference,
        "transaction_date": row.transaction_date.isoformat(),
        "entry_type": row.entry_type,
        "direction": row.direction,
        "account": row.account_id,
        "account_name": row.account.name,
        "account_number": row.account.account_number or "",
        "transfer_account": row.transfer_account_id,
        "transfer_account_name": (
            row.transfer_account.name
            if row.transfer_account else ""
        ),
        "transfer_account_number": (
            row.transfer_account.account_number
            if row.transfer_account else ""
        ) or "",
        "amount": str(row.amount),
        "description": row.description,
        "status": row.status,
        "version": row.version,
        "void_reason": row.void_reason,
        "created_by_username": row.created_by_username,
        "updated_by_username": row.updated_by_username,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
    }


# ============================================================
# T01: CASH TRANSACTION HOME
# ============================================================

@login_required
@require_GET
def cash_home(request, slug):
    access = _access(request, slug)

    return render(
        request,
        "erp_transactions/cash.html",
        {
            "company": access.company,
            "can_create_transaction": access.can_module(
                MODULE_KEY, "create"
            ),
            "can_edit_transaction": access.can_module(
                MODULE_KEY, "edit"
            ),
            "can_void_transaction": access.can_module(
                MODULE_KEY, "delete"
            ),
        },
    )


# ============================================================
# T01: ACCOUNT LOOKUP
# ============================================================

@login_required
@require_GET
def cash_lookup(request, slug):
    company = _access(request, slug).company

    q = request.GET.get("q", "").strip()[:90]

    accounts = AccountInformation.objects.filter(
        company=company,
        is_active=True,
    )

    if q:
        accounts = accounts.filter(
            Q(name__icontains=q)
            | Q(account_number__icontains=q)
            | Q(manual_account_number__icontains=q)
            | Q(contact_1__icontains=q)
        )

    rows = accounts.order_by("name", "pk")[:25]

    return JsonResponse({
        "success": True,
        "items": [
            {
                "id": row.pk,
                "name": row.name,
                "number": row.account_number or "",
            }
            for row in rows
        ],
    })


# ============================================================
# T01: CASH TRANSACTION LIST
# ============================================================

@login_required
@require_GET
def cash_data(request, slug):
    company = _access(request, slug).company

    qs = CashTransaction.objects.filter(
        company=company
    ).select_related(
        "account",
        "transfer_account",
    )

    q = request.GET.get("q", "").strip()[:110]

    if q:
        qs = qs.filter(
            Q(reference__icontains=q)
            | Q(account__name__icontains=q)
            | Q(transfer_account__name__icontains=q)
            | Q(description__icontains=q)
        )

    status = request.GET.get("status", "all")

    if status in (
        CashTransaction.Status.DRAFT,
        CashTransaction.Status.VOID,
    ):
        qs = qs.filter(status=status)

    elif status != "all":
        return JsonResponse({
            "success": False,
            "message": "Invalid status filter.",
        }, status=400)

    entry_type = request.GET.get("entry_type", "all")

    if entry_type in (
        CashTransaction.EntryType.CASH,
        CashTransaction.EntryType.TRANSFER,
    ):
        qs = qs.filter(entry_type=entry_type)

    elif entry_type != "all":
        return JsonResponse({
            "success": False,
            "message": "Invalid entry type filter.",
        }, status=400)

    for param, lookup in (
        ("from", "transaction_date__gte"),
        ("to", "transaction_date__lte"),
    ):
        value = request.GET.get(param)

        if value:
            try:
                parsed = date.fromisoformat(value)
            except (TypeError, ValueError):
                return JsonResponse({
                    "success": False,
                    "message": f"Invalid {param} date.",
                }, status=400)

            qs = qs.filter(**{lookup: parsed})

    sort = request.GET.get("sort", "newest")

    sort_fields = {
        "newest": ("-created_at", "-id"),
        "oldest": ("created_at", "id"),
        "amount_desc": ("-amount", "-id"),
        "amount_asc": ("amount", "id"),
    }

    if sort not in sort_fields:
        return JsonResponse({
            "success": False,
            "message": "Invalid sort.",
        }, status=400)

    paginator = Paginator(
        qs.order_by(*sort_fields[sort]),
        PAGE_SIZE,
    )

    page = paginator.get_page(
        request.GET.get("page") or 1
    )

    draft = qs.filter(
        status=CashTransaction.Status.DRAFT
    )

    totals = draft.aggregate(
        receives=Sum(
            "amount",
            filter=Q(
                entry_type="CASH",
                direction="RECEIVE",
            ),
        ),
        payments=Sum(
            "amount",
            filter=Q(
                entry_type="CASH",
                direction="PAYMENT",
            ),
        ),
        transfers=Sum(
            "amount",
            filter=Q(entry_type="TRANSFER"),
        ),
    )

    return JsonResponse({
        "success": True,
        "items": [
            _item_json(item)
            for item in page.object_list
        ],
        "page": page.number,
        "has_more": page.has_next(),
        "total": paginator.count,
        "summary": {
            "draft_count": draft.count(),
            "receives": str(
                totals["receives"] or Decimal("0.00")
            ),
            "payments": str(
                totals["payments"] or Decimal("0.00")
            ),
            "transfers": str(
                totals["transfers"] or Decimal("0.00")
            ),
        },
    })


# ============================================================
# T01: CASH TRANSACTION DETAIL
# ============================================================

@login_required
@require_GET
def cash_detail(request, slug, item_id):
    company = _access(request, slug).company

    item = get_object_or_404(
        CashTransaction.objects.select_related(
            "account",
            "transfer_account",
        ),
        company=company,
        pk=item_id,
    )

    return JsonResponse({
        "success": True,
        "item": _item_json(item),
    })


# ============================================================
# T01: CASH TRANSACTION SAVE
# ============================================================

@login_required
@require_POST
def cash_save(request, slug):
    company = _access(request, slug).company

    raw_id = request.POST.get("id", "").strip()

    if raw_id and (
        not raw_id.isdigit()
        or int(raw_id) <= 0
    ):
        return JsonResponse({
            "success": False,
            "errors": {
                "id": ["Invalid transaction ID."]
            },
        }, status=400)

    action = "edit" if raw_id else "create"

    _access(request, slug, action)

    if raw_id:
        with transaction.atomic():
            row = get_object_or_404(
                CashTransaction.objects.select_for_update(),
                company=company,
                pk=int(raw_id),
            )

            if row.status != CashTransaction.Status.DRAFT:
                return JsonResponse({
                    "success": False,
                    "message": (
                        "Voided drafts cannot be changed."
                    ),
                }, status=409)

            if request.POST.get(
                "version", ""
            ) != str(row.version):
                return JsonResponse({
                    "success": False,
                    "message": (
                        "This draft was updated elsewhere. "
                        "Refresh and try again."
                    ),
                }, status=409)

            previous = snapshot(row)
            original_year = row.transaction_date.year

            form = CashDraftForm(
                request.POST,
                company=company,
                instance=row,
            )

            if not form.is_valid():
                return JsonResponse({
                    "success": False,
                    "errors": _errors(form),
                }, status=400)

            if (
                form.cleaned_data["transaction_date"].year
                != original_year
            ):
                return JsonResponse({
                    "success": False,
                    "errors": {
                        "transaction_date": [
                            "Changing the year of an issued "
                            "draft reference is not allowed."
                        ]
                    },
                }, status=400)

            item = save_draft(
                company=company,
                actor=request.user,
                form=form,
                row=row,
                before=previous,
            )

    else:
        form = CashDraftForm(
            request.POST,
            company=company,
        )

        if not form.is_valid():
            return JsonResponse({
                "success": False,
                "errors": _errors(form),
            }, status=400)

        item = save_draft(
            company=company,
            actor=request.user,
            form=form,
        )

    item = CashTransaction.objects.select_related(
        "account",
        "transfer_account",
    ).get(pk=item.pk)

    return JsonResponse({
        "success": True,
        "message": (
            "Draft saved. No account balance "
            "or inventory was posted."
        ),
        "item": _item_json(item),
    }, status=200 if raw_id else 201)


# ============================================================
# T01: CASH TRANSACTION VOID
# ============================================================

@login_required
@require_POST
def cash_void(request, slug, item_id):
    company = _access(
        request, slug, "delete"
    ).company

    reason = request.POST.get(
        "reason", ""
    ).strip()

    if not 3 <= len(reason) <= 300:
        return JsonResponse({
            "success": False,
            "message": (
                "Enter a reason (3–300 characters)."
            ),
        }, status=400)

    with transaction.atomic():
        row = get_object_or_404(
            CashTransaction.objects.select_for_update(),
            company=company,
            pk=item_id,
        )

        if row.status != CashTransaction.Status.DRAFT:
            return JsonResponse({
                "success": False,
                "message": "Draft already voided.",
            }, status=409)

        if request.POST.get(
            "version", ""
        ) != str(row.version):
            return JsonResponse({
                "success": False,
                "message": (
                    "Draft changed. Refresh before voiding."
                ),
            }, status=409)

        void_draft(
            row=row,
            actor=request.user,
            reason=reason,
        )

    return JsonResponse({
        "success": True,
        "message": (
            "Draft voided. No financial posting occurred."
        ),
    })


# ============================================================
# T02: PURCHASE / SALES QUERYSET
# ============================================================

def _ps_row_queryset(company):
    return PurchaseSaleTransaction.objects.filter(
        company=company
    ).select_related(
        "account",
        "supplier",
        "godown",
        "transport",
        "source_purchase_order",
    )


# ============================================================
# T02: PURCHASE / SALES SERIALIZATION
# ============================================================

def _ps_item_json(row, *, include_lines=False):
    result = {
        "id": row.pk,
        "reference": row.reference,
        "document_type": row.document_type,
        "transaction_date": row.transaction_date.isoformat(),

        "account": row.account_id,
        "account_name": row.account.name,
        "account_number": (
            row.account.account_number or ""
        ),

        "supplier": row.supplier_id,
        "supplier_name": (
            row.supplier.name if row.supplier else ""
        ),

        "source_purchase_order": (
            row.source_purchase_order_id
        ),
        "purchase_order_number": (
            row.source_purchase_order.number
            if row.source_purchase_order else ""
        ),

        "godown": row.godown_id,
        "godown_name": row.godown.name,

        "transport": row.transport_id,
        "transport_name": (
            row.transport.name if row.transport else ""
        ),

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

        "created_by_username": row.created_by_username,
        "updated_by_username": row.updated_by_username,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
    }

    if include_lines:
        result["lines"] = [
            {
                "id": line.pk,
                "product": line.product_id,
                "product_name": line.product_name,
                "product_code": line.product_code,
                "unit_name": line.unit_name,
                "quantity_unit": line.quantity_unit,
                "quantity": str(line.quantity),
                "rate": str(line.rate),
                "discount_amount": str(
                    line.discount_amount
                ),
                "line_total": str(line.line_total),
                "sort_order": line.sort_order,
            }
            for line in row.lines.all()
        ]

    return result


def _ps_errors(form, formset):
    return {
        "header": _errors(form),
        "lines": [
            _errors(line_form)
            for line_form in formset.forms
        ],
        "lines_non_form": [
            str(error)
            for error in formset.non_form_errors()
        ],
    }


def _ps_validation_response(error, *, status=400):
    if hasattr(error, "message_dict"):
        errors = {
            name: [
                str(message)
                for message in messages
            ]
            for name, messages
            in error.message_dict.items()
        }
    else:
        errors = {
            "__all__": [
                str(message)
                for message in error.messages
            ]
        }

    return JsonResponse({
        "success": False,
        "message": "Transaction could not be saved.",
        "errors": errors,
    }, status=status)


def _ps_parse_id(value):
    text = str(value or "").strip()

    if (
        not text.isascii()
        or not text.isdecimal()
        or len(text) > 18
    ):
        return None

    identifier = int(text)
    return identifier if identifier > 0 else None


# ============================================================
# T02: PURCHASE / SALES HOME
# ============================================================

@login_required
@require_GET
def purchase_sale_home(request, slug):
    access = _access(request, slug)

    return render(
        request,
        "erp_transactions/purchase_sale.html",
        {
            "company": access.company,
            "can_create_transaction": access.can_module(
                MODULE_KEY, "create"
            ),
            "can_edit_transaction": access.can_module(
                MODULE_KEY, "edit"
            ),
            "can_void_transaction": access.can_module(
                MODULE_KEY, "delete"
            ),
        },
    )


# ============================================================
# T02: COMPANY MASTER DATA LOOKUP
# ============================================================

@login_required
@require_GET
def purchase_sale_lookup(request, slug):
    """Search existing company records; create no duplicate masters."""

    company = _access(request, slug).company

    kind = request.GET.get(
        "kind", "accounts"
    ).strip().lower()

    query = request.GET.get(
        "q", ""
    ).strip()[:90]

    if kind == "accounts":
        rows = AccountInformation.objects.filter(
            company=company,
            is_active=True,
        )

        if query:
            rows = rows.filter(
                Q(name__icontains=query)
                | Q(account_number__icontains=query)
                | Q(manual_account_number__icontains=query)
                | Q(contact_1__icontains=query)
            )

        items = [
            {
                "id": row.pk,
                "name": row.name,
                "number": row.account_number or "",
            }
            for row in rows.order_by("name", "pk")[:25]
        ]

    elif kind == "products":
        rows = MasterProduct.objects.filter(
            company=company,
            is_active=True,
        ).select_related("unit")

        if query:
            rows = rows.filter(
                Q(name__icontains=query)
                | Q(code__icontains=query)
            )

        items = [
            {
                "id": row.pk,
                "name": row.name,
                "code": row.code,
                "unit": row.unit.symbol or row.unit.name,
            }
            for row in rows.order_by("name", "pk")[:25]
        ]

    elif kind == "suppliers":
        rows = MasterSupplier.objects.filter(
            company=company,
            is_active=True,
        )

        if query:
            rows = rows.filter(
                Q(name__icontains=query)
                | Q(phone__icontains=query)
            )

        items = [
            {
                "id": row.pk,
                "name": row.name,
            }
            for row in rows.order_by("name", "pk")[:25]
        ]

    elif kind == "godowns":
        rows = MasterGodown.objects.filter(
            company=company,
            is_active=True,
        )

        if query:
            rows = rows.filter(
                Q(name__icontains=query)
                | Q(number__icontains=query)
            )

        items = [
            {
                "id": row.pk,
                "name": row.name,
                "number": row.number,
            }
            for row in rows.order_by("number", "pk")[:25]
        ]

    elif kind == "transports":
        rows = TransportInformation.objects.filter(
            company=company,
            is_active=True,
        )

        if query:
            rows = rows.filter(
                Q(name__icontains=query)
                | Q(license_number__icontains=query)
            )

        items = [
            {
                "id": row.pk,
                "name": row.name,
            }
            for row in rows.order_by("name", "pk")[:25]
        ]

    elif kind == "purchase_orders":
        rows = PurchaseOrder.objects.filter(
            company=company,
        ).exclude(
            status=PurchaseOrder.Status.CANCELLED
        ).select_related(
            "supplier",
            "godown",
        )

        if query:
            rows = rows.filter(
                Q(number__icontains=query)
                | Q(supplier__name__icontains=query)
            )

        items = [
            {
                "id": row.pk,
                "number": row.number,
                "name": row.number,
                "supplier": row.supplier_id,
                "supplier_name": row.supplier.name,
                "godown": row.godown_id,
                "godown_name": row.godown.name,
                "status": row.status,
            }
            for row in rows.order_by("-pk")[:25]
        ]

    else:
        return JsonResponse({
            "success": False,
            "message": "Unknown lookup kind.",
        }, status=400)

    return JsonResponse({
        "success": True,
        "items": items,
    })


# ============================================================
# T02: PURCHASE / SALES LIST
# ============================================================

@login_required
@require_GET
def purchase_sale_data(request, slug):
    company = _access(request, slug).company

    queryset = _ps_row_queryset(company)

    query = request.GET.get(
        "q", ""
    ).strip()[:110]

    if query:
        queryset = queryset.filter(
            Q(reference__icontains=query)
            | Q(account__name__icontains=query)
            | Q(account__account_number__icontains=query)
            | Q(supplier__name__icontains=query)
            | Q(external_reference__icontains=query)
            | Q(notes__icontains=query)
        )

    status = request.GET.get("status", "all")

    if status in (
        PurchaseSaleTransaction.Status.DRAFT,
        PurchaseSaleTransaction.Status.VOID,
    ):
        queryset = queryset.filter(status=status)

    elif status != "all":
        return JsonResponse({
            "success": False,
            "message": "Invalid status filter.",
        }, status=400)

    document_type = request.GET.get(
        "document_type", "all"
    )

    if document_type in (
        PurchaseSaleTransaction.DocumentType.PURCHASE,
        PurchaseSaleTransaction.DocumentType.SALE,
    ):
        queryset = queryset.filter(
            document_type=document_type
        )

    elif document_type != "all":
        return JsonResponse({
            "success": False,
            "message": "Invalid document type filter.",
        }, status=400)

    payment_mode = request.GET.get(
        "payment_mode", "all"
    )

    if payment_mode in (
        PurchaseSaleTransaction.PaymentMode.CASH,
        PurchaseSaleTransaction.PaymentMode.CREDIT,
    ):
        queryset = queryset.filter(
            payment_mode=payment_mode
        )

    elif payment_mode != "all":
        return JsonResponse({
            "success": False,
            "message": "Invalid payment mode filter.",
        }, status=400)

    for param, lookup in (
        ("from", "transaction_date__gte"),
        ("to", "transaction_date__lte"),
    ):
        value = request.GET.get(param)

        if value:
            try:
                parsed = date.fromisoformat(value)

            except (TypeError, ValueError):
                return JsonResponse({
                    "success": False,
                    "message": f"Invalid {param} date.",
                }, status=400)

            queryset = queryset.filter(
                **{lookup: parsed}
            )

    sort = request.GET.get("sort", "newest")

    sort_fields = {
        "newest": ("-created_at", "-pk"),
        "oldest": ("created_at", "pk"),
        "date_desc": ("-transaction_date", "-pk"),
        "date_asc": ("transaction_date", "pk"),
        "total_desc": ("-total", "-pk"),
        "total_asc": ("total", "pk"),
    }

    if sort not in sort_fields:
        return JsonResponse({
            "success": False,
            "message": "Invalid sort.",
        }, status=400)

    draft = queryset.filter(
        status=PurchaseSaleTransaction.Status.DRAFT
    )

    totals = draft.aggregate(
        purchase=Sum(
            "total",
            filter=Q(
                document_type=(
                    PurchaseSaleTransaction.DocumentType.PURCHASE
                ),
            ),
        ),
        sales=Sum(
            "total",
            filter=Q(
                document_type=(
                    PurchaseSaleTransaction.DocumentType.SALE
                ),
            ),
        ),
    )

    paginator = Paginator(
        queryset.order_by(*sort_fields[sort]),
        PAGE_SIZE,
    )

    page = paginator.get_page(
        request.GET.get("page") or 1
    )

    return JsonResponse({
        "success": True,
        "items": [
            _ps_item_json(row)
            for row in page.object_list
        ],
        "page": page.number,
        "has_more": page.has_next(),
        "total": paginator.count,
        "summary": {
            "draft_count": draft.count(),
            "purchase_total": str(
                totals["purchase"] or Decimal("0.00")
            ),
            "sales_total": str(
                totals["sales"] or Decimal("0.00")
            ),
        },
    })


# ============================================================
# T02: PURCHASE / SALES DETAIL
# ============================================================

@login_required
@require_GET
def purchase_sale_detail(request, slug, item_id):
    company = _access(request, slug).company

    row = get_object_or_404(
        _ps_row_queryset(company).prefetch_related(
            "lines"
        ),
        pk=item_id,
    )

    return JsonResponse({
        "success": True,
        "item": _ps_item_json(
            row,
            include_lines=True,
        ),
    })


# ============================================================
# T02: PURCHASE / SALES SAVE
# ============================================================

@login_required
@require_POST
def purchase_sale_save(request, slug):
    raw_id = request.POST.get(
        "id", ""
    ).strip()

    if raw_id and _ps_parse_id(raw_id) is None:
        return JsonResponse({
            "success": False,
            "errors": {
                "id": ["Invalid transaction ID."]
            },
        }, status=400)

    action = "edit" if raw_id else "create"

    company = _access(
        request, slug, action
    ).company

    if raw_id:
        row = get_object_or_404(
            PurchaseSaleTransaction,
            company=company,
            pk=int(raw_id),
        )

        if row.status != PurchaseSaleTransaction.Status.DRAFT:
            return JsonResponse({
                "success": False,
                "message": "Voided drafts cannot be changed.",
            }, status=409)

        if request.POST.get(
            "version", ""
        ) != str(row.version):
            return JsonResponse({
                "success": False,
                "message": (
                    "Draft changed. Reload before saving."
                ),
            }, status=409)

    else:
        row = PurchaseSaleTransaction(
            company=company
        )

    # Both forms use the same transaction instance.
    # The frontend must send formset fields with prefix "lines".

    formset = PurchaseSaleLineFormSet(
        request.POST,
        instance=row,
        company=company,
        prefix="lines",
    )

    form = PurchaseSaleDraftForm(
        request.POST,
        instance=row,
        company=company,
    )

    # Calculate line totals before validating the header.
    lines_valid = formset.is_valid()

    if lines_valid:
        form.line_subtotal = formset.subtotal

    header_valid = form.is_valid()

    if not lines_valid or not header_valid:
        return JsonResponse({
            "success": False,
            "message": (
                "Please correct the highlighted fields."
            ),
            "errors": _ps_errors(
                form,
                formset,
            ),
        }, status=400)

    try:
        saved = save_purchase_sale_draft(
            company=company,
            actor=request.user,
            form=form,
            line_formset=formset,
            row=row if raw_id else None,
        )

    except ProtectedError:
        return _ps_validation_response(
            ValidationError("A purchase line is retained by a rate-fixing proposal and cannot be deleted."),
            status=409,
        )
    except ValidationError as error:
        conflict = (
            "modified by another user"
            in str(error)
        )

        return _ps_validation_response(
            error,
            status=409 if conflict else 400,
        )

    saved = get_object_or_404(
        _ps_row_queryset(company).prefetch_related(
            "lines"
        ),
        pk=saved.pk,
    )

    return JsonResponse({
        "success": True,
        "message": (
            "Purchase/Sales draft saved. "
            "No stock or account balances were posted."
        ),
        "item": _ps_item_json(
            saved,
            include_lines=True,
        ),
    }, status=200 if raw_id else 201)


# ============================================================
# T02: PURCHASE / SALES VOID
# ============================================================

@login_required
@require_POST
def purchase_sale_void(request, slug, item_id):
    company = _access(
        request, slug, "delete"
    ).company

    reason = request.POST.get(
        "reason", ""
    ).strip()

    if not 3 <= len(reason) <= 300:
        return JsonResponse({
            "success": False,
            "message": (
                "Enter a void reason (3–300 characters)."
            ),
        }, status=400)

    row = get_object_or_404(
        PurchaseSaleTransaction,
        company=company,
        pk=item_id,
    )

    if row.status != PurchaseSaleTransaction.Status.DRAFT:
        return JsonResponse({
            "success": False,
            "message": "Draft already voided.",
        }, status=409)

    if request.POST.get(
        "version", ""
    ) != str(row.version):
        return JsonResponse({
            "success": False,
            "message": (
                "Draft changed. Reload before voiding."
            ),
        }, status=409)

    try:
        void_purchase_sale_draft(
            company=company,
            actor=request.user,
            row=row,
            reason=reason,
        )

    except ValidationError as error:
        return _ps_validation_response(
            error,
            status=409,
        )

    return JsonResponse({
        "success": True,
        "message": (
            "Purchase/Sales draft voided. "
            "No financial or stock posting occurred."
        ),
    })


# ============================================================
# T03: BATCH TRANSACTION QUERYSET AND SERIALIZATION
# ============================================================

def _batch_queryset(company):
    return BatchTransaction.objects.filter(
        company=company,
    ).select_related(
        "godown",
    )


def _batch_item_json(row, *, include_lines=False):
    result = {
        "id": row.pk,
        "reference": row.reference,
        "batch_date": row.batch_date.isoformat(),
        "batch_label": row.batch_label,
        "godown": row.godown_id,
        "godown_name": row.godown.name,
        "notes": row.notes,
        "status": row.status,
        "version": row.version,
        "void_reason": row.void_reason,
        "voided_at": row.voided_at.isoformat() if row.voided_at else None,
        "created_by_username": row.created_by_username,
        "updated_by_username": row.updated_by_username,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
    }

    if include_lines:
        result["lines"] = [
            {
                "id": line.pk,
                "product": line.product_id,
                "product_name": line.product_name,
                "product_code": line.product_code,
                "unit_name": line.unit_name,
                "quantity": str(line.quantity),
                "line_note": line.line_note,
                "sort_order": line.sort_order,
            }
            for line in row.lines.all()
        ]

    return result


def _batch_errors(form, formset):
    return {
        "header": _errors(form),
        "lines": [_errors(line_form) for line_form in formset.forms],
        "lines_non_form": [
            str(error) for error in formset.non_form_errors()
        ],
    }


def _batch_validation_response(error, *, status=400):
    if hasattr(error, "message_dict"):
        errors = {
            name: [str(message) for message in messages]
            for name, messages in error.message_dict.items()
        }
    else:
        errors = {
            "__all__": [str(message) for message in error.messages]
        }

    return JsonResponse({
        "success": False,
        "message": "Batch draft could not be saved.",
        "errors": errors,
    }, status=status)


# ============================================================
# T03: BATCH TRANSACTION HOME
# ============================================================

@login_required
@require_GET
def batch_home(request, slug):
    access = _access(request, slug)

    return render(
        request,
        "erp_transactions/batch.html",
        {
            "company": access.company,
            "can_create_transaction": access.can_module(
                MODULE_KEY, "create",
            ),
            "can_edit_transaction": access.can_module(
                MODULE_KEY, "edit",
            ),
            "can_void_transaction": access.can_module(
                MODULE_KEY, "delete",
            ),
        },
    )


# ============================================================
# T03: COMPANY-SCOPED PRODUCT / GODOWN LOOKUP
# ============================================================

@login_required
@require_GET
def batch_lookup(request, slug):
    company = _access(request, slug).company
    kind = request.GET.get("kind", "products").strip().lower()
    query = request.GET.get("q", "").strip()[:90]

    if kind == "products":
        rows = MasterProduct.objects.filter(
            company=company,
            is_active=True,
        ).select_related("unit")

        if query:
            rows = rows.filter(
                Q(name__icontains=query) | Q(code__icontains=query)
            )

        items = [
            {
                "id": row.pk,
                "name": row.name,
                "code": row.code or "",
                "unit": row.unit.symbol or row.unit.name,
            }
            for row in rows.order_by("name", "pk")[:25]
        ]

    elif kind == "godowns":
        rows = MasterGodown.objects.filter(
            company=company,
            is_active=True,
        )

        if query:
            rows = rows.filter(
                Q(name__icontains=query) | Q(number__icontains=query)
            )

        items = [
            {
                "id": row.pk,
                "name": row.name,
                "number": row.number or "",
            }
            for row in rows.order_by("number", "pk")[:25]
        ]

    else:
        return JsonResponse({
            "success": False,
            "message": "Unknown lookup kind.",
        }, status=400)

    return JsonResponse({"success": True, "items": items})


# ============================================================
# T03: BATCH TRANSACTION LIST (INFINITE-SCROLL FRIENDLY)
# ============================================================

@login_required
@require_GET
def batch_data(request, slug):
    company = _access(request, slug).company
    queryset = _batch_queryset(company)

    query = request.GET.get("q", "").strip()[:110]
    if query:
        queryset = queryset.filter(
            Q(reference__icontains=query)
            | Q(batch_label__icontains=query)
            | Q(godown__name__icontains=query)
            | Q(notes__icontains=query)
            | Q(lines__product_name__icontains=query)
            | Q(lines__product_code__icontains=query)
        ).distinct()

    status = request.GET.get("status", "all")
    if status in (
        BatchTransaction.Status.DRAFT,
        BatchTransaction.Status.VOID,
    ):
        queryset = queryset.filter(status=status)
    elif status != "all":
        return JsonResponse({
            "success": False,
            "message": "Invalid status filter.",
        }, status=400)

    godown_text = request.GET.get("godown", "").strip()
    if godown_text:
        godown_id = _ps_parse_id(godown_text)
        if godown_id is None:
            return JsonResponse({
                "success": False,
                "message": "Invalid godown filter.",
            }, status=400)
        queryset = queryset.filter(godown_id=godown_id)

    for param, lookup in (
        ("from", "batch_date__gte"),
        ("to", "batch_date__lte"),
    ):
        value = request.GET.get(param)
        if value:
            try:
                parsed = date.fromisoformat(value)
            except (TypeError, ValueError):
                return JsonResponse({
                    "success": False,
                    "message": f"Invalid {param} date.",
                }, status=400)
            queryset = queryset.filter(**{lookup: parsed})

    sort = request.GET.get("sort", "newest")
    sort_fields = {
        "newest": ("-created_at", "-pk"),
        "oldest": ("created_at", "pk"),
        "date_desc": ("-batch_date", "-pk"),
        "date_asc": ("batch_date", "pk"),
        "reference_asc": ("reference", "pk"),
    }

    if sort not in sort_fields:
        return JsonResponse({
            "success": False,
            "message": "Invalid sort.",
        }, status=400)

    draft_count = queryset.filter(
        status=BatchTransaction.Status.DRAFT,
    ).count()
    void_count = queryset.filter(
        status=BatchTransaction.Status.VOID,
    ).count()

    paginator = Paginator(
        queryset.order_by(*sort_fields[sort]),
        PAGE_SIZE,
    )
    page = paginator.get_page(request.GET.get("page") or 1)

    return JsonResponse({
        "success": True,
        "items": [_batch_item_json(row) for row in page.object_list],
        "page": page.number,
        "has_more": page.has_next(),
        "total": paginator.count,
        "summary": {
            "draft_count": draft_count,
            "void_count": void_count,
            "total_count": paginator.count,
        },
    })


# ============================================================
# T03: BATCH TRANSACTION DETAIL
# ============================================================

@login_required
@require_GET
def batch_detail(request, slug, item_id):
    company = _access(request, slug).company
    row = get_object_or_404(
        _batch_queryset(company).prefetch_related("lines"),
        pk=item_id,
    )
    return JsonResponse({
        "success": True,
        "item": _batch_item_json(row, include_lines=True),
    })


# ============================================================
# T03: BATCH TRANSACTION SAVE
# ============================================================

@login_required
@require_POST
def batch_save(request, slug):
    raw_id = request.POST.get("id", "").strip()
    if raw_id and _ps_parse_id(raw_id) is None:
        return JsonResponse({
            "success": False,
            "errors": {"id": ["Invalid batch ID."]},
        }, status=400)

    action = "edit" if raw_id else "create"
    company = _access(request, slug, action).company

    if raw_id:
        row = get_object_or_404(
            BatchTransaction,
            company=company,
            pk=int(raw_id),
        )
        if row.status != BatchTransaction.Status.DRAFT:
            return JsonResponse({
                "success": False,
                "message": "Voided batches cannot be changed.",
            }, status=409)
        if request.POST.get("version", "") != str(row.version):
            return JsonResponse({
                "success": False,
                "message": "Batch changed. Reload before saving.",
            }, status=409)
    else:
        row = BatchTransaction(company=company)

    # Both forms must share the same batch instance.
    # Frontend sends management form fields with the "lines" prefix.
    formset = BatchLineFormSet(
        request.POST,
        instance=row,
        company=company,
        prefix="lines",
    )
    form = BatchDraftForm(
        request.POST,
        instance=row,
        company=company,
    )

    lines_valid = formset.is_valid()
    header_valid = form.is_valid()
    if not lines_valid or not header_valid:
        return JsonResponse({
            "success": False,
            "message": "Please correct the highlighted batch fields.",
            "errors": _batch_errors(form, formset),
        }, status=400)

    try:
        saved = save_batch_draft(
            company=company,
            actor=request.user,
            form=form,
            line_formset=formset,
            row=row if raw_id else None,
        )
    except ValidationError as error:
        conflict = (
            "changed since you opened it" in str(error)
            or "Only draft" in str(error)
        )
        return _batch_validation_response(
            error,
            status=409 if conflict else 400,
        )

    saved = get_object_or_404(
        _batch_queryset(company).prefetch_related("lines"),
        pk=saved.pk,
    )
    return JsonResponse({
        "success": True,
        "message": (
            "Batch draft saved. No stock or account balances were posted."
        ),
        "item": _batch_item_json(saved, include_lines=True),
    }, status=200 if raw_id else 201)


# ============================================================
# T03: BATCH TRANSACTION VOID
# ============================================================

@login_required
@require_POST
def batch_void(request, slug, item_id):
    company = _access(request, slug, "delete").company
    reason = request.POST.get("reason", "").strip()
    if not 3 <= len(reason) <= 300:
        return JsonResponse({
            "success": False,
            "message": "Enter a void reason (3-300 characters).",
        }, status=400)

    row = get_object_or_404(
        BatchTransaction,
        company=company,
        pk=item_id,
    )
    if row.status != BatchTransaction.Status.DRAFT:
        return JsonResponse({
            "success": False,
            "message": "Batch already voided.",
        }, status=409)
    if request.POST.get("version", "") != str(row.version):
        return JsonResponse({
            "success": False,
            "message": "Batch changed. Reload before voiding.",
        }, status=409)

    try:
        void_batch_draft(
            company=company,
            actor=request.user,
            row=row,
            reason=reason,
        )
    except ValidationError as error:
        return _batch_validation_response(error, status=409)

    return JsonResponse({
        "success": True,
        "message": (
            "Batch draft voided. No financial or stock posting occurred."
        ),
    })

# ============================================================
# T04: PURCHASE MON RATE - QUERYSET AND SERIALIZATION
# ============================================================


def _pm_queryset(company):
    return PurchaseMonTransaction.objects.filter(
        company=company,
    ).select_related("account", "supplier", "godown", "transport")


def _pm_item_json(row, *, include_lines=False):
    """Use decimal strings; the pricing unit is Mon, not a stock unit."""
    if include_lines:
        lines = list(row.lines.all())
        quantity = sum((line.quantity_mon for line in lines), Decimal("0.000"))
    else:
        lines = None
        quantity = row.total_quantity_mon or Decimal("0.000")

    result = {
        "id": row.pk,
        "reference": row.reference,
        "purchase_date": row.purchase_date.isoformat(),
        "account": row.account_id,
        "account_name": row.account.name,
        "account_number": row.account.account_number or "",
        "supplier": row.supplier_id,
        "supplier_name": row.supplier.name if row.supplier_id else "",
        "godown": row.godown_id,
        "godown_name": row.godown.name,
        "transport": row.transport_id,
        "transport_name": row.transport.name if row.transport_id else "",
        "external_reference": row.external_reference,
        "total_quantity_mon": str(quantity),
        "total_amount": str(row.total_amount),
        "notes": row.notes,
        "status": row.status,
        "version": row.version,
        "void_reason": row.void_reason,
        "voided_at": row.voided_at.isoformat() if row.voided_at else None,
        "created_by_username": row.created_by_username,
        "updated_by_username": row.updated_by_username,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
    }
    if include_lines:
        result["lines"] = [
            {
                "id": line.pk,
                "product": line.product_id,
                "product_name": line.product_name,
                "product_code": line.product_code,
                "unit_name": line.unit_name,
                "quantity_mon": str(line.quantity_mon),
                "rate_per_mon": str(line.rate_per_mon),
                "line_total": str(line.line_total),
                "line_note": line.line_note,
                "sort_order": line.sort_order,
            }
            for line in lines
        ]
    return result


def _pm_validation_response(error, *, status=400):
    if hasattr(error, "message_dict"):
        errors = {
            field: [str(message) for message in messages]
            for field, messages in error.message_dict.items()
        }
    else:
        errors = {"__all__": [str(message) for message in error.messages]}
    return JsonResponse({
        "success": False,
        "message": "Purchase Mon draft could not be saved.",
        "errors": errors,
    }, status=status)


def _pm_conflict(error):
    # Current service reports conflicts using these validation messages.
    return any(
        marker in str(error).lower()
        for marker in (
            "modified by another user", "only draft", "no longer exists",
            "purchase line list has changed",
        )
    )


# ============================================================
# T04: PURCHASE MON RATE - HOME
# ============================================================

@login_required
@require_GET
def purchase_mon_home(request, slug):
    access = _access(request, slug)
    return render(request, "erp_transactions/purchase_mon.html", {
        "company": access.company,
        "can_create_transaction": access.can_module(MODULE_KEY, "create"),
        "can_edit_transaction": access.can_module(MODULE_KEY, "edit"),
        "can_void_transaction": access.can_module(MODULE_KEY, "delete"),
    })


# ============================================================
# T04: PURCHASE MON RATE - MASTER DATA LOOKUP
# ============================================================

@login_required
@require_GET
def purchase_mon_lookup(request, slug):
    _access(request, slug)
    kind = request.GET.get("kind", "accounts").strip().lower()
    if kind not in {"accounts", "suppliers", "godowns", "transports", "products"}:
        return JsonResponse({
            "success": False, "message": "Unknown lookup kind.",
        }, status=400)
    # Reuse the existing tenant-scoped active master-data lookup. For products,
    # 'unit' is the master unit; the T04 editor always prices in Mon regardless.
    return purchase_sale_lookup(request, slug)


# ============================================================
# T04: PURCHASE MON RATE - REGISTER
# ============================================================

@login_required
@require_GET
def purchase_mon_data(request, slug):
    company = _access(request, slug).company
    queryset = _pm_queryset(company)
    query = request.GET.get("q", "").strip()[:110]
    if query:
        # EXISTS avoids multiplying document totals when multiple lines match.
        matching_lines = PurchaseMonLine.objects.filter(
            document_id=OuterRef("pk"),
        ).filter(
            Q(product_name__icontains=query) | Q(product_code__icontains=query)
        )
        queryset = queryset.filter(
            Q(reference__icontains=query)
            | Q(account__name__icontains=query)
            | Q(account__account_number__icontains=query)
            | Q(supplier__name__icontains=query)
            | Q(godown__name__icontains=query)
            | Q(transport__name__icontains=query)
            | Q(external_reference__icontains=query)
            | Q(notes__icontains=query)
            | Q(Exists(matching_lines))
        )

    status = request.GET.get("status", "all")
    if status in PurchaseMonTransaction.Status.values:
        queryset = queryset.filter(status=status)
    elif status != "all":
        return JsonResponse({"success": False, "message": "Invalid status filter."}, status=400)

    for param in ("account", "supplier", "godown", "transport"):
        value = request.GET.get(param, "").strip()
        if value:
            identifier = _ps_parse_id(value)
            if identifier is None:
                return JsonResponse({
                    "success": False, "message": f"Invalid {param} filter.",
                }, status=400)
            queryset = queryset.filter(**{f"{param}_id": identifier})

    dates = {}
    for param, lookup in (("from", "purchase_date__gte"), ("to", "purchase_date__lte")):
        value = request.GET.get(param, "").strip()
        if value:
            try:
                dates[param] = date.fromisoformat(value)
            except (TypeError, ValueError):
                return JsonResponse({
                    "success": False, "message": f"Invalid {param} date.",
                }, status=400)
            queryset = queryset.filter(**{lookup: dates[param]})
    if "from" in dates and "to" in dates and dates["from"] > dates["to"]:
        return JsonResponse({
            "success": False, "message": "From date cannot be after To date.",
        }, status=400)

    sort_fields = {
        "newest": ("-created_at", "-pk"),
        "oldest": ("created_at", "pk"),
        "date_desc": ("-purchase_date", "-pk"),
        "date_asc": ("purchase_date", "pk"),
        "reference_asc": ("reference", "pk"),
        "total_desc": ("-total_amount", "-pk"),
        "total_asc": ("total_amount", "pk"),
    }
    sort = request.GET.get("sort", "newest")
    if sort not in sort_fields:
        return JsonResponse({"success": False, "message": "Invalid sort."}, status=400)

    # Summary is filter-scoped, and monetary/quantity totals exclude VOID.
    draft = queryset.filter(status=PurchaseMonTransaction.Status.DRAFT)
    draft_amount = draft.aggregate(value=Sum("total_amount"))["value"]
    draft_quantity = PurchaseMonLine.objects.filter(
        document_id__in=draft.order_by().values("pk"),
    ).aggregate(value=Sum("quantity_mon"))["value"]
    void_count = queryset.filter(status=PurchaseMonTransaction.Status.VOID).count()

    # Calculate each row's quantity independently without fetching all lines.
    quantity_query = PurchaseMonLine.objects.filter(
        document_id=OuterRef("pk"),
    ).order_by().values("document_id").annotate(
        value=Sum("quantity_mon"),
    ).values("value")
    queryset = queryset.annotate(total_quantity_mon=Subquery(quantity_query))
    paginator = Paginator(queryset.order_by(*sort_fields[sort]), PAGE_SIZE)
    page = paginator.get_page(request.GET.get("page") or 1)

    return JsonResponse({
        "success": True,
        "items": [_pm_item_json(row) for row in page.object_list],
        "page": page.number,
        "has_more": page.has_next(),
        "total": paginator.count,
        "summary": {
            "draft_count": draft.count(),
            "void_count": void_count,
            "total_count": paginator.count,
            "total_quantity_mon": str(draft_quantity or Decimal("0.000")),
            "total_amount": str(draft_amount or Decimal("0.00")),
        },
    })


# ============================================================
# T04: PURCHASE MON RATE - DETAIL
# ============================================================

@login_required
@require_GET
def purchase_mon_detail(request, slug, item_id):
    company = _access(request, slug).company
    row = get_object_or_404(
        _pm_queryset(company).prefetch_related("lines"), pk=item_id,
    )
    return JsonResponse({"success": True, "item": _pm_item_json(row, include_lines=True)})


# ============================================================
# T04: PURCHASE MON RATE - SAVE
# ============================================================

@login_required
@require_POST
def purchase_mon_save(request, slug):
    raw_id = request.POST.get("id", "").strip()
    if raw_id and _ps_parse_id(raw_id) is None:
        return JsonResponse({
            "success": False, "errors": {"id": ["Invalid purchase ID."]},
        }, status=400)

    company = _access(request, slug, "edit" if raw_id else "create").company
    if raw_id:
        row = get_object_or_404(PurchaseMonTransaction, company=company, pk=int(raw_id))
        if row.status != PurchaseMonTransaction.Status.DRAFT:
            return JsonResponse({
                "success": False, "message": "Voided purchases cannot be changed.",
            }, status=409)
        if request.POST.get("version", "") != str(row.version):
            return JsonResponse({
                "success": False, "message": "Purchase changed. Reload before saving.",
            }, status=409)
    else:
        row = PurchaseMonTransaction(company=company)

    # Both forms bind to the same document and the frontend sends prefix lines.
    formset = PurchaseMonLineFormSet(
        request.POST, instance=row, company=company, prefix="lines",
    )
    form = PurchaseMonDraftForm(request.POST, instance=row, company=company)
    lines_valid = formset.is_valid()
    header_valid = form.is_valid()
    if not lines_valid or not header_valid:
        return JsonResponse({
            "success": False,
            "message": "Please correct the highlighted purchase fields.",
            "errors": _ps_errors(form, formset),
        }, status=400)

    try:
        saved = save_purchase_mon_draft(
            company=company, actor=request.user, form=form,
            line_formset=formset, row=row if raw_id else None,
        )
    except ProtectedError:
        return _pm_validation_response(
            ValidationError("A purchase line is retained by a rate-fixing proposal and cannot be deleted."),
            status=409,
        )
    except ValidationError as error:
        return _pm_validation_response(error, status=409 if _pm_conflict(error) else 400)

    saved = get_object_or_404(
        _pm_queryset(company).prefetch_related("lines"), pk=saved.pk,
    )
    return JsonResponse({
        "success": True,
        "message": "Purchase Mon draft saved. No stock or account balances were posted.",
        "item": _pm_item_json(saved, include_lines=True),
    }, status=200 if raw_id else 201)


# ============================================================
# T04: PURCHASE MON RATE - VOID
# ============================================================

@login_required
@require_POST
def purchase_mon_void(request, slug, item_id):
    company = _access(request, slug, "delete").company
    reason = request.POST.get("reason", "").strip()
    if not 3 <= len(reason) <= 300:
        return JsonResponse({
            "success": False, "message": "Enter a void reason (3-300 characters).",
        }, status=400)
    row = get_object_or_404(PurchaseMonTransaction, company=company, pk=item_id)
    if row.status != PurchaseMonTransaction.Status.DRAFT:
        return JsonResponse({"success": False, "message": "Purchase already voided."}, status=409)
    if request.POST.get("version", "") != str(row.version):
        return JsonResponse({
            "success": False, "message": "Purchase changed. Reload before voiding.",
        }, status=409)
    try:
        void_purchase_mon_draft(company=company, actor=request.user, row=row, reason=reason)
    except ValidationError as error:
        return _pm_validation_response(error, status=409 if _pm_conflict(error) else 400)
    return JsonResponse({
        "success": True,
        "message": "Purchase Mon draft voided. No financial or stock posting occurred.",
    })

# ============================================================
# T05-T28: SHARED REGISTER AND WORKFLOW VIEWS
# ============================================================
# URL patterns must supply a fixed kind or workflow keyword. Never use the
# submitted kind to choose a register. All writes go through audited services.
# These endpoints manage drafts/proposals, NOT actual financial or stock posts.

from django import forms as django_forms
from django.core.exceptions import FieldDoesNotExist
from django.http import Http404
from django.utils import timezone
from django.utils.encoding import force_str

from .models import (
    TransactionKind, TransactionDraftStatus, TransactionDocument,
    TransactionLine, TransactionLineRole, TRANSACTION_LINE_ROLES,
    TRADE_KINDS, PRODUCTION_KINDS, LabourWorkRate,
    TransactionAuthorization, TransactionPostingPlan,
    TransactionPostingEntry, TransactionReconciliation, PurchaseSaleLine,
)
from .forms import (
    TransactionDocumentForm, TransactionLineForm, TransactionLineFormSet,
    LabourWorkRateForm, TransactionAuthorizationForm,
    TransactionAuthorizationDecisionForm, TransactionPostingPlanForm,
    TransactionPostingEntryForm, TransactionPostingEntryFormSet,
    TransactionPostingReviewForm, TransactionReconciliationForm,
    TransactionVoidForm, HEADER_ONLY_KINDS, OPTIONAL_LINE_KINDS,
)
from .services import (
    TransactionConflict, save_transaction_document, void_transaction_document,
    save_labour_work_rate, deactivate_labour_work_rate,
    request_transaction_authorization, decide_transaction_authorization,
    save_transaction_posting_plan, review_transaction_posting_plan,
    record_transaction_reconciliation,
)


# This explicit map is the route contract for the next urls.py update.
TRANSACTION_REGISTER_SLUGS = {
    'rate-fixing': TransactionKind.RATE_FIX,
    'labour': TransactionKind.LABOUR,
    'purchase-bag': TransactionKind.BAG_PURCHASE,
    'serial-sales': TransactionKind.SERIAL_SALE,
    'warehouse': TransactionKind.WAREHOUSE,
    'old-production': TransactionKind.PROD_OLD,
    'production-form': TransactionKind.PROD_FORM,
    'serial-production': TransactionKind.PROD_SERIAL,
    'input-output': TransactionKind.PROD_IO,
    'multi-input-production': TransactionKind.PROD_MULTI,
    'production-factor': TransactionKind.PROD_FACTOR,
    'factorized-production': TransactionKind.PROD_FACTORIZED,
    'sales-order': TransactionKind.SALES_ORDER,
    'delivery-order': TransactionKind.DELIVERY_ORDER,
    'godown-transfer': TransactionKind.TRANSFER,
    'transport-oil': TransactionKind.TRANSPORT_OIL,
    'gate-receive': TransactionKind.GATE_RECEIVE,
    'gate-pass': TransactionKind.GATE_PASS,
    'scale': TransactionKind.SCALE,
    'delivery-register': TransactionKind.DELIVERY,
    'profit-distribution': TransactionKind.PROFIT,
    'payment-schedule': TransactionKind.PAYMENT,
    'advanced-cheque': TransactionKind.CHEQUE,
    'product-rate-update': TransactionKind.RATE_UPDATE,
    'customer-commission': TransactionKind.COMMISSION,
}
TRANSACTION_WORKFLOWS = {
    'labour-rates': (LabourWorkRate, 'Labour Work Rates'),
    'cash-authorization': (TransactionAuthorization, 'Cash Authorization'),
    'inventory-authorization': (TransactionAuthorization, 'Inventory Authorization'),
    'posting-plans': (TransactionPostingPlan, 'Proposed Posting Plans'),
    'reconciliation': (TransactionReconciliation, 'Reconciliation Evidence'),
}
_AUTH_KINDS = {
    'cash-authorization': TransactionAuthorization.Kind.CASH,
    'inventory-authorization': TransactionAuthorization.Kind.INVENTORY,
}


def _register_kind(register):
    try:
        return TRANSACTION_REGISTER_SLUGS[register]
    except KeyError:
        raise Http404('Unknown transaction register.')


def _workflow_model(workflow):
    try:
        return TRANSACTION_WORKFLOWS[workflow][0]
    except KeyError:
        raise Http404('Unknown transaction workflow.')


def _new_access(request, slug, action='view'):
    # Keep the deployed access helper unchanged. New writes also require view.
    access = _access(request, slug, action)
    if not access.can_module(MODULE_KEY, 'view'):
        raise PermissionDenied
    return access


def _new_permissions(access):
    edit = access.can_module(MODULE_KEY, 'edit')
    return {
        'can_create_transaction': access.can_module(MODULE_KEY, 'create'),
        'can_edit_transaction': edit,
        'can_void_transaction': access.can_module(MODULE_KEY, 'delete'),
        'can_review_transaction': edit and access.can('roles.manage'),
    }


def _new_fail(message, status=400, errors=None):
    result = {'success': False, 'message': force_str(message)}
    if errors is not None:
        result['errors'] = errors
    return JsonResponse(result, status=status)


def _new_validation(error):
    if isinstance(error, ProtectedError):
        return _new_fail('This record is retained by a dependent transaction and cannot be deleted.', 409)
    errors = error.message_dict if hasattr(error, 'message_dict') else {'__all__': error.messages}
    errors = {key: [force_str(value) for value in values] for key, values in errors.items()}
    return _new_fail(' '.join(error.messages) or 'Check the submitted fields.',
                     409 if isinstance(error, TransactionConflict) else 400, errors)


def _new_id(value, name='id', *, optional=False):
    if optional and (value is None or value == ''):
        return None
    identifier = _ps_parse_id(value)
    if identifier is None:
        raise ValidationError({name: ['Invalid record ID.']})
    return identifier


def _new_check_version(request, row):
    if request.POST.get('version', '') != str(row.version):
        raise TransactionConflict('This record has changed. Reload and try again.')
    if row.status != TransactionDraftStatus.DRAFT:
        raise TransactionConflict('Only draft records can be edited.')


def _new_queryset(model, company):
    qs = model.objects.filter(company_id=company.pk)
    # Select only direct forward relations; no deep joins or reverse fan-out.
    related = [f.name for f in model._meta.concrete_fields
               if f.is_relation and f.many_to_one and f.name != 'company']
    return qs.select_related(*related) if related else qs


def _register_queryset(company, kind):
    return _new_queryset(TransactionDocument, company).filter(kind=kind)


def _workflow_queryset(company, workflow):
    model = _workflow_model(workflow)
    qs = _new_queryset(model, company)
    if workflow in _AUTH_KINDS:
        qs = qs.filter(kind=_AUTH_KINDS[workflow])
    return qs


def _new_json_value(value):
    if isinstance(value, Decimal):
        return format(value, 'f')
    if hasattr(value, 'isoformat'):
        return value.isoformat()
    return value


def _new_label(obj):
    if obj is None:
        return ''
    if isinstance(obj, (PurchaseSaleLine, PurchaseMonLine, TransactionLine)):
        quantity = getattr(obj, 'quantity_mon', getattr(obj, 'quantity', None))
        rate = getattr(obj, 'rate_per_mon', getattr(obj, 'rate', None))
        return ' · '.join(str(v) for v in (getattr(obj, 'product_name', '') or getattr(obj, 'work_name', '') or f'Line {obj.pk}', quantity, rate) if v is not None and v != '')
    if isinstance(obj, TransactionPostingEntry):
        return f'{obj.get_kind_display()} · {obj.explanation}'
    if isinstance(obj, LabourWorkRate):
        return f'{obj.work_name} · {obj.unit_name}'
    if hasattr(obj, 'get_username'):
        return obj.get_username()
    return force_str(getattr(obj, 'reference', None) or getattr(obj, 'name', None) or getattr(obj, 'number', None) or obj)


def _new_item(row):
    """Stable JSON: model field names, decimal strings and FK labels.

    Never serialize a related user's object or arbitrary master fields.
    IDs and labels are sufficient to populate every allowed form field.
    """
    result = {'id': row.pk}
    for field in row._meta.concrete_fields:
        name = field.name
        if name == 'company':
            continue
        value = getattr(row, field.attname)
        result[name] = _new_json_value(value)
        if field.is_relation and field.many_to_one:
            obj = getattr(row, name) if value is not None else None
            result[name + '_name'] = _new_label(obj)
        elif field.choices:
            result[name + '_label'] = force_str(getattr(row, f'get_{name}_display')())
    return result


def _new_children(qs):
    related = [f.name for f in qs.model._meta.concrete_fields
               if f.is_relation and f.many_to_one]
    return qs.select_related(*related).order_by('sort_order', 'pk')


def _register_item(row, detail=False):
    result = _new_item(row)
    if detail:
        result['lines'] = [_new_item(line) for line in _new_children(row.lines.all())]
    return result


def _workflow_item(row, detail=False):
    result = _new_item(row)
    if isinstance(row, (TransactionAuthorization, TransactionPostingPlan)):
        target = next((getattr(row, name) for name in row.TARGET_FIELDS if getattr(row, name + '_id')), None)
        result['target_reference'] = _new_label(target)
        result['target_current'] = bool(target and target.status == TransactionDraftStatus.DRAFT and target.version == row.target_version)
    if isinstance(row, TransactionPostingPlan) and detail:
        result['entries'] = [_new_item(entry) for entry in _new_children(row.entries.all())]
    return result


def _new_date_filters(request, qs, field):
    dates = {}
    for param, suffix in (('from', 'gte'), ('to', 'lte')):
        raw = request.GET.get(param, '').strip()
        if raw:
            try:
                dates[param] = date.fromisoformat(raw)
            except ValueError:
                raise ValidationError({param: ['Enter a valid ISO date.']})
            model_field = qs.model._meta.get_field(field)
            lookup = field + ('__date' if model_field.get_internal_type() == 'DateTimeField' else '')
            qs = qs.filter(**{f'{lookup}__{suffix}': dates[param]})
    if dates.get('from') and dates.get('to') and dates['from'] > dates['to']:
        raise ValidationError('From date cannot be after To date.')
    return qs


def _new_page(request, qs, serializer, summary, sorts):
    sort = request.GET.get('sort', 'newest')
    if sort not in sorts:
        raise ValidationError('Invalid sort.')
    page_number = _new_id(request.GET.get('page') or '1', 'page')
    paginator = Paginator(qs.order_by(*sorts[sort]), PAGE_SIZE)
    # Out-of-range requests return an empty terminal page, not repeated rows.
    if page_number > paginator.num_pages:
        return JsonResponse({'success': True, 'items': [], 'page': page_number,
                             'has_more': False, 'total': paginator.count, 'summary': summary})
    page = paginator.page(page_number)
    return JsonResponse({'success': True, 'items': [serializer(row) for row in page.object_list],
                         'page': page.number, 'has_more': page.has_next(), 'total': paginator.count,
                         'summary': summary})


def _new_status_filter(request, qs, choices):
    status = request.GET.get('status', 'all')
    if status == 'all':
        return qs
    if status not in choices:
        raise ValidationError('Invalid status filter.')
    return qs.filter(status=status)


# ============================================================
# SERVER-DRIVEN SCHEMA AND SCOPED FOREIGN-KEY LOOKUPS
# ============================================================

def _new_form_schema(form):
    fields = []
    for name, field in form.fields.items():
        model = getattr(getattr(form, '_meta', None), 'model', None)
        try:
            model_field = model._meta.get_field(name) if model else None
        except FieldDoesNotExist:
            model_field = None
        initial = form.initial.get(name, field.initial)
        if callable(initial):
            initial = initial()
        if isinstance(initial, (list, tuple)):
            initial = list(initial)
        if isinstance(field, django_forms.ModelChoiceField):
            input_type = 'lookup'
            if hasattr(initial, 'pk'):
                initial = initial.pk
        elif isinstance(field, django_forms.BooleanField):
            input_type = 'checkbox'
        elif isinstance(field, django_forms.DateTimeField):
            input_type = 'datetime-local'
        elif isinstance(field, django_forms.DateField):
            input_type = 'date'
        elif isinstance(field, (django_forms.DecimalField, django_forms.IntegerField)):
            input_type = 'number'
        elif isinstance(field, django_forms.ChoiceField):
            input_type = 'select'
        elif isinstance(field.widget, django_forms.Textarea):
            input_type = 'textarea'
        else:
            input_type = 'text'
        if isinstance(field.widget, django_forms.HiddenInput):
            input_type = 'hidden'
        item = {'name': name, 'label': force_str(field.label or name.replace('_', ' ').title()),
                'type': input_type, 'required': field.required, 'disabled': field.disabled,
                'help_text': force_str(field.help_text or ''), 'initial': _new_json_value(initial)}
        for attr in ('max_length', 'min_length', 'min_value', 'max_value', 'max_digits', 'decimal_places'):
            value = getattr(field, attr, None)
            if value is not None:
                item[attr] = _new_json_value(value)
        if model_field is not None and model_field.has_default() and initial is None:
            item['initial'] = _new_json_value(model_field.get_default())
        if input_type == 'number':
            item['step'] = field.widget.attrs.get('step', '1')
        if input_type == 'select':
            item['choices'] = [{'value': str(value), 'label': force_str(label)} for value, label in field.choices]
        fields.append(item)
    return fields


def _new_lookup_search(qs, query):
    # Search only known actual scalar fields, never arbitrary client paths.
    available = {f.name for f in qs.model._meta.concrete_fields}
    names = ('name', 'reference', 'number', 'account_number', 'manual_account_number',
             'code', 'phone', 'license_number', 'work_name', 'unit_name', 'product_name',
             'product_code', 'description', 'explanation', 'factor_name', 'external_reference')
    if query:
        condition = Q()
        for name in names:
            if name in available:
                condition |= Q(**{f'{name}__icontains': query})
        if _ps_parse_id(query):
            condition |= Q(pk=int(query))
        qs = qs.filter(condition) if condition else qs.none()
    return qs


def _new_lookup_items(qs, query):
    if qs.model is MasterProduct:
        qs = qs.select_related('unit')
    rows = _new_lookup_search(qs, query).order_by('-pk')[:25]
    items = []
    for row in rows:
        item = {'id': row.pk, 'name': _new_label(row)}
        for name in ('reference', 'code', 'number', 'account_number', 'unit_name', 'work_name',
                     'product_name', 'product_code', 'quantity', 'quantity_mon', 'rate',
                     'rate_per_mon', 'line_total', 'quantity_unit', 'rate_basis', 'version',
                     'kind', 'status', 'stock_unit', 'quantity_delta', 'debit', 'credit'):
            if hasattr(row, name):
                item[name] = _new_json_value(getattr(row, name))
        if isinstance(row, MasterProduct):
            item['unit'] = row.unit.symbol or row.unit.name
        items.append(item)
    return JsonResponse({'success': True, 'items': items})


def _new_lookup_field(form, field_name):
    field = form.fields.get(field_name)
    if not isinstance(field, django_forms.ModelChoiceField):
        raise ValidationError('Unknown or unavailable lookup field.')
    return field.queryset


def _new_apply_context(form, params, names):
    # Only select from the already-scoped form queryset. Never assign an
    # arbitrary FK id to a draft when preparing a dependent lookup.
    for name in names:
        if name not in params or name not in form.fields:
            continue
        field = form.fields[name]
        if not isinstance(field, django_forms.ModelChoiceField):
            continue
        raw = params.get(name, '')
        if field.disabled:
            continue
        identifier = _new_id(raw, name, optional=True)
        obj = field.queryset.filter(pk=identifier).first() if identifier is not None else None
        if identifier is not None and obj is None:
            raise ValidationError({name: ['Select an available company record.']})
        setattr(form.instance, name, obj)


# ============================================================
# T05-T27: 25 SHARED REGISTER SCREENS
# ============================================================

@login_required
@require_GET
def transaction_register_home(request, slug, register):
    kind = _register_kind(register)
    access = _new_access(request, slug)
    return render(request, 'erp_transactions/transaction_register.html', {
        'company': access.company, 'register': register, 'transaction_kind': kind,
        'register_title': TransactionKind(kind).label, **_new_permissions(access),
    })


@login_required
@require_GET
def transaction_register_schema(request, slug, register):
    company = _new_access(request, slug).company
    kind = _register_kind(register)
    item = TransactionDocument(company=company, kind=kind)
    header = TransactionDocumentForm(company=company, kind=kind, instance=item)
    roles = TRANSACTION_LINE_ROLES[kind]
    return JsonResponse({'success': True, 'kind': kind, 'title': TransactionKind(kind).label,
        'header_fields': _new_form_schema(header),
        'line_roles': [{'value': role, 'label': role.label, 'fields': _new_form_schema(
            TransactionLineForm(company=company, document=item, initial={'role': role}))} for role in roles],
        'min_lines': 0 if kind in HEADER_ONLY_KINDS or kind in OPTIONAL_LINE_KINDS else 1,
        'max_lines': 0 if kind in HEADER_ONLY_KINDS else 100, 'absolute_max': 125,
        'line_prefix': 'lines', 'draft_only': True})


@login_required
@require_GET
def transaction_register_lookup(request, slug, register):
    company = _new_access(request, slug).company
    kind = _register_kind(register)
    try:
        identifier = _new_id(request.GET.get('id'), optional=True)
        item = (get_object_or_404(_register_queryset(company, kind), pk=identifier) if identifier
                else TransactionDocument(company=company, kind=kind))
        header = TransactionDocumentForm(company=company, kind=kind, instance=item)
        field_name = request.GET.get('field', '')
        section = request.GET.get('section', 'header')
        if section == 'header':
            qs = _new_lookup_field(header, field_name)
        elif section == 'line':
            role = request.GET.get('role', '')
            if role not in TRANSACTION_LINE_ROLES[kind]:
                raise ValidationError('Invalid line role.')
            if not item.pk or kind != TransactionKind.RATE_FIX:
                _new_apply_context(header, request.GET, ('source_purchase', 'source_purchase_mon', 'source_document'))
            line_id = _new_id(request.GET.get('line_id'), 'line_id', optional=True)
            line = get_object_or_404(TransactionLine, document_id=item.pk, pk=line_id, role=role) if line_id and item.pk else None
            if line_id and line is None:
                raise Http404('Unknown transaction line.')
            line_form = TransactionLineForm(company=company, document=item, instance=line, initial={'role': role})
            qs = _new_lookup_field(line_form, field_name)
        else:
            raise ValidationError('Invalid lookup section.')
        return _new_lookup_items(qs, request.GET.get('q', '').strip()[:90])
    except ValidationError as error:
        return _new_validation(error)


@login_required
@require_GET
def transaction_register_data(request, slug, register):
    company = _new_access(request, slug).company
    kind = _register_kind(register)
    qs = _register_queryset(company, kind)
    try:
        query = request.GET.get('q', '').strip()[:110]
        if query:
            lines = TransactionLine.objects.filter(document_id=OuterRef('pk')).filter(
                Q(product_name__icontains=query) | Q(product_code__icontains=query) |
                Q(work_name__icontains=query) | Q(serial_number__icontains=query) | Q(description__icontains=query))
            qs = qs.filter(Q(reference__icontains=query) | Q(external_reference__icontains=query) |
                Q(notes__icontains=query) | Q(account__name__icontains=query) | Q(supplier__name__icontains=query) |
                Q(godown__name__icontains=query) | Q(serial_number__icontains=query) |
                Q(vehicle_number__icontains=query) | Q(challan_number__icontains=query) |
                Q(cheque_number__icontains=query) | Q(scale_ticket__icontains=query) |
                Q(factor_name__icontains=query) | Q(Exists(lines)))
        qs = _new_status_filter(request, qs, TransactionDraftStatus.values)
        for name in ('account', 'supplier', 'godown', 'destination_godown', 'transport', 'batch'):
            identifier = _new_id(request.GET.get(name), name, optional=True)
            if identifier:
                qs = qs.filter(**{name + '_id': identifier})
        for name, choices in (('direction', TransactionDocument.Direction.values), ('payment_mode', TransactionDocument.PaymentMode.values)):
            value = request.GET.get(name, 'all')
            if value != 'all':
                if value not in choices:
                    raise ValidationError({name: ['Invalid filter.']})
                qs = qs.filter(**{name: value})
        qs = _new_date_filters(request, qs, 'transaction_date')
        draft = qs.filter(status=TransactionDraftStatus.DRAFT)
        summary = {'total_count': qs.count(), 'draft_count': draft.count(),
                   'void_count': qs.filter(status=TransactionDraftStatus.VOID).count(),
                   'total_amount': str(draft.aggregate(value=Sum('total_amount'))['value'] or Decimal('0.00'))}
        return _new_page(request, qs, _register_item, summary, {
            'newest': ('-created_at', '-pk'), 'oldest': ('created_at', 'pk'),
            'date_desc': ('-transaction_date', '-pk'), 'date_asc': ('transaction_date', 'pk'),
            'reference_asc': ('reference', 'pk'), 'total_desc': ('-total_amount', '-pk'), 'total_asc': ('total_amount', 'pk'),
        })
    except ValidationError as error:
        return _new_validation(error)


@login_required
@require_GET
def transaction_register_detail(request, slug, register, item_id):
    company = _new_access(request, slug).company
    row = get_object_or_404(_register_queryset(company, _register_kind(register)), pk=item_id)
    return JsonResponse({'success': True, 'item': _register_item(row, detail=True)})


@login_required
@require_POST
def transaction_register_save(request, slug, register):
    kind = _register_kind(register)
    try:
        identifier = _new_id(request.POST.get('id'), optional=True)
        company = _new_access(request, slug, 'edit' if identifier else 'create').company
        row = get_object_or_404(_register_queryset(company, kind), pk=identifier) if identifier else None
        if row is not None:
            _new_check_version(request, row)
        item = row if row is not None else TransactionDocument(company=company, kind=kind)
        form = TransactionDocumentForm(request.POST, company=company, kind=kind, instance=item)
        formset = TransactionLineFormSet(request.POST, company=company, instance=item, prefix='lines')
        # The service validates fresh forms under locks, header FIRST. Do not
        # validate the old parent direction/source prematurely in the view.
        saved = save_transaction_document(company=company, actor=request.user, form=form,
                                          line_formset=formset, row=row)
        saved = get_object_or_404(_register_queryset(company, kind), pk=saved.pk)
        return JsonResponse({'success': True, 'message': 'Draft saved. No financial or stock posting occurred.',
                             'item': _register_item(saved, detail=True)}, status=200 if identifier else 201)
    except (ValidationError, ProtectedError) as error:
        return _new_validation(error)


@login_required
@require_POST
def transaction_register_void(request, slug, register, item_id):
    company = _new_access(request, slug, 'delete').company
    row = get_object_or_404(_register_queryset(company, _register_kind(register)), pk=item_id)
    try:
        _new_check_version(request, row)
        form = TransactionVoidForm(request.POST)
        if not form.is_valid():
            return _new_fail('Check the void reason and version.', errors=_errors(form))
        saved = void_transaction_document(company=company, actor=request.user, row=row, reason=form.cleaned_data['reason'])
        return JsonResponse({'success': True, 'message': 'Draft voided. No posting occurred.', 'item': _register_item(saved, detail=True)})
    except (ValidationError, ProtectedError) as error:
        return _new_validation(error)


# ============================================================
# T06 / T25 / T28: LABOUR RATES, APPROVALS, POSTING PROPOSALS
# ============================================================

def _workflow_form(workflow, company, actor, *, data=None, instance=None):
    if workflow == 'labour-rates':
        return LabourWorkRateForm(data, company=company, instance=instance)
    if workflow in _AUTH_KINDS:
        return TransactionAuthorizationForm(data, company=company, actor=actor, kind=_AUTH_KINDS[workflow])
    if workflow == 'posting-plans':
        return TransactionPostingPlanForm(data, company=company, actor=actor, instance=instance)
    if workflow == 'reconciliation':
        return TransactionReconciliationForm(data, company=company, actor=actor)
    raise Http404('Unknown transaction workflow.')


def _workflow_target_fields(workflow, form):
    # Narrow the lookup options without changing the service form's own checks.
    if workflow in _AUTH_KINDS:
        for name in TransactionAuthorization.TARGET_FIELDS:
            field = form.fields[name]
            if workflow == 'cash-authorization' and name != 'cash_transaction' or workflow == 'inventory-authorization' and name == 'cash_transaction':
                field.queryset = field.queryset.none()
            elif workflow == 'inventory-authorization' and name == 'document':
                field.queryset = field.queryset.filter(kind__in=TRADE_KINDS | PRODUCTION_KINDS | {TransactionKind.TRANSFER})
    return form


@login_required
@require_GET
def transaction_workflow_home(request, slug, workflow):
    _workflow_model(workflow)
    access = _new_access(request, slug)
    return render(request, 'erp_transactions/transaction_workflow.html', {
        'company': access.company, 'workflow': workflow, 'workflow_title': TRANSACTION_WORKFLOWS[workflow][1],
        **_new_permissions(access),
    })


@login_required
@require_GET
def transaction_workflow_schema(request, slug, workflow):
    _workflow_model(workflow)
    access = _new_access(request, slug)
    form = _workflow_target_fields(workflow, _workflow_form(workflow, access.company, request.user))
    header_fields = _new_form_schema(form)
    if workflow in _AUTH_KINDS:
        allowed = {'cash_transaction'} if workflow == 'cash-authorization' else set(TransactionAuthorization.TARGET_FIELDS) - {'cash_transaction'}
        header_fields = [field for field in header_fields if field['name'] not in TransactionAuthorization.TARGET_FIELDS or field['name'] in allowed]
    result = {'success': True, 'workflow': workflow, 'title': TRANSACTION_WORKFLOWS[workflow][1],
              'header_fields': header_fields, 'line_fields': [], 'min_lines': 0, 'max_lines': 0,
              'can_update': workflow in ('labour-rates', 'posting-plans'), 'draft_only': True,
              'decision_fields': [], 'absolute_max': 125, 'line_prefix': 'entries'}
    if workflow in _AUTH_KINDS:
        result['decision_fields'] = _new_form_schema(TransactionAuthorizationDecisionForm())
    elif workflow == 'posting-plans':
        result['line_fields'] = _new_form_schema(TransactionPostingEntryForm(company=access.company, plan=form.instance))
        result.update(min_lines=1, max_lines=100, decision_fields=_new_form_schema(TransactionPostingReviewForm()))
    return JsonResponse(result)


@login_required
@require_GET
def transaction_workflow_lookup(request, slug, workflow):
    company = _new_access(request, slug).company
    _workflow_model(workflow)
    try:
        identifier = _new_id(request.GET.get('id'), optional=True)
        row = get_object_or_404(_workflow_queryset(company, workflow), pk=identifier) if identifier else None
        form = _workflow_target_fields(workflow, _workflow_form(workflow, company, request.user,
                                       instance=row if workflow in ('labour-rates', 'posting-plans') else None))
        section = request.GET.get('section', 'header')
        field = request.GET.get('field', '')
        if section == 'header':
            qs = _new_lookup_field(form, field)
            if workflow == 'reconciliation' and field == 'entry':
                plan_id = _new_id(request.GET.get('plan'), 'plan', optional=True)
                qs = qs.filter(plan_id=plan_id) if plan_id else qs.none()
        elif section == 'line' and workflow == 'posting-plans':
            line_id = _new_id(request.GET.get('line_id'), 'line_id', optional=True)
            entry = get_object_or_404(TransactionPostingEntry, plan_id=row.pk, pk=line_id) if row and line_id else None
            if line_id and entry is None:
                raise Http404('Unknown posting entry.')
            qs = _new_lookup_field(TransactionPostingEntryForm(company=company, plan=form.instance, instance=entry), field)
        else:
            raise ValidationError('Invalid lookup section.')
        return _new_lookup_items(qs, request.GET.get('q', '').strip()[:90])
    except ValidationError as error:
        return _new_validation(error)


@login_required
@require_GET
def transaction_workflow_data(request, slug, workflow):
    company = _new_access(request, slug).company
    qs = _workflow_queryset(company, workflow)
    try:
        query = request.GET.get('q', '').strip()[:110]
        if workflow == 'labour-rates':
            field = 'updated_at'
            if query:
                qs = qs.filter(Q(work_name__icontains=query) | Q(unit_name__icontains=query))
            status = request.GET.get('status', 'all')
            if status not in ('all', 'active', 'inactive'):
                raise ValidationError('Invalid status filter.')
            if status != 'all':
                qs = qs.filter(is_active=status == 'active')
            qs = _new_date_filters(request, qs, field)
            summary = {'total_count': qs.count(), 'active_count': qs.filter(is_active=True).count(), 'inactive_count': qs.filter(is_active=False).count()}
        elif workflow in _AUTH_KINDS or workflow == 'posting-plans':
            field = 'requested_at' if workflow in _AUTH_KINDS else 'posting_date'
            if query:
                condition = Q()
                for name in TransactionAuthorization.TARGET_FIELDS:
                    condition |= Q(**{name + '__reference__icontains': query})
                if workflow in _AUTH_KINDS:
                    condition |= Q(request_note__icontains=query) | Q(decision_note__icontains=query)
                else:
                    condition |= Q(reference__icontains=query) | Q(rule_version__icontains=query) | Q(decision_note__icontains=query)
                qs = qs.filter(condition)
            qs = _new_status_filter(request, qs, qs.model.Status.values)
            qs = _new_date_filters(request, qs, field)
            summary = {'total_count': qs.count(), **{status.lower() + '_count': qs.filter(status=status).count() for status in qs.model.Status.values}}
        else:
            field = 'checked_at'
            if query:
                qs = qs.filter(Q(plan__reference__icontains=query) | Q(evidence_reference__icontains=query) | Q(notes__icontains=query))
            plan_id = _new_id(request.GET.get('plan'), 'plan', optional=True)
            if plan_id:
                qs = qs.filter(plan_id=plan_id)
            basis = request.GET.get('basis', 'all')
            if basis != 'all':
                if basis not in TransactionReconciliation.Basis.values:
                    raise ValidationError('Invalid reconciliation basis.')
                qs = qs.filter(basis=basis)
            qs = _new_date_filters(request, qs, field)
            summary = {'total_count': qs.count(), 'matched_count': qs.filter(difference=0).count(), 'difference_count': qs.exclude(difference=0).count()}
        return _new_page(request, qs, _workflow_item, summary, {
            'newest': ('-' + field, '-pk'), 'oldest': (field, 'pk'),
            'date_desc': ('-' + field, '-pk'), 'date_asc': (field, 'pk'),
        })
    except ValidationError as error:
        return _new_validation(error)


@login_required
@require_GET
def transaction_workflow_detail(request, slug, workflow, item_id):
    company = _new_access(request, slug).company
    row = get_object_or_404(_workflow_queryset(company, workflow), pk=item_id)
    return JsonResponse({'success': True, 'item': _workflow_item(row, detail=True)})


@login_required
@require_POST
def transaction_workflow_save(request, slug, workflow):
    _workflow_model(workflow)
    try:
        identifier = _new_id(request.POST.get('id'), optional=True)
        company = _new_access(request, slug, 'edit' if identifier else 'create').company
        row = get_object_or_404(_workflow_queryset(company, workflow), pk=identifier) if identifier else None
        if row and workflow not in ('labour-rates', 'posting-plans'):
            raise TransactionConflict('Issued workflow records cannot be edited.')
        if workflow == 'posting-plans' and row:
            _new_check_version(request, row)
        if workflow == 'labour-rates' and row and request.POST.get('updated_at', '') != row.updated_at.isoformat():
            raise TransactionConflict('The labour rate changed. Reload and retry.')
        form = _workflow_form(workflow, company, request.user, data=request.POST, instance=row)
        if workflow == 'labour-rates':
            saved = save_labour_work_rate(company=company, actor=request.user, form=form, row=row,
                                          expected_updated_at=request.POST.get('updated_at') if row else None)
        elif workflow in _AUTH_KINDS:
            saved = request_transaction_authorization(company=company, actor=request.user, form=form)
        elif workflow == 'posting-plans':
            entries = TransactionPostingEntryFormSet(request.POST, company=company, instance=form.instance, prefix='entries')
            saved = save_transaction_posting_plan(company=company, actor=request.user, form=form, entry_formset=entries, row=row)
        else:
            saved = record_transaction_reconciliation(company=company, actor=request.user, form=form)
        saved = get_object_or_404(_workflow_queryset(company, workflow), pk=saved.pk)
        return JsonResponse({'success': True, 'message': 'Record saved. No posting occurred.',
                             'item': _workflow_item(saved, detail=True)}, status=200 if identifier else 201)
    except (ValidationError, ProtectedError) as error:
        return _new_validation(error)


@login_required
@require_POST
def transaction_workflow_decision(request, slug, workflow, item_id):
    company = _new_access(request, slug, 'edit').company
    if workflow not in (*_AUTH_KINDS, 'posting-plans'):
        raise Http404('This workflow does not accept decisions.')
    row = get_object_or_404(_workflow_queryset(company, workflow), pk=item_id)
    try:
        if workflow in _AUTH_KINDS:
            form = TransactionAuthorizationDecisionForm(request.POST)
            if not form.is_valid():
                return _new_fail('Check the decision fields.', errors=_errors(form))
            saved = decide_transaction_authorization(company=company, actor=request.user, row=row, **form.cleaned_data)
        else:
            _new_check_version(request, row)
            form = TransactionPostingReviewForm(request.POST)
            if not form.is_valid():
                return _new_fail('Check the review fields.', errors=_errors(form))
            saved = review_transaction_posting_plan(company=company, actor=request.user, row=row, **form.cleaned_data)
        return JsonResponse({'success': True, 'message': 'Decision saved. No posting occurred.', 'item': _workflow_item(saved, detail=True)})
    except (ValidationError, ProtectedError) as error:
        return _new_validation(error)


@login_required
@require_POST
def transaction_workflow_deactivate(request, slug, workflow, item_id):
    company = _new_access(request, slug, 'delete').company
    if workflow != 'labour-rates':
        raise Http404('This workflow does not support deactivation.')
    row = get_object_or_404(_workflow_queryset(company, workflow), pk=item_id)
    try:
        if request.POST.get('updated_at', '') != row.updated_at.isoformat():
            raise TransactionConflict('The labour rate changed. Reload and retry.')
        saved = deactivate_labour_work_rate(company=company, actor=request.user, row=row)
        return JsonResponse({'success': True, 'message': 'Labour work rate deactivated.', 'item': _workflow_item(saved)})
    except (ValidationError, ProtectedError) as error:
        return _new_validation(error)
