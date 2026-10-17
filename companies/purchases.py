"""C07 company-scoped purchases. No inventory/accounting posting in this phase."""
import json
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.core.paginator import Paginator
from django.views.decorators.http import require_GET, require_POST

from .company_access import get_company_access
from .activity_audit import record_company_activity
from .models import CompanyModule, MasterGodown, MasterProduct, MasterSupplier, PurchaseOrder, PurchaseOrderItem

MODULE_KEY = "purchasing"
CENT = Decimal("0.01")


def _access(request, slug, action="view"):
    access = get_company_access(request, slug)
    if not access.company.is_active or not CompanyModule.objects.filter(company=access.company, module_key=MODULE_KEY, is_active=True).exists() or not access.can_module(MODULE_KEY, action):
        raise PermissionDenied
    return access


def _json_error(message, status=400, errors=None):
    response = {"success": False, "message": message}
    if errors is not None:
        response["errors"] = errors
    return JsonResponse(response, status=status)


def _serialize(purchase, with_items=False):
    data = {
        "id": purchase.pk, "number": purchase.number,
        "supplier": purchase.supplier_id, "supplier_name": purchase.supplier.name,
        "godown": purchase.godown_id, "godown_name": purchase.godown.name,
        "purchase_date": purchase.purchase_date.isoformat(),
        "reference": purchase.reference, "notes": purchase.notes,
        "status": purchase.status, "total": str(purchase.total),
        "created_at": purchase.created_at.isoformat(),
        "created_by_username": purchase.created_by_username,
        "updated_by_username": purchase.updated_by_username,
        "confirmed_by_username": purchase.confirmed_by_username,
    }
    if with_items:
        data["items"] = [
            {"product": item.product_id, "product_name": item.product_name, "product_code": item.product_code,
             "unit_name": item.unit_name, "quantity": str(item.quantity), "rate": str(item.rate),
             "line_total": str(item.line_total)} for item in purchase.items.all()
        ]
    return data


def _lookups(company):
    return {
        "suppliers": list(MasterSupplier.objects.filter(company=company, is_active=True).order_by("name").values("id", "name")),
        "godowns": list(MasterGodown.objects.filter(company=company, is_active=True).order_by("name").values("id", "name")),
        "products": [{"id": p.id, "name": p.name, "code": p.code, "unit": p.unit.name, "rate": str(p.purchase_rate)} for p in MasterProduct.objects.filter(company=company, is_active=True).select_related("unit").order_by("name")],
    }


@login_required
@require_GET
def purchase_home(request, slug):
    access = _access(request, slug)
    return render(request, "backend/companies/purchases.html", {
        "company": access.company, "page_heading": "Purchases", "page_description": access.company.name + " | Rice Mill ERP",
        "can_create_purchase": access.can_module(MODULE_KEY, "create"),
        "can_edit_purchase": access.can_module(MODULE_KEY, "edit"),
        "can_delete_purchase": access.can_module(MODULE_KEY, "delete"),
    })


@login_required
@require_GET
def purchase_list(request, slug):
    company = _access(request, slug).company
    qs = PurchaseOrder.objects.filter(company=company).select_related("supplier", "godown")
    q = request.GET.get("q", "").strip()[:100]
    if q:
        qs = qs.filter(Q(number__icontains=q) | Q(supplier__name__icontains=q) | Q(reference__icontains=q))
    status = request.GET.get("status", "all")
    if status in PurchaseOrder.Status.values:
        qs = qs.filter(status=status)
    page = Paginator(qs.order_by("-created_at", "-id"), 20).get_page(request.GET.get("page", "1"))
    return JsonResponse({"success": True, "items": [_serialize(row) for row in page.object_list], "count": page.paginator.count,
                         "has_more": page.has_next(), "next_page": page.next_page_number() if page.has_next() else None})


@login_required
@require_GET
def purchase_lookups(request, slug):
    return JsonResponse({"success": True, "lookups": _lookups(_access(request, slug).company)})


@login_required
@require_GET
def purchase_detail(request, slug, purchase_id):
    company = _access(request, slug).company
    row = get_object_or_404(PurchaseOrder.objects.filter(company=company).select_related("supplier", "godown").prefetch_related("items"), pk=purchase_id)
    return JsonResponse({"success": True, "purchase": _serialize(row, with_items=True)})


def _decimal(value, max_value, places):
    try:
        number = Decimal(str(value))
        if not number.is_finite() or number <= 0 or number > max_value or number.as_tuple().exponent < -places:
            return None
        return number
    except (InvalidOperation, TypeError, ValueError):
        return None


