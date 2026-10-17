"""Company-scoped rice mill master data with immutable creator username snapshots.

Units remain an internal dependency of products, purchasing, and inventory;
there is intentionally no separate Product Unit management screen.
"""

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_GET, require_POST

from .company_access import get_company_access
from .models import (
    CompanyModule,
    MasterCategory,
    MasterGodown,
    MasterProduct,
    MasterSupplier,
    MasterUnit,
)

MODULE_KEY = "master-data"
KINDS = {
    "categories": (
        MasterCategory,
        ("name", "description", "is_bag", "is_card", "product_type", "is_sale_item", "is_active"),
    ),
    "units": (MasterUnit, ("name", "symbol", "is_active")),
    "products": (
        MasterProduct,
        (
            "name", "code", "category", "unit", "secondary_unit",
            "units_per_bag", "units_per_mon", "kg_weight", "minimum_price",
            "alert_quantity", "unit_project_name", "empty_bag_product",
            "insert_card", "bag_size", "purchase_rate", "sales_rate", "is_active",
        ),
    ),
    "suppliers": (MasterSupplier, ("name", "phone", "email", "address", "is_active")),
    "godowns": (MasterGodown, ("number", "name", "address", "incharge", "is_active")),
}
RATE_KINDS = {
    "sales-rates": "sales_rate",
    "purchase-rates": "purchase_rate",
}
VISIBLE_KINDS = ("categories", "products", "sales-rates", "purchase-rates", "suppliers", "godowns")
BOOL_FIELDS = {"is_active", "is_bag", "is_card", "is_sale_item", "insert_card"}
RELATED_FIELDS = {"category", "unit", "empty_bag_product"}


def _access(request, slug, action="view"):
    access = get_company_access(request, slug)
    company = access.company
    if (
        not company.is_active
        or not CompanyModule.objects.filter(
            company=company, module_key=MODULE_KEY, is_active=True
        ).exists()
        or not access.can_module(MODULE_KEY, action)
    ):
        raise PermissionDenied
    return access


def _kind(kind):
    if kind not in KINDS and kind not in RATE_KINDS:
        raise Http404("Unknown master-data section.")
    return kind


def _form(kind, company, *args, **kwargs):
    if kind in RATE_KINDS:
        model, fields = MasterProduct, (RATE_KINDS[kind],)
    else:
        model, fields = KINDS[kind]
    form_type = type(
        "Scoped" + model.__name__ + "Form",
        (forms.ModelForm,),
        {"Meta": type("Meta", (), {"model": model, "fields": fields})},
    )
    form = form_type(*args, **kwargs)
    if kind == "products":
        category_id = getattr(form.instance, "category_id", None)
        unit_id = getattr(form.instance, "unit_id", None)
        empty_bag_id = getattr(form.instance, "empty_bag_product_id", None)
        form.fields["category"].queryset = MasterCategory.objects.filter(
            company=company
        ).filter(Q(is_active=True) | Q(pk=category_id))
        form.fields["unit"].queryset = MasterUnit.objects.filter(
            company=company
        ).filter(Q(is_active=True) | Q(pk=unit_id))
        form.fields["empty_bag_product"].queryset = MasterProduct.objects.filter(
            company=company
        ).filter(Q(is_active=True) | Q(pk=empty_bag_id))
    return form


def _serialize(obj, kind):
    result = {
        "id": obj.pk,
        "name": obj.name,
        "is_active": obj.is_active,
        "created_at": obj.created_at.isoformat() if obj.created_at else "",
        "created_by_username": obj.created_by_username or "",
        "updated_by_username": obj.updated_by_username or "",
    }
    fields = (RATE_KINDS[kind],) if kind in RATE_KINDS else KINDS[kind][1]
    for field in fields:
        if field in ("name", "is_active"):
            continue
        if field in RELATED_FIELDS:
            related = getattr(obj, field)
            result[field] = getattr(obj, field + "_id") or ""
            result[field + "_label"] = related.name if related else ""
        elif field in BOOL_FIELDS:
            result[field] = bool(getattr(obj, field))
        else:
            value = getattr(obj, field)
            result[field] = "" if value is None else str(value)
    if kind in RATE_KINDS:
        result.update({
            "code": obj.code,
            "category_label": obj.category.name,
            "unit_label": obj.unit.name,
        })
    return result


def _lookups(company):
    return {
        "categories": list(
            MasterCategory.objects.filter(company=company, is_active=True)
            .order_by("name").values("id", "name")
        ),
        "units": list(
            MasterUnit.objects.filter(company=company, is_active=True)
            .order_by("name").values("id", "name", "symbol")
        ),
        "products": list(
            MasterProduct.objects.filter(company=company, is_active=True)
            .order_by("name").values("id", "name", "code")
        ),
    }


