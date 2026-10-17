"""Company-scoped Rice Mill Master Data.

Each visible URL resolves its own server-rendered section. Existing JSON
contracts and C07/C08 foreign keys remain intact. Master writes and activity
logs share one atomic transaction; usernames are always taken from request.user.
"""

from uuid import uuid4

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.db.models.deletion import ProtectedError, RestrictedError
from django.http import Http404, JsonResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_GET, require_POST

from .activity_audit import record_company_activity
from .company_access import get_company_access
from .models import (
    CompanyActivityEvent,
    CompanyMembership,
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
        ("name", "description", "is_bag", "is_card", "product_type", "interest_rate", "report_type_sl", "is_sale_item", "is_active"),
    ),
    # Units are retained as a data dependency but have no standalone screen.
    "units": (MasterUnit, ("name", "symbol", "is_active")),
    "products": (
        MasterProduct,
        (
            "name", "code", "category", "unit", "additional_category", "secondary_unit", "units_per_bag",
            "units_per_mon", "kg_weight", "minimum_price", "alert_quantity",
            "unit_project_name", "empty_bag_product", "insert_card", "insert_bag", "bag_size",
            "purchase_rate", "sales_rate", "purchase_rate_bag", "sales_rate_bag", "is_active",
        ),
    ),
    "suppliers": (MasterSupplier, ("name", "phone", "email", "address", "is_active")),
    "godowns": (MasterGodown, ("number", "name", "address", "incharge", "is_active")),
}
RATE_KINDS = {"sales-rates": "sales_rate", "purchase-rates": "purchase_rate"}
VISIBLE_KINDS = (
    "categories", "products", "sales-rates", "purchase-rates", "godowns", "suppliers",
)
SECTION_ROUTES = {
    "master_data": "products",
    "master_data_categories": "categories",
    "master_data_products": "products",
    "master_data_sales_rates": "sales-rates",
    "master_data_purchase_rates": "purchase-rates",
    "master_data_godowns": "godowns",
    "master_data_suppliers": "suppliers",
}
SECTION_TITLES = {
    "categories": "Category / Item Information",
    "products": "Product / Subitem Information",
    "sales-rates": "Sales Rate Information",
    "purchase-rates": "Purchase Rate Information",
    "godowns": "Godown Information",
    "suppliers": "Supplier Information",
}
SECTION_DESCRIPTIONS = {
    "categories": "Set category type, bag/card rules, interest metadata and report classification.",
    "products": "Register products, bag and unit pricing, conversions, stock alerts and packaging.",
    "sales-rates": "Review and edit sales rates for products in this company.",
    "purchase-rates": "Review and edit purchase rates for products in this company.",
    "godowns": "Register godowns with their number, name, location and incharge.",
    "suppliers": "Maintain company-specific supplier information.",
}
BOOL_FIELDS = {"is_active", "is_bag", "is_card", "is_sale_item", "insert_card", "insert_bag"}
RELATED_FIELDS = {"category", "unit", "empty_bag_product", "additional_category"}


class _FormRejected(Exception):
    def __init__(self, errors, message="Please correct the highlighted fields."):
        self.errors = errors
        self.message = message
        super().__init__(message)


def _access(request, slug, action="view"):
    access = get_company_access(request, slug)
    company = access.company
    if (
        not company.is_active
        or not CompanyModule.objects.filter(
            company=company, module_key=MODULE_KEY, is_active=True,
        ).exists()
        or not access.can_module(MODULE_KEY, action)
    ):
        raise PermissionDenied
    return access


def _kind(kind):
    if kind not in KINDS and kind not in RATE_KINDS:
        raise Http404("Unknown master-data section.")
    return kind


def _model_for(kind):
    return MasterProduct if kind in RATE_KINDS else KINDS[kind][0]


def _form(kind, company, *args, **kwargs):
    if kind in RATE_KINDS:
        model, fields = MasterProduct, (RATE_KINDS[kind],)
    else:
        model, fields = KINDS[kind]
    form_class = type(
        "Company" + model.__name__ + "Form",
        (forms.ModelForm,),
        {"Meta": type("Meta", (), {"model": model, "fields": fields})},
    )
    form = form_class(*args, **kwargs)
    if kind == "products":
        selected = form.instance
        category_id = getattr(selected, "category_id", None)
        additional_category_id = getattr(selected, "additional_category_id", None)
        unit_id = getattr(selected, "unit_id", None)
        empty_bag_id = getattr(selected, "empty_bag_product_id", None)
        form.fields["category"].queryset = MasterCategory.objects.filter(
            company=company,
        ).filter(Q(is_active=True) | Q(pk=category_id))
        form.fields["additional_category"].queryset = MasterCategory.objects.filter(
            company=company,
        ).filter(Q(is_active=True) | Q(pk=additional_category_id))
        form.fields["unit"].queryset = MasterUnit.objects.filter(
            company=company,
        ).filter(Q(is_active=True) | Q(pk=unit_id))
        form.fields["empty_bag_product"].queryset = MasterProduct.objects.filter(
            company=company,
        ).filter(Q(is_active=True) | Q(pk=empty_bag_id))
    return form