@login_required
@require_POST
def purchase_save(request, slug):
    purchase_id = request.POST.get("id", "").strip()
    access = _access(request, slug, "edit" if purchase_id else "create")
    company = access.company
    try:
        purchase_date = date.fromisoformat(request.POST.get("purchase_date", ""))
    except ValueError:
        return _json_error("Enter a valid purchase date.")
    supplier = MasterSupplier.objects.filter(company=company, is_active=True, pk=request.POST.get("supplier", "")).first() if request.POST.get("supplier", "").isdigit() else None
    godown = MasterGodown.objects.filter(company=company, is_active=True, pk=request.POST.get("godown", "")).first() if request.POST.get("godown", "").isdigit() else None
    if not supplier or not godown:
        return _json_error("Select an active supplier and godown from this company.")
    try:
        raw_items = json.loads(request.POST.get("items", "[]"))
    except (ValueError, TypeError):
        return _json_error("Invalid purchase items.")
    if not isinstance(raw_items, list) or not 1 <= len(raw_items) <= 100:
        return _json_error("A purchase requires 1 to 100 items.")
    product_ids = [str(i.get("product", "")) for i in raw_items if isinstance(i, dict)]
    if len(product_ids) != len(raw_items) or any(not x.isdigit() for x in product_ids):
        return _json_error("Invalid product selection.")
    products = {str(p.pk): p for p in MasterProduct.objects.filter(company=company, is_active=True, pk__in=product_ids).select_related("unit")}
    items = []
    total = Decimal("0")
    for index, data in enumerate(raw_items):
        product = products.get(str(data["product"]))
        qty = _decimal(data.get("quantity"), Decimal("9999999999999.999"), 3)
        rate = _decimal(data.get("rate"), Decimal("99999999999999.99"), 2)
        if not product or qty is None or rate is None:
            return _json_error(f"Line {index + 1}: select an active company product, positive quantity and rate.")
        line_total = (qty * rate).quantize(CENT, rounding=ROUND_HALF_UP)
        total += line_total
        if total > Decimal("9999999999999999.99"):
            return _json_error("Purchase total exceeds the allowed amount.")
        items.append((product, qty, rate, line_total))
    reference = request.POST.get("reference", "").strip()[:120]
    notes = request.POST.get("notes", "").strip()[:5000]
    try:
        with transaction.atomic():
            if purchase_id:
                if not purchase_id.isdigit():
                    return _json_error("Invalid purchase identifier.")
                purchase = get_object_or_404(PurchaseOrder.objects.select_for_update(), company=company, pk=purchase_id)
                if purchase.status != PurchaseOrder.Status.DRAFT:
                    return _json_error("Only draft purchases can be edited.", 409)
                audit_before = _serialize(purchase, with_items=True)
            else:
                audit_before = None
                # Per-company sequence is allocated under a company row lock.
                from .models import Company
                Company.objects.select_for_update().get(pk=company.pk)
                latest = PurchaseOrder.objects.filter(company=company).order_by("-id").first()
                next_num = (latest.pk + 1) if latest else 1
                purchase = PurchaseOrder(company=company, number=f"PO-{company.pk}-{next_num:07d}", created_by=request.user, created_by_username=request.user.get_username())
            purchase.supplier = supplier
            purchase.godown = godown
            purchase.purchase_date = purchase_date
            purchase.reference = reference
            purchase.notes = notes
            purchase.total = total
            purchase.updated_by = request.user
            purchase.updated_by_username = request.user.get_username()
            purchase.full_clean()
            purchase.save()
            purchase.items.all().delete()
            PurchaseOrderItem.objects.bulk_create([
                PurchaseOrderItem(purchase=purchase, product=product, product_name=product.name,
                                  product_code=product.code, unit_name=product.unit.name,
                                  quantity=qty, rate=rate, line_total=line_total, sort_order=index)
                for index, (product, qty, rate, line_total) in enumerate(items)
            ])
            record_company_activity(
                company=company, actor=request.user, module_key=MODULE_KEY,
                entity_type="purchases", record_pk=purchase.pk,
                record_label=purchase.number,
                action="update" if purchase_id else "create",
                before=audit_before,
                after=_serialize(purchase, with_items=True),
            )
    except IntegrityError:
        return _json_error("Could not save this purchase. Please retry.", 409)
    return JsonResponse({"success": True, "message": "Draft saved successfully.", "id": purchase.pk})


@login_required
@require_POST
def purchase_transition(request, slug, purchase_id, operation):
    if operation not in ("confirm", "cancel"):
        return _json_error("Unknown operation.", 404)
    access = _access(request, slug, "edit" if operation == "confirm" else "delete")
    with transaction.atomic():
        purchase = get_object_or_404(PurchaseOrder.objects.select_for_update(), company=access.company, pk=purchase_id)
        if purchase.status != PurchaseOrder.Status.DRAFT:
            return _json_error("Only a draft purchase can change status.", 409)
        if not purchase.items.exists():
            return _json_error("Cannot confirm an empty purchase.")
        audit_before = _serialize(purchase)
        if operation == "confirm":
            purchase.status = PurchaseOrder.Status.CONFIRMED
            purchase.confirmed_by = request.user
            purchase.confirmed_by_username = request.user.get_username()
            purchase.confirmed_at = timezone.now()
            purchase.updated_by = request.user
            purchase.updated_by_username = request.user.get_username()
            purchase.save(update_fields=["status", "confirmed_by", "confirmed_by_username", "confirmed_at", "updated_by", "updated_by_username", "updated_at"])
        else:
            purchase.status = PurchaseOrder.Status.CANCELLED
            purchase.updated_by = request.user
            purchase.updated_by_username = request.user.get_username()
            purchase.save(update_fields=["status", "updated_by", "updated_by_username", "updated_at"])
        record_company_activity(
            company=access.company, actor=request.user, module_key=MODULE_KEY,
            entity_type="purchases", record_pk=purchase.pk,
            record_label=purchase.number, action=operation,
            before=audit_before, after=_serialize(purchase),
        )
    return JsonResponse({"success": True, "message": f"Purchase {purchase.status}."})