@login_required
@require_GET
def master_data_home(request, slug):
    access = _access(request, slug)
    company = access.company
    counts = {
        kind: model.objects.filter(company=company).count()
        for kind, (model, _) in KINDS.items() if kind != "units"
    }
    initial_tab = {
        "master_data_categories": "categories",
        "master_data_products": "products",
        "master_data_sales_rates": "sales-rates",
        "master_data_purchase_rates": "purchase-rates",
        "master_data_godowns": "godowns",
        "master_data_suppliers": "suppliers",
    }.get(getattr(request.resolver_match, "url_name", ""), "products")
    counts["sales_rates"] = counts["products"]
    counts["purchase_rates"] = counts["products"]
    return render(request, "backend/companies/master_data.html", {
        "company": company,
        "counts": counts,
        "initial_tab": initial_tab,
        "can_edit_master": access.can_module(MODULE_KEY, "edit"),
        "can_create_master": access.can_module(MODULE_KEY, "create"),
        "can_delete_master": access.can_module(MODULE_KEY, "delete"),
        "page_heading": "Product Information",
        "page_description": company.name + " | Rice Mill ERP",
    })


@login_required
@require_GET
def master_data_list(request, slug, kind):
    access = _access(request, slug)
    kind = _kind(kind)
    model = MasterProduct if kind in RATE_KINDS else KINDS[kind][0]
    queryset = model.objects.filter(company=access.company)
    if model is MasterProduct:
        queryset = queryset.select_related("category", "unit", "empty_bag_product")
    search = request.GET.get("q", "").strip()[:100]
    if search:
        query = Q(name__icontains=search) | Q(created_by_username__icontains=search)
        if model is MasterProduct:
            query |= Q(code__icontains=search) | Q(category__name__icontains=search)
        if kind == "godowns":
            query |= Q(number__icontains=search) | Q(incharge__icontains=search)
        queryset = queryset.filter(query)
    status = request.GET.get("status", "all")
    if status in ("active", "inactive"):
        queryset = queryset.filter(is_active=(status == "active"))
    page = Paginator(queryset.order_by("name", "pk"), 20).get_page(
        request.GET.get("page", "1")
    )
    return JsonResponse({
        "success": True,
        "items": [_serialize(obj, kind) for obj in page.object_list],
        "count": page.paginator.count,
        "has_more": page.has_next(),
        "next_page": page.next_page_number() if page.has_next() else None,
        "lookups": _lookups(access.company) if page.number == 1 else None,
    })


@login_required
@require_POST
def master_data_save(request, slug, kind):
    kind = _kind(kind)
    record_id = request.POST.get("id", "").strip()
    if record_id and not record_id.isdecimal():
        return JsonResponse({"success": False, "message": "Invalid record identifier."}, status=400)
    if kind in RATE_KINDS and not record_id:
        return JsonResponse({"success": False, "message": "Select an existing product to update its rate."}, status=400)
    action = "edit" if record_id else "create"
    access = _access(request, slug, action)
    model = MasterProduct if kind in RATE_KINDS else KINDS[kind][0]
    instance = get_object_or_404(model, pk=record_id, company=access.company) if record_id else None
    form = _form(kind, access.company, request.POST, instance=instance)
    if not form.is_valid():
        return JsonResponse({"success": False, "errors": form.errors.get_json_data()}, status=400)
    try:
        with transaction.atomic():
            item = form.save(commit=False)
            item.company = access.company
            username = request.user.get_username()
            if instance is None:
                item.created_by = request.user
                item.created_by_username = username
            item.updated_by = request.user
            item.updated_by_username = username
            item.save()
    except (IntegrityError, ValueError, ValidationError) as exc:
        return JsonResponse({
            "success": False,
            "message": "Duplicate or invalid record. Check the company-specific fields.",
        }, status=400)
    return JsonResponse({
        "success": True,
        "item": _serialize(item, kind),
        "message": "Saved successfully.",
    })


@login_required
@require_POST
def master_data_delete(request, slug, kind, item_id):
    kind = _kind(kind)
    if kind in RATE_KINDS:
        return JsonResponse({"success": False, "message": "Rate records cannot be deleted."}, status=405)
    access = _access(request, slug, "delete")
    item = get_object_or_404(KINDS[kind][0], company=access.company, pk=item_id)
    try:
        item.delete()
    except IntegrityError:
        return JsonResponse({
            "success": False,
            "message": "This record is in use and cannot be deleted.",
        }, status=409)
    return JsonResponse({"success": True, "message": "Record deleted."})