def _serialize(obj, kind):
    data = {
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
            data[field] = getattr(obj, field + "_id") or ""
            data[field + "_label"] = related.name if related else ""
        elif field in BOOL_FIELDS:
            data[field] = bool(getattr(obj, field))
        else:
            value = getattr(obj, field)
            data[field] = "" if value is None else str(value)
    if isinstance(obj, MasterProduct):
        data.update({
            "name": obj.name,
            "code": obj.code,
            "category": obj.category_id,
            "category_label": obj.category.name,
            "unit": obj.unit_id,
            "unit_label": obj.unit.name,
        })
        if kind in RATE_KINDS:
            data["rate"] = str(getattr(obj, RATE_KINDS[kind]))
    return data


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
    url_name = getattr(request.resolver_match, "url_name", "master_data")
    section = SECTION_ROUTES.get(url_name, "products")
    if section not in VISIBLE_KINDS:
        section = "products"
    # These are separate server-rendered sections, not an all-products page
    # that relies on JavaScript to select the correct tab later.
    incharges = list(
        CompanyMembership.objects.filter(company=company, is_active=True)
        .select_related("user")
        .order_by("user_id")
    )
    return render(request, "backend/companies/master_data.html", {
        "company": company,
        "server_notice": (
            "Record created successfully."
            if request.GET.get("result") == "created"
            else "Record updated successfully."
            if request.GET.get("result") == "updated"
            else ""
        ),
        "initial_tab": section,
        "section_title": SECTION_TITLES[section],
        "section_description": SECTION_DESCRIPTIONS[section],
        "is_rate_view": section in RATE_KINDS,
        "can_edit_master": access.can_module(MODULE_KEY, "edit"),
        "can_create_master": access.can_module(MODULE_KEY, "create"),
        "can_delete_master": access.can_module(MODULE_KEY, "delete"),
        "category_options": MasterCategory.objects.filter(
            company=company, is_active=True,
        ).order_by("name"),
        "unit_options": MasterUnit.objects.filter(
            company=company, is_active=True,
        ).order_by("name"),
        "empty_bag_options": MasterProduct.objects.filter(
            company=company, is_active=True,
        ).order_by("name"),
        "incharge_options": [
            membership.user.get_username() for membership in incharges
        ],
        "page_heading": SECTION_TITLES[section],
        "page_description": company.name + " | Rice Mill ERP",
        "company_workspace_mode": True,
    })


@login_required
@require_GET
def master_data_list(request, slug, kind):
    access = _access(request, slug)
    kind = _kind(kind)
    model = _model_for(kind)
    queryset = model.objects.filter(company=access.company)
    if model is MasterProduct:
        queryset = queryset.select_related("category", "unit", "empty_bag_product")
    query = request.GET.get("q", "").strip()[:100]
    if query:
        condition = Q(name__icontains=query) | Q(created_by_username__icontains=query)
        if model is MasterProduct:
            condition |= Q(code__icontains=query) | Q(category__name__icontains=query)
        if kind == "godowns":
            condition |= Q(number__icontains=query) | Q(incharge__icontains=query)
        if model is MasterSupplier:
            condition |= Q(phone__icontains=query) | Q(email__icontains=query)
        queryset = queryset.filter(condition)
    status = request.GET.get("status", "all")
    if status in ("active", "inactive"):
        queryset = queryset.filter(is_active=(status == "active"))
    sort = request.GET.get("sort", "name")
    ordering = {
        "name": ("name", "id"),
        "name-desc": ("-name", "-id"),
        "newest": ("-created_at", "-id"),
        "oldest": ("created_at", "id"),
    }.get(sort, ("name", "id"))
    page = Paginator(queryset.order_by(*ordering), 20).get_page(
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


def _new_inline_unit(request, access, form_data):
    if form_data.get("unit") != "__new__":
        return form_data
    if not access.can_module(MODULE_KEY, "create"):
        raise PermissionDenied
    name = form_data.get("new_unit_name", "").strip()
    symbol = form_data.get("new_unit_symbol", "").strip()
    if not name or not symbol:
        raise _FormRejected({"unit": [{"message": "Provide the new unit name and symbol."}]})
    unit = MasterUnit(company=access.company, name=name, symbol=symbol)
    unit.created_by = request.user
    unit.created_by_username = request.user.get_username()
    unit.updated_by = request.user
    unit.updated_by_username = request.user.get_username()
    unit.full_clean()
    unit.save()
    record_company_activity(
        company=access.company, actor=request.user, module_key=MODULE_KEY,
        entity_type="units", record_pk=unit.pk, record_label=unit.name,
        action="create", after=_serialize(unit, "units"),
    )
    data = form_data.copy()
    data["unit"] = str(unit.pk)
    return data


def _browser_form_post(request):
    """Accept direct browser form posts without changing existing JSON APIs."""
    return (
        "text/html" in request.headers.get("Accept", "")
        and request.headers.get("X-Requested-With", "") != "XMLHttpRequest"
    )


def _save_validation_response(request, access, kind, instance, errors, message, status):
    """Render server-side validation when JavaScript was blocked or failed."""
    if not _browser_form_post(request) or kind == "units":
        return JsonResponse({
            "success": False, "message": message, "errors": errors,
        }, status=status)

    # Retain user-entered data without copying user-controlled audit fields.
    # The real saved instance is not modified by this presentation object.
    from types import SimpleNamespace
    preview = {}
    base_keys = set(KINDS.get(kind, (None, ()))[1]) | {
        "id", "pk", "created_at", "created_by_username", "updated_by_username",
        "category", "unit", "name", "code", "number", "incharge",
        "purchase_rate", "sales_rate",
    }
    for key in base_keys:
        preview[key] = getattr(instance, key, None) if instance is not None else None
    for key in (KINDS[kind][1] if kind in KINDS else ()):
        if key not in request.POST:
            continue
        value = request.POST.get(key, "")
        if key in BOOL_FIELDS:
            preview[key] = value.lower() in ("1", "true", "yes", "on")
        elif key in RELATED_FIELDS:
            try:
                preview[key + "_id"] = int(value)
            except (ValueError, TypeError):
                preview[key + "_id"] = None
        else:
            preview[key] = value
    if instance is not None:
        preview["pk"] = instance.pk
        preview["id"] = instance.pk
    context = _edit_context(access, kind, instance)
    context["record"] = SimpleNamespace(**preview)
    context["form_error_message"] = message
    context["form_error_fields"] = {
        field: [
            item.get("message", str(item)) if isinstance(item, dict) else str(item)
            for item in (values if isinstance(values, (list, tuple)) else [values])
        ]
        for field, values in (errors or {}).items()
    }
    return render(
        request, "backend/companies/master_data_form.html", context, status=status,
    )


@login_required
@require_POST
def master_data_save(request, slug, kind):
    kind = _kind(kind)
    record_id = request.POST.get("id", "").strip()
    if record_id and not record_id.isdecimal():
        return JsonResponse({
            "success": False, "message": "Invalid record identifier.",
        }, status=400)
    if kind in RATE_KINDS and not record_id:
        return JsonResponse({
            "success": False, "message": "Choose an existing product to update its rate.",
        }, status=400)
    action = "update" if record_id else "create"
    access = _access(request, slug, "edit" if record_id else "create")
    model = _model_for(kind)

    instance = None
    try:
        with transaction.atomic():
            instance = (
                get_object_or_404(
                    model.objects.select_for_update(),
                    pk=record_id, company=access.company,
                ) if record_id else None
            )
            before = _serialize(instance, kind) if instance else None
            data = request.POST
            if kind == "products":
                # A Short Name / ID is optional in the registration form, but
                # existing purchases and stock movements rely on a stable,
                # unique product code. Generate one only when a new record
                # omits it; never overwrite an existing code on an edit.
                data = data.copy()
                if not str(data.get("code", "")).strip():
                    data["code"] = (
                        instance.code if instance is not None and instance.code
                        else "PRD-" + uuid4().hex.upper()
                    )

                # The legacy additional-category field remains in the model
                # and older JSON API. It is no longer displayed in the new UI.
                # If absent from a submitted form, preserve any existing value
                # instead of silently deleting an older record's association.
                if instance is not None and "additional_category" not in data:
                    data["additional_category"] = str(instance.additional_category_id or "")

                # On initial registration, rates are configured later in their
                # dedicated pages. Keep old prices intact when editing.
                if not record_id:
                    for field, default in (
                        ("purchase_rate", "0.00"), ("sales_rate", "0.00"),
                        ("purchase_rate_bag", "0.00"), ("sales_rate_bag", "0.00"),
                        ("units_per_bag", "1"), ("units_per_mon", "40"),
                    ):
                        if not str(data.get(field, "")).strip():
                            data[field] = default
                else:
                    # The normal Product edit form or older API clients may
                    # omit rates. A ModelForm otherwise treats missing required
                    # rates as blank and rejects the update (or clears optional
                    # bag rates). Only explicitly submitted rates may change.
                    # The Sales/Purchase Rate screens still edit their single
                    # respective rate through RATE_KINDS above.
                    for field in (
                        "purchase_rate", "sales_rate",
                        "purchase_rate_bag", "sales_rate_bag",
                    ):
                        if field not in data:
                            current_value = getattr(instance, field)
                            data[field] = "" if current_value is None else str(current_value)
                data = _new_inline_unit(request, access, data)
            form = _form(kind, access.company, data, instance=instance)
            if not form.is_valid():
                raise _FormRejected(form.errors.get_json_data())

            item = form.save(commit=False)
            item.company = access.company
            username = request.user.get_username()
            if instance is None:
                item.created_by = request.user
                item.created_by_username = username
            item.updated_by = request.user
            item.updated_by_username = username
            item.full_clean()
            item.save()
            after = _serialize(item, kind)
            record_company_activity(
                company=access.company, actor=request.user,
                module_key=MODULE_KEY, entity_type=kind,
                record_pk=item.pk,
                record_label=getattr(item, "name", str(item.pk)),
                action=action, before=before, after=after,
            )
    except _FormRejected as exc:
        return _save_validation_response(
            request, access, kind, instance, exc.errors, exc.message, 400,
        )
    except ValidationError as exc:
        return _save_validation_response(
            request, access, kind, instance,
            exc.message_dict if hasattr(exc, "message_dict") else {"__all__": exc.messages},
            "Please review the entered values.", 400,
        )
    except IntegrityError:
        return _save_validation_response(
            request, access, kind, instance, {},
            "A record with the same identifying information already exists.", 409,
        )
    if _browser_form_post(request) and kind != "units":
        from django.urls import reverse
        target = reverse(_list_route_name(kind), kwargs={"slug": access.company.slug})
        return HttpResponseRedirect(target + ("?result=updated" if record_id else "?result=created"))
    return JsonResponse({
        "success": True,
        "item": after,
        "message": "Record updated successfully." if record_id else "Record created successfully.",
    })


@login_required
@require_POST
def master_data_delete(request, slug, kind, item_id):
    kind = _kind(kind)
    if kind in RATE_KINDS:
        return JsonResponse({
            "success": False, "message": "Rates belong to products and cannot be deleted here.",
        }, status=405)
    access = _access(request, slug, "delete")
    try:
        with transaction.atomic():
            item = get_object_or_404(
                KINDS[kind][0].objects.select_for_update(),
                company=access.company, pk=item_id,
            )
            before = _serialize(item, kind)
            record_name = item.name
            item.delete()
            record_company_activity(
                company=access.company, actor=request.user,
                module_key=MODULE_KEY, entity_type=kind,
                record_pk=item_id, record_label=record_name,
                action="delete", before=before,
            )
    except (IntegrityError, ProtectedError, RestrictedError):
        return JsonResponse({
            "success": False,
            "message": "This record is in use and cannot be deleted.",
        }, status=409)
    return JsonResponse({"success": True, "message": "Record deleted successfully."})


@login_required
@require_GET
def master_data_activity(request, slug):
    access = _access(request, slug)
    kind = request.GET.get("kind", "").strip()
    queryset = CompanyActivityEvent.objects.filter(
        company=access.company, module_key=MODULE_KEY,
    )
    if kind == "products":
        # A unit created inline with a product belongs in this page's history.
        queryset = queryset.filter(entity_type__in=("products", "units"))
    elif kind in KINDS or kind in RATE_KINDS:
        queryset = queryset.filter(entity_type=kind)
    elif kind:
        raise Http404("Unknown master-data section.")
    page = Paginator(queryset.order_by("-created_at", "-id"), 15).get_page(
        request.GET.get("page", "1")
    )
    return JsonResponse({
        "success": True,
        "items": [{
            "id": event.pk,
            "action": event.action,
            "entity_type": event.entity_type,
            "record_id": event.record_pk,
            "record_label": event.record_label,
            "username": event.actor_username,
            "date": event.created_at.isoformat(),
            "changed_fields": list(event.changed_fields.keys()),
        } for event in page.object_list],
        "count": page.paginator.count,
        "has_more": page.has_next(),
        "next_page": page.next_page_number() if page.has_next() else None,
    })


def _visible_kind(kind):
    if kind not in VISIBLE_KINDS:
        raise Http404("Unknown Master Data section.")
    return kind


def _list_route_name(kind):
    route_by_kind = {
        "categories": "master_data_categories",
        "products": "master_data_products",
        "sales-rates": "master_data_sales_rates",
        "purchase-rates": "master_data_purchase_rates",
        "godowns": "master_data_godowns",
        "suppliers": "master_data_suppliers",
    }
    return "companies:" + route_by_kind[kind]


def _edit_context(access, kind, record=None):
    from django.urls import reverse
    company = access.company
    if kind in RATE_KINDS and record is None:
        raise Http404("Rates can only be edited on an existing product.")
    model_form = _form(kind, company, instance=record) if record is not None else _form(kind, company)
    return {
        "company": company,
        "initial_tab": kind,
        "section_title": SECTION_TITLES[kind],
        "section_description": SECTION_DESCRIPTIONS[kind],
        "is_rate_view": kind in RATE_KINDS,
        "record": record,
        "edit_form": model_form,
        "record_id": record.pk if record else None,
        "is_editing": bool(record),
        "list_url": reverse(_list_route_name(kind), kwargs={"slug": company.slug}),
        "can_create_master": access.can_module(MODULE_KEY, "create"),
        "can_edit_master": access.can_module(MODULE_KEY, "edit"),
        "category_options": model_form.fields["category"].queryset if kind == "products" else (),
        "additional_category_options": model_form.fields["additional_category"].queryset if kind == "products" else (),
        "unit_options": model_form.fields["unit"].queryset if kind == "products" else (),
        "empty_bag_options": model_form.fields["empty_bag_product"].queryset if kind == "products" else (),
        "incharge_options": [
            membership.user.get_username()
            for membership in CompanyMembership.objects.filter(
                company=company, is_active=True,
            ).select_related("user").order_by("user_id")
        ] if kind == "godowns" else (),
        "page_heading": ("Edit " if record else "New ") + SECTION_TITLES[kind],
        "page_description": company.name + " | Rice Mill ERP",
        "company_workspace_mode": True,
    }


@login_required
@require_GET
def master_data_create(request, slug, kind):
    kind = _visible_kind(kind)
    if kind in RATE_KINDS:
        raise Http404("Add products from Product / Subitem registration.")
    access = _access(request, slug, "create")
    return render(request, "backend/companies/master_data_form.html", _edit_context(access, kind))


@login_required
@require_GET
def master_data_edit(request, slug, kind, item_id):
    kind = _visible_kind(kind)
    access = _access(request, slug, "edit")
    model = _model_for(kind)
    record = get_object_or_404(model.objects.filter(company=access.company), pk=item_id)
    return render(request, "backend/companies/master_data_form.html", _edit_context(access, kind, record))


@login_required
@require_GET
def master_data_suggestions(request, slug, kind):
    kind = _visible_kind(kind)
    access = _access(request, slug)
    model = _model_for(kind)
    query = (request.GET.get("q", "") or "").strip()[:100]
    if len(query) < 2:
        return JsonResponse({"success": True, "suggestions": []})

    entries = model.objects.filter(company=access.company)
    filters = Q(name__icontains=query)
    if model is MasterProduct:
        filters |= Q(code__icontains=query) | Q(category__name__icontains=query)
        entries = entries.select_related("category", "unit")
    elif model is MasterGodown:
        filters |= Q(number__icontains=query) | Q(incharge__icontains=query)
    elif model is MasterSupplier:
        filters |= Q(phone__icontains=query) | Q(email__icontains=query)
    entries = entries.filter(filters).order_by("name", "id")[:8]

    suggestions = []
    for item in entries:
        subtitle = ""
        if model is MasterProduct:
            subtitle = "{} · {}".format(item.code, item.category.name)
        elif model is MasterGodown:
            subtitle = item.number
        elif model is MasterSupplier:
            subtitle = item.phone or item.email or "Supplier"
        else:
            subtitle = "Category / Item"
        suggestions.append({
            "id": item.pk,
            "label": item.name,
            "subtitle": subtitle,
            "query": item.name,
        })
    return JsonResponse({"success": True, "suggestions": suggestions})
