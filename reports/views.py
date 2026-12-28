from functools import wraps

from django.apps import apps
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render, redirect
from django.urls import reverse
from django.views.decorators.http import require_GET
from django.views.decorators.cache import never_cache

from companies.company_access import get_company_access
from companies.models import CompanyModule

from .catalog import REPORTS, BY_KEY, GROUPS
from .datasets import DATASETS
from .forms import ReportFilters, filter_schema, LOOKUPS
from .services import page, columns, export_rows, display
from .exports import excel, pdf


# ============================================================
# REPORT ACCESS CONTROL
# ============================================================

def report_access(view):
    """Same active company/module permission contract as existing transactions."""

    @wraps(view)
    @login_required
    @require_GET
    @never_cache
    def wrapped(request, slug, *args, **kwargs):

        access = get_company_access(request, slug)

        if (
            not access.company.is_active
            or not access.can_module("reports", "view")
        ):
            raise PermissionDenied

        if not CompanyModule.objects.filter(
            company=access.company,
            module_key="reports",
            is_active=True,
        ).exists():
            raise Http404(
                "Reports is not enabled for this company."
            )

        request.company_access = access
        request.workspace_company = access.company

        from mill.access import mill_is_open
        if mill_is_open(access.company, access):   # the mill company has its own reports
            return redirect("companies:mill_reports", slug=slug)

        return view(request, slug, *args, **kwargs)

    return wrapped


# ============================================================
# SHARED REPORT CONTEXT
# ============================================================

def report_context(request):

    company = request.workspace_company

    return {
        "company": company,

        "groups": [
            {
                "name": group,
                "reports": [
                    report
                    for report in REPORTS
                    if report.group == group
                ],
            }
            for group in GROUPS
        ],

        "reports_count": len(REPORTS),

        "available_count": sum(
            report.available
            for report in REPORTS
        ),

        **request.company_access.template_flags(),
    }


# ============================================================
# SELECT REPORT AND FORMAT
# ============================================================

def select_report(key, variant):

    report = BY_KEY.get(key)

    if report is None:
        raise Http404("Unknown report.")

    try:
        chosen = report.selected(variant)

    except KeyError:
        raise Http404("Unknown report format.")

    return report, chosen, DATASETS.get(chosen.dataset)


# ============================================================
# REPORTS HOME — REDIRECT TO FIRST REPORT
# ============================================================
# Reports are now accessible from the expandable sidebar.
# The previous Reports workspace dashboard is no longer used
# as the default landing page.
# ============================================================

@report_access
def home(request, slug):

    if not REPORTS:
        raise Http404("No reports are configured.")

    first_report = REPORTS[0]

    return redirect(
        "companies:reports_detail",
        slug=slug,
        key=first_report.key,
    )


# ============================================================
# INDIVIDUAL REPORT PAGE
# ============================================================

@report_access
def report_detail(request, slug, key):

    variant = request.GET.get("variant", "default")

    report, chosen, dataset = select_report(
        key,
        variant,
    )

    ctx = report_context(request)

    ctx.update(
        report=report,
        chosen=chosen,
        variant=variant,

        dataset_available=bool(dataset),

        variants=[
            (
                "default",
                report.title,
                report.available,
            )
        ] + [
            (
                k,
                v.label,
                bool(v.dataset),
            )
            for k, v in report.variants.items()
        ],

        schema=(
            filter_schema(dataset)
            if dataset
            else []
        ),

        column_names=(
            columns(dataset)
            if dataset
            else []
        ),
    )

    return render(
        request,
        "reports/detail.html",
        ctx,
    )


# ============================================================
# JSON ERROR RESPONSE
# ============================================================

def invalid(message, status=400):

    return JsonResponse(
        {
            "error": message,
        },
        status=status,
    )


# ============================================================
# REPORT FILTER VALIDATION
# ============================================================

