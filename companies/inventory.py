"""C08-A: company-isolated inventory balances and explicit purchase receipts.

A C07 purchase marked confirmed is NOT automatically received. Posting is
explicit, serialized per company, and protected against duplicate attempts.
"""
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_GET, require_POST

from .company_access import get_company_access
from .activity_audit import record_company_activity
from .models import (
    Company, CompanyModule, MasterProduct, PurchaseOrder,
    StockBalance, StockMovement,
)

MODULE_KEY = "inventory"


def _access(request, slug, action="view"):
    access = get_company_access(request, slug)
    if (
        not access.company.is_active
        or not CompanyModule.objects.filter(company=access.company, module_key=MODULE_KEY, is_active=True).exists()
        or not access.can_module(MODULE_KEY, action)
    ):
        raise PermissionDenied
    return access


def _page(queryset, request, serializer):
    page = Paginator(queryset, 20).get_page(request.GET.get("page", "1"))
    return JsonResponse({
        "success": True, "items": [serializer(item) for item in page.object_list],
        "count": page.paginator.count, "has_more": page.has_next(),
        "next_page": page.next_page_number() if page.has_next() else None,
    })


@login_required
@require_GET
def inventory_home(request, slug):
    access = _access(request, slug)
    return render(request, "backend/companies/inventory.html", {
        "company": access.company,
        "page_heading": "Inventory",
        "page_description": f"{access.company.name} | Godown stock",
        "can_receive": access.can_module(MODULE_KEY, "edit"),
    })


@login_required
@require_GET
def inventory_balances(request, slug):
    company = _access(request, slug).company
    qs = StockBalance.objects.filter(company=company).select_related("product", "product__unit", "godown")
    q = request.GET.get("q", "").strip()[:100]
    if q:
        qs = qs.filter(Q(product__name__icontains=q) | Q(product__code__icontains=q) | Q(godown__name__icontains=q) | Q(godown__number__icontains=q))
    return _page(qs.order_by("godown__name", "product__name", "id"), request, lambda row: {
        "id": row.id, "godown": row.godown.name, "godown_number": row.godown.number,
        "product": row.product.name, "code": row.product.code,
        "unit": row.product.unit.symbol, "quantity": str(row.quantity),
    })


@login_required
@require_GET
def inventory_movements(request, slug):
    company = _access(request, slug).company
    qs = StockMovement.objects.filter(company=company).select_related("godown", "product")
    q = request.GET.get("q", "").strip()[:100]
    if q:
        qs = qs.filter(Q(reference__icontains=q) | Q(product__name__icontains=q) | Q(product__code__icontains=q) | Q(godown__name__icontains=q))
    return _page(qs.order_by("-created_at", "-id"), request, lambda row: {
        "id": row.id, "kind": row.get_kind_display(), "reference": row.reference,
        "godown": row.godown.name, "product": row.product.name,
        "quantity": str(row.quantity_delta), "date": row.created_at.isoformat(),
        "created_by_username": row.created_by_username,
    })


@login_required
@require_GET
def inventory_receivable(request, slug):
    access = _access(request, slug)
    company = access.company
    purchase_ids = StockMovement.objects.filter(
        company=company, kind=StockMovement.Kind.PURCHASE,
        event_key__startswith="purchase-item:",
    ).values_list("event_key", flat=True)
    # A purchase has been fully posted when all its lines have ledger events.
    # Iterate over a bounded result set for the selection control.
    candidates = PurchaseOrder.objects.filter(
        company=company, status=PurchaseOrder.Status.CONFIRMED,
    ).select_related("supplier", "godown").prefetch_related("items").order_by("-id")[:250]
    posted_keys = set(purchase_ids)
    items = []
    for purchase in candidates:
        lines = list(purchase.items.all())
        if lines and not all(f"purchase-item:{line.pk}" in posted_keys for line in lines):
            items.append({
                "id": purchase.pk, "number": purchase.number,
                "supplier": purchase.supplier.name, "godown": purchase.godown.name,
                "date": purchase.purchase_date.isoformat(),
                "lines": len(lines),
            })
    return JsonResponse({"success": True, "items": items})


@login_required
@require_POST
def inventory_receive_purchase(request, slug, purchase_id):
    access = _access(request, slug, "edit")
    company = access.company
    with transaction.atomic():
        # All inventory writes must lock the company row first, consistently.
        Company.objects.select_for_update().get(pk=company.pk)
        purchase = get_object_or_404(
            PurchaseOrder.objects.select_for_update().filter(company=company).prefetch_related("items"),
            pk=purchase_id,
        )
        if purchase.status != PurchaseOrder.Status.CONFIRMED:
            return JsonResponse({"success": False, "message": "Only confirmed purchases can be received."}, status=409)
        lines = list(purchase.items.all())
        if not lines:
            return JsonResponse({"success": False, "message": "Empty purchases cannot be received."}, status=409)
        keys = [f"purchase-item:{line.pk}" for line in lines]
        existing = set(StockMovement.objects.filter(company=company, event_key__in=keys).values_list("event_key", flat=True))
        if existing:
            return JsonResponse({"success": False, "message": "This purchase has already been received or has partial legacy postings. No stock was changed."}, status=409)
        for line in lines:
            product = get_object_or_404(MasterProduct, company=company, pk=line.product_id)
            quantity = Decimal(line.quantity)
            if quantity <= 0:
                return JsonResponse({"success": False, "message": "Purchase contains an invalid quantity."}, status=409)
            balance, _ = StockBalance.objects.get_or_create(
                company=company, godown=purchase.godown, product=product,
                defaults={"quantity": Decimal("0.000")},
            )
            balance = StockBalance.objects.select_for_update().get(pk=balance.pk)
            balance.quantity += quantity
            balance.full_clean()
            balance.save(update_fields=["quantity", "updated_at"])
            StockMovement.objects.create(
                company=company, godown=purchase.godown, product=product,
                kind=StockMovement.Kind.PURCHASE,
                quantity_delta=quantity,
                reference=purchase.number,
                event_key=f"purchase-item:{line.pk}",
                notes=f"C07 purchase receipt, item #{line.pk}",
                created_by=request.user,
                created_by_username=request.user.get_username(),
            )
        record_company_activity(
            company=company, actor=request.user, module_key=MODULE_KEY,
            entity_type="purchase-receipt", record_pk=purchase.pk,
            record_label=purchase.number, action="receive",
            after={
                "purchase_id": purchase.pk,
                "number": purchase.number,
                "godown_id": purchase.godown_id,
                "godown_name": purchase.godown.name,
                "lines": [
                    {"item_id": line.pk, "product_id": line.product_id,
                     "quantity": str(line.quantity)} for line in lines
                ],
            },
        )
    return JsonResponse({"success": True, "message": f"{purchase.number} received into {purchase.godown.name}."})