def validated(request, dataset):

    form = ReportFilters(
        dataset,
        request.GET,
    )

    unknown = (
        set(request.GET)
        - form.allowed_keys
        - {"variant", "cursor"}
    )

    if unknown:
        raise ValidationError(
            "Unsupported report filter: "
            + ", ".join(sorted(unknown))
        )

    if not form.is_valid():
        raise ValidationError(
            "; ".join(
                f'{k}: {", ".join(v)}'
                for k, v in form.errors.items()
            )
        )

    values = form.cleaned_data

    # Prevent foreign company IDs from being used in filters.

    for k, (model, _, __) in LOOKUPS.items():

        if values.get(k) and not apps.get_model(
            model
        ).objects.filter(
            company=request.workspace_company,
            pk=values[k],
        ).exists():

            raise ValidationError(
                f"Invalid {k} for this company."
            )

    return values


# ============================================================
# REPORT DATA — INFINITE SCROLL
# ============================================================

@report_access
def report_data(request, slug, key):

    variant = request.GET.get(
        "variant",
        "default",
    )

    report, chosen, dataset = select_report(
        key,
        variant,
    )

    if dataset is None:
        return invalid(
            chosen.note,
            422,
        )

    try:

        values = validated(
            request,
            dataset,
        )

        payload = page(
            dataset,
            request.workspace_company,
            values,
            key,
            variant,
            request.GET.get("cursor", ""),
        )

    except ValidationError as exc:

        return invalid(
            " ".join(exc.messages)
        )

    return JsonResponse(payload)


# ============================================================
# REPORT FILTER LOOKUPS
# ============================================================

@report_access
def lookup(request, slug, field):

    if field not in LOOKUPS:
        raise Http404

    model, name, code = LOOKUPS[field]

    q = request.GET.get(
        "q",
        "",
    ).strip()[:120]

    qs = apps.get_model(model).objects.filter(
        company=request.workspace_company,
    )

    if q:

        query = Q(
            **{
                name + "__icontains": q,
            }
        )

        if code:

            query |= Q(
                **{
                    code + "__icontains": q,
                }
            )

        qs = qs.filter(query)

    fields = ["pk", name] + (
        [code] if code else []
    )

    rows = [
        {
            "id": row["pk"],

            "label": (
                f"{row[name]} ({row[code]})"
                if code and row[code]
                else row[name]
            ),
        }
        for row in qs.order_by(
            name,
            "pk",
        ).values(*fields)[:30]
    ]

    return JsonResponse(
        {
            "items": rows,
        }
    )


# ============================================================
# REPORT EXPORT — EXCEL / PDF
# ============================================================

@report_access
def report_export(request, slug, key, format):

    if format not in ("xlsx", "pdf"):
        raise Http404

    variant = request.GET.get(
        "variant",
        "default",
    )

    report, chosen, dataset = select_report(
        key,
        variant,
    )

    if dataset is None:
        return invalid(
            chosen.note,
            422,
        )

    try:

        values = validated(
            request,
            dataset,
        )

        rows = export_rows(
            dataset,
            request.workspace_company,
            values,
        )

        labels = []

        for k, v in values.items():

            if v in ("", None):
                continue

            if k in LOOKUPS:

                model, name, _ = LOOKUPS[k]

                v = (
                    apps.get_model(model)
                    .objects.filter(
                        company=request.workspace_company,
                        pk=v,
                    )
                    .values_list(
                        name,
                        flat=True,
                    )
                    .first()
                    or v
                )

            labels.append(
                f'{k.replace("_", " ").title()}: {display(v)}'
            )

        filters = (
            " | ".join(labels)
            or "All available records"
        )

        generator = (
            excel
            if format == "xlsx"
            else pdf
        )

        content = generator(
            request.workspace_company,
            chosen.label,
            chosen.note,
            columns(dataset),
            rows,
            filters,
        )

    except ValidationError as exc:

        return invalid(
            " ".join(exc.messages)
        )

    response = HttpResponse(
        content,

        content_type=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            if format == "xlsx"
            else "application/pdf"
        ),
    )

    response["Content-Disposition"] = (
        f'attachment; filename="{key}-{variant}.{format}"'
    )

    response["X-Content-Type-Options"] = "nosniff"

    return response