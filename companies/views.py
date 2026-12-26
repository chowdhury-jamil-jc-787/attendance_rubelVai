from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import EmptyPage, Paginator
from django.db import IntegrityError, transaction
from django.db.models import Count, Max, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import CompanyForm, CompanyModuleForm
from .company_access import company_permission_required, ensure_company_roles
from .models import Company, CompanyModule
from .module_registry import company_module_navigation
from mill.access import mill_is_open


COMPANIES_PER_PAGE = 15
COMPANY_SUGGESTION_LIMIT = 8
COMPANY_WORKSPACE_MODULES_PER_PAGE = 9


# ============================================================
# ACCESS
# ============================================================

def superuser_required(view_func):
    @wraps(view_func)
    @login_required
    def wrapper(
        request,
        *args,
        **kwargs,
    ):
        if not request.user.is_superuser:
            raise PermissionDenied

        return view_func(
            request,
            *args,
            **kwargs,
        )

    return wrapper


# ============================================================
# WORKSPACE SHELL NAVIGATION
# ============================================================

def _full_navigation_on_htmx(request):
    """A company workspace replaces the whole sidebar/topbar shell.

    The legacy master layout uses content-only HTMX swaps; switching between
    legacy and company shells must instead trigger a full page navigation.
    Normal browser and JSON responses are not changed.
    """
    if (
        request.method == "GET"
        and request.headers.get("HX-Request", "").lower() == "true"
    ):
        response = HttpResponse()
        response["HX-Redirect"] = request.get_full_path()
        return response

    return None


# ============================================================
# QUERY HELPERS
# ============================================================

def _clean_company_filters(request):
    search = str(
        request.GET.get(
            "q",
            "",
        )
        or ""
    ).strip()

    status = str(
        request.GET.get(
            "status",
            "all",
        )
        or "all"
    ).strip().lower()

    if status not in {
        "all",
        "active",
        "inactive",
    }:
        status = "all"

    return search, status


def _company_queryset(
    search="",
    status="all",
):
    queryset = (
        Company.objects
        .annotate(
            module_count=Count(
                "modules",
                filter=Q(
                    modules__is_active=True,
                ),
                distinct=True,
            )
        )
    )

    if search:
        queryset = queryset.filter(
            Q(
                name__icontains=search,
            )
            | Q(
                code__icontains=search,
            )
            | Q(
                email__icontains=search,
            )
            | Q(
                phone__icontains=search,
            )
            | Q(
                website__icontains=search,
            )
        )

    if status == "active":
        queryset = queryset.filter(
            is_active=True,
        )

    elif status == "inactive":
        queryset = queryset.filter(
            is_active=False,
        )

    return queryset.order_by(
        "name",
        "id",
    )


def _safe_company_logo_url(company):
    if not company.logo:
        return ""

    try:
        return company.logo.url

    except Exception:
        return ""


def _serialize_company(company):
    return {
        "id": company.id,

        "name": company.name,

        "code": company.code,

        "slug": company.slug,

        "logo_url": (
            _safe_company_logo_url(
                company
            )
        ),

        "email": (
            company.email
            or ""
        ),

        "phone": (
            company.phone
            or ""
        ),

        "website": (
            company.website
            or ""
        ),

        "address": (
            company.address
            or ""
        ),

        "description": (
            company.description
            or ""
        ),

        "is_active": (
            company.is_active
        ),

        "module_count": (
            getattr(
                company,
                "module_count",
                0,
            )
            or 0
        ),

        "detail_url": reverse(
            "companies:detail",
            kwargs={
                "slug": company.slug,
            },
        ),

        "edit_url": reverse(
            "companies:update",
            kwargs={
                "slug": company.slug,
            },
        ),

        "toggle_url": reverse(
            "companies:toggle_status",
            kwargs={
                "slug": company.slug,
            },
        ),
    }


# ============================================================
# COMPANY LIST PAGE
# ============================================================

@superuser_required
def company_list(request):
    full_navigation = _full_navigation_on_htmx(request)
    if full_navigation is not None:
        return full_navigation

    search, status = (
        _clean_company_filters(
            request
        )
    )

    total_companies = (
        Company.objects.count()
    )

    active_companies = (
        Company.objects
        .filter(
            is_active=True,
        )
        .count()
    )

    inactive_companies = (
        Company.objects
        .filter(
            is_active=False,
        )
        .count()
    )

    return render(
        request,
        (
            "backend/companies/"
            "company_list.html"
        ),
        {
            "page_heading": (
                "Companies"
            ),

            "page_description": (
                "Manage independent "
                "company workspaces."
            ),

            "search": search,

            "status": status,

            "total_companies": (
                total_companies
            ),

            "active_companies": (
                active_companies
            ),

            "inactive_companies": (
                inactive_companies
            ),
        },
    )


# ============================================================
# COMPANY LIST DATA
#
# Used by:
# - initial table load
# - live search
# - live suggestions
# - status filtering
# - infinite scrolling
# ============================================================

@superuser_required
def company_list_data(request):
    search, status = (
        _clean_company_filters(
            request
        )
    )

    try:
        page_number = int(
            request.GET.get(
                "page",
                1,
            )
        )

    except (
        TypeError,
        ValueError,
    ):
        page_number = 1

    page_number = max(
        1,
        page_number,
    )

    include_suggestions = (
        str(
            request.GET.get(
                "suggestions",
                "0",
            )
        )
        == "1"
    )

    queryset = _company_queryset(
        search=search,
        status=status,
    )

    filtered_count = (
        queryset.count()
    )

    paginator = Paginator(
        queryset,
        COMPANIES_PER_PAGE,
    )

    companies = []
    has_more = False
    next_page = None

    if (
        paginator.count > 0
        and page_number
        <= paginator.num_pages
    ):
        try:
            page_obj = paginator.page(
                page_number
            )

        except EmptyPage:
            page_obj = None

        if page_obj is not None:
            companies = [
                _serialize_company(
                    company
                )
                for company
                in page_obj.object_list
            ]

            has_more = (
                page_obj.has_next()
            )

            if has_more:
                next_page = (
                    page_obj
                    .next_page_number()
                )

    suggestions = []

    if (
        include_suggestions
        and search
    ):
        suggestion_queryset = (
            queryset[
                :COMPANY_SUGGESTION_LIMIT
            ]
        )

        suggestions = [
            {
                "id": company.id,

                "name": company.name,

                "code": company.code,

                "logo_url": (
                    _safe_company_logo_url(
                        company
                    )
                ),

                "is_active": (
                    company.is_active
                ),

                "detail_url": reverse(
                    "companies:detail",
                    kwargs={
                        "slug": (
                            company.slug
                        ),
                    },
                ),
            }
            for company
            in suggestion_queryset
        ]

    return JsonResponse(
        {
            "success": True,

            "companies": companies,

            "suggestions": suggestions,

            "filtered_count": (
                filtered_count
            ),

            "page": page_number,

            "has_more": has_more,

            "next_page": next_page,
        }
    )


# ============================================================
# CREATE
# ============================================================

@superuser_required
def company_create(request):
    if request.method == "POST":
        form = CompanyForm(
            request.POST,
            request.FILES,
        )

        if form.is_valid():
            company = form.save(
                commit=False
            )

            company.created_by = (
                request.user
            )

            with transaction.atomic():
                company.save()
                ensure_company_roles(company)

            messages.success(
                request,
                (
                    f"{company.name} "
                    "was created successfully."
                ),
            )

            return redirect(
                "companies:detail",
                slug=company.slug,
            )

        messages.error(
            request,
            (
                "Please correct the "
                "highlighted fields."
            ),
        )

    else:
        form = CompanyForm()

    return render(
        request,
        (
            "backend/companies/"
            "company_form.html"
        ),
        {
            "page_heading": (
                "Add Company"
            ),

            "page_description": (
                "Create a new independent "
                "company workspace."
            ),

            "form": form,

            "company": None,

            "is_edit": False,
        },
    )


# ============================================================
# UPDATE
# ============================================================

@superuser_required
def company_update(
    request,
    slug,
):
    company = get_object_or_404(
        Company,
        slug=slug,
    )

    if request.method == "POST":
        form = CompanyForm(
            request.POST,
            request.FILES,
            instance=company,
        )

        if form.is_valid():
            company = form.save()

            messages.success(
                request,
                (
                    f"{company.name} "
                    "was updated successfully."
                ),
            )

            return redirect(
                "companies:detail",
                slug=company.slug,
            )

        messages.error(
            request,
            (
                "Please correct the "
                "highlighted fields."
            ),
        )

    else:
        form = CompanyForm(
            instance=company,
        )

    return render(
        request,
        (
            "backend/companies/"
            "company_form.html"
        ),
        {
            "page_heading": (
                "Edit Company"
            ),

            "page_description": (
                f"Update {company.name} "
                "company information."
            ),

            "form": form,

            "company": company,

            "is_edit": True,
        },
    )


# ============================================================
# DETAIL / COMPANY WORKSPACE
# ============================================================

@company_permission_required("workspace.view")
def company_detail(request, slug):
    full_navigation = _full_navigation_on_htmx(request)
    if full_navigation is not None:
        return full_navigation

    access = request.company_access
    company = access.company

    # A company with a ready Rice Mill opens on its simple dashboard.
    # The old page stays available from Settings > Company page.
    if not request.GET.get("manage") and mill_is_open(company, access):
        return redirect("companies:mill_home", company.slug)

    # Active, actually configured modules are the only ones shown in
    # navigation. A module row alone does not mean its ERP screens exist.
    modules = list(
        company.modules.filter(is_active=True).order_by(
            "sort_order", "module_name", "id"
        )
    )
    modules = [m for m in modules if access.can_module(m.module_key)]
    configured_module_count = company.modules.count() if access.is_platform_admin else len(modules)
    module_navigation = company_module_navigation(company, modules)

    return render(
        request,
        "backend/companies/company_detail.html",
        {
            "page_heading": company.name,
            "page_description": "Company workspace",
            "company": company,
            "modules": modules,
            "module_navigation": module_navigation,
            "module_count": len(modules),
            "configured_module_count": configured_module_count,
            "inactive_module_count": max(0, configured_module_count - len(modules)),
            "company_workspace_mode": True,
            **access.template_flags(),
        },
    )


# ============================================================
# WORKSPACE APPLICATIONS DATA (INFINITE SCROLL)
# ============================================================

@company_permission_required("workspace.view")
def company_modules_data(request, slug):
    access = request.company_access
    company = access.company
    search = str(request.GET.get("q", "") or "").strip()[:120]

    try:
        page_number = max(1, int(request.GET.get("page", 1)))
    except (TypeError, ValueError):
        page_number = 1

    modules = company.modules.filter(is_active=True)
    if not access.is_platform_admin:
        keys = access.allowed_module_keys(
            modules.values_list("module_key", flat=True)
        )
        modules = modules.filter(module_key__in=keys)
    if search:
        modules = modules.filter(
            Q(module_name__icontains=search)
            | Q(module_key__icontains=search)
            | Q(description__icontains=search)
        )

    modules = modules.order_by("sort_order", "module_name", "id")
    paginator = Paginator(modules, COMPANY_WORKSPACE_MODULES_PER_PAGE)

    result = []
    has_more = False
    next_page = None

    if paginator.count and page_number <= paginator.num_pages:
        page_obj = paginator.page(page_number)
        result = [
            {
                "id": module.id,
                "module_key": module.module_key,
                "module_name": module.module_name,
                "description": module.description,
                "icon_name": module.icon_name,
                "sort_order": module.sort_order,
                "is_active": module.is_active,
                "is_implemented": False,
            }
            for module in page_obj.object_list
        ]
        has_more = page_obj.has_next()
        if has_more:
            next_page = page_obj.next_page_number()

    return JsonResponse(
        {
            "success": True,
            "modules": result,
            "filtered_count": paginator.count,
            "page": page_number,
            "has_more": has_more,
            "next_page": next_page,
        }
    )


# ============================================================
# ACTIVATE / DEACTIVATE
# ============================================================

@require_POST
@superuser_required
def company_toggle_status(
    request,
    slug,
):
    company = get_object_or_404(
        Company,
        slug=slug,
    )

    company.is_active = (
        not company.is_active
    )

    company.save(
        update_fields=[
            "is_active",
            "updated_at",
        ]
    )

    state = (
        "activated"
        if company.is_active
        else "deactivated"
    )

    is_ajax = (
        request.headers.get(
            "X-Requested-With"
        )
        == "XMLHttpRequest"
    )

    if is_ajax:
        return JsonResponse(
            {
                "success": True,

                "message": (
                    f"{company.name} "
                    f"was {state} successfully."
                ),

                "is_active": (
                    company.is_active
                ),
            }
        )

    messages.success(
        request,
        (
            f"{company.name} "
            f"was {state} successfully."
        ),
    )

    next_url = str(
        request.POST.get(
            "next",
            "",
        )
        or ""
    ).strip()

    if next_url.startswith("/"):
        return redirect(
            next_url
        )

    return redirect(
        "companies:list"
    )

# ============================================================
# C04-B: COMPANY MODULE MANAGEMENT
# Every read and write is scoped to the company in the URL.
# No legacy Management System tables or response contracts change.
# ============================================================

COMPANY_MANAGE_MODULES_PER_PAGE = 12


def _company_module_counts(company):
    counts = company.modules.aggregate(
        total=Count("id"),
        active=Count("id", filter=Q(is_active=True)),
    )
    total = counts["total"] or 0
    active = counts["active"] or 0
    return {
        "total": total,
        "active": active,
        "inactive": total - active,
    }


def _company_sidebar_modules(company, access=None):
    modules = company.modules.filter(is_active=True).order_by(
        "sort_order", "module_name", "id"
    )
    if access is not None and not access.is_platform_admin:
        keys = access.allowed_module_keys(
            modules.values_list("module_key", flat=True)
        )
        modules = modules.filter(module_key__in=keys)
    return list(modules.values("id", "module_name"))


def _managed_module_json(module, slug, *, first=False, last=False):
    return {
        "id": module.pk,
        "module_key": module.module_key,
        "module_name": module.module_name,
        "description": module.description or "",
        "icon_name": module.icon_name or "",
        "sort_order": module.sort_order,
        "is_active": module.is_active,
        "is_implemented": False,
        "is_first": first,
        "is_last": last,
        "updated_at": module.updated_at.date().isoformat(),
        "edit_url": reverse(
            "companies:module_update",
            kwargs={"slug": slug, "module_id": module.pk},
        ),
        "toggle_url": reverse(
            "companies:module_toggle",
            kwargs={"slug": slug, "module_id": module.pk},
        ),
        "move_url": reverse(
            "companies:module_move",
            kwargs={"slug": slug, "module_id": module.pk},
        ),
    }


def _module_form_errors(form):
    return {
        field: [str(message) for message in messages]
        for field, messages in form.errors.items()
    }


def _module_form_error_response(form):
    return JsonResponse(
        {
            "success": False,
            "message": "Please correct the application details.",
            "errors": _module_form_errors(form),
        },
        status=400,
    )


@company_permission_required("modules.manage")
def company_module_manage(request, slug):
    full_navigation = _full_navigation_on_htmx(request)
    if full_navigation is not None:
        return full_navigation

    company = get_object_or_404(Company, slug=slug)
    modules = list(
        company.modules.filter(is_active=True).order_by(
            "sort_order", "module_name", "id"
        )
    )
    counts = _company_module_counts(company)
    visible_modules = [
        module for module in modules
        if request.company_access.can_module(module.module_key)
    ]

    return render(
        request,
        "backend/companies/company_modules.html",
        {
            "page_heading": "Manage Applications",
            "page_description": f"Configure apps for {company.name}",
            "company": company,
            "company_workspace_mode": True,
            "modules": modules,
            "module_navigation": company_module_navigation(company, visible_modules),
            "module_count": counts["active"],
            "configured_module_count": counts["total"],
            "inactive_module_count": counts["inactive"],
            **request.company_access.template_flags(),
        },
    )


@company_permission_required("modules.manage")
def company_module_manage_data(request, slug):
    company = get_object_or_404(Company, slug=slug)
    query = str(request.GET.get("q", "") or "").strip()[:120]
    status_filter = str(request.GET.get("status", "all") or "all").lower()
    if status_filter not in {"all", "active", "inactive"}:
        status_filter = "all"

    try:
        page_number = max(1, int(request.GET.get("page", 1)))
    except (TypeError, ValueError):
        page_number = 1

    modules = company.modules.all()
    if query:
        modules = modules.filter(
            Q(module_name__icontains=query)
            | Q(module_key__icontains=query)
            | Q(description__icontains=query)
        )
    if status_filter == "active":
        modules = modules.filter(is_active=True)
    elif status_filter == "inactive":
        modules = modules.filter(is_active=False)

    modules = modules.order_by("sort_order", "module_name", "id")
    paginator = Paginator(modules, COMPANY_MANAGE_MODULES_PER_PAGE)
    has_more = False
    next_page = None
    items = []

    if paginator.count and page_number <= paginator.num_pages:
        page_obj = paginator.page(page_number)
        modules_on_page = list(page_obj.object_list)
        has_more = page_obj.has_next()
        if has_more:
            next_page = page_obj.next_page_number()

        unfiltered = not query and status_filter == "all"
        items = [
            _managed_module_json(
                module,
                company.slug,
                first=unfiltered and page_number == 1 and index == 0,
                last=(
                    unfiltered and not has_more
                    and index == len(modules_on_page) - 1
                ),
            )
            for index, module in enumerate(modules_on_page)
        ]

    counts = _company_module_counts(company)
    return JsonResponse(
        {
            "success": True,
            "modules": items,
            "filtered_count": paginator.count,
            "counts": counts,
            "page": page_number,
            "has_more": has_more,
            "next_page": next_page,
        }
    )


@require_POST
@company_permission_required("modules.manage")
def company_module_create(request, slug):
    company = get_object_or_404(Company, slug=slug)
    form = CompanyModuleForm(request.POST, company=company)
    if not form.is_valid():
        return _module_form_error_response(form)

    try:
        with transaction.atomic():
            Company.objects.select_for_update().get(pk=company.pk)
            next_position = (
                company.modules.aggregate(order=Max("sort_order"))["order"]
                or 0
            ) + 10
            module = form.save(commit=False)
            module.company = company
            module.sort_order = next_position
            module.save()
    except IntegrityError:
        return JsonResponse(
            {
                "success": False,
                "message": "This company already has an application with that key.",
                "errors": {"module_key": ["Application key must be unique."]},
            },
            status=409,
        )

    return JsonResponse(
        {
            "success": True,
            "message": f"{module.module_name} added to {company.name}.",
            "module": _managed_module_json(module, company.slug),
            "navigation_modules": _company_sidebar_modules(company, request.company_access),
        },
        status=201,
    )


@require_POST
@company_permission_required("modules.manage")
def company_module_update(request, slug, module_id):
    company = get_object_or_404(Company, slug=slug)
    module = get_object_or_404(
        CompanyModule, pk=module_id, company=company
    )
    form = CompanyModuleForm(
        request.POST, instance=module, company=company
    )
    if not form.is_valid():
        return _module_form_error_response(form)

    try:
        with transaction.atomic():
            module = form.save()
    except IntegrityError:
        return JsonResponse(
            {
                "success": False,
                "message": "This company already has an application with that key.",
                "errors": {"module_key": ["Application key must be unique."]},
            },
            status=409,
        )

    return JsonResponse(
        {
            "success": True,
            "message": f"{module.module_name} updated successfully.",
            "module": _managed_module_json(module, company.slug),
            "navigation_modules": _company_sidebar_modules(company, request.company_access),
        }
    )


@require_POST
@company_permission_required("modules.manage")
def company_module_toggle(request, slug, module_id):
    company = get_object_or_404(Company, slug=slug)
    with transaction.atomic():
        module = get_object_or_404(
            CompanyModule.objects.select_for_update(),
            pk=module_id,
            company=company,
        )
        module.is_active = not module.is_active
        module.save(update_fields=["is_active", "updated_at"])

    return JsonResponse(
        {
            "success": True,
            "message": (
                f"{module.module_name} "
                f"{'enabled' if module.is_active else 'disabled'} successfully."
            ),
            "module": _managed_module_json(module, company.slug),
            "navigation_modules": _company_sidebar_modules(company, request.company_access),
        }
    )


@require_POST
@company_permission_required("modules.manage")
def company_module_move(request, slug, module_id):
    company = get_object_or_404(Company, slug=slug)
    direction = str(request.POST.get("direction", "") or "").strip()
    if direction not in {"up", "down"}:
        return JsonResponse(
            {"success": False, "message": "Choose move up or down."},
            status=400,
        )

    with transaction.atomic():
        Company.objects.select_for_update().get(pk=company.pk)
        modules = list(
            CompanyModule.objects.select_for_update()
            .filter(company=company)
            .order_by("sort_order", "module_name", "id")
        )
        index = next(
            (index for index, module in enumerate(modules)
             if module.pk == module_id),
            None,
        )
        if index is None:
            return JsonResponse(
                {"success": False, "message": "Application not found."},
                status=404,
            )

        target = index - 1 if direction == "up" else index + 1
        if not (0 <= target < len(modules)):
            return JsonResponse(
                {"success": False, "message": "Already at the list boundary."},
                status=400,
            )

        moved_name = modules[index].module_name
        modules[index], modules[target] = modules[target], modules[index]
        now = timezone.now()
        for position, module in enumerate(modules, start=1):
            module.sort_order = position * 10
            module.updated_at = now
        CompanyModule.objects.bulk_update(
            modules, ["sort_order", "updated_at"], batch_size=250
        )

    return JsonResponse(
        {
            "success": True,
            "message": f"{moved_name} moved {direction} successfully.",
            "navigation_modules": _company_sidebar_modules(company, request.company_access),
        }
    )


# ============================================================
# C04-C: TRUSTED DYNAMIC COMPANY NAVIGATION
# This endpoint is NEW. Existing list/module JSON contracts stay unchanged.
# ============================================================

@company_permission_required("workspace.view")
def company_module_navigation_data(request, slug):
    access = request.company_access
    company = access.company
    search = str(request.GET.get("q", "") or "").strip()[:120]
    for_sidebar = str(request.GET.get("scope", "") or "") == "sidebar"
    try:
        page_number = max(1, int(request.GET.get("page", 1)))
    except (TypeError, ValueError):
        page_number = 1

    queryset = company.modules.filter(is_active=True)
    if not access.is_platform_admin:
        keys = access.allowed_module_keys(
            queryset.values_list("module_key", flat=True)
        )
        queryset = queryset.filter(module_key__in=keys)
    if search:
        queryset = queryset.filter(
            Q(module_name__icontains=search)
            | Q(module_key__icontains=search)
            | Q(description__icontains=search)
        )
    queryset = queryset.order_by("sort_order", "module_name", "id")

    if for_sidebar:
        # A sidebar is a menu, not a data table. Return the complete enabled
        # set so applications are not dropped when there are many entries.
        from mill import menu
        entries = menu.shape(company_module_navigation(company, queryset), company, access,
                             request.COOKIES.get("mill_lang", "en"))
        return JsonResponse({
            "success": True,
            "company_slug": company.slug,
            "company_active": company.is_active,
            "modules": entries,
            "filtered_count": len(entries),
            "page": 1,
            "has_more": False,
            "next_page": None,
        })

    paginator = Paginator(queryset, COMPANY_WORKSPACE_MODULES_PER_PAGE)
    entries = []
    has_more = False
    next_page = None
    if paginator.count and page_number <= paginator.num_pages:
        page_obj = paginator.page(page_number)
        entries = company_module_navigation(company, page_obj.object_list)
        has_more = page_obj.has_next()
        next_page = page_obj.next_page_number() if has_more else None

    return JsonResponse({
        "success": True,
        "company_slug": company.slug,
        "company_active": company.is_active,
        "modules": entries,
        "filtered_count": paginator.count,
        "page": page_number,
        "has_more": has_more,
        "next_page": next_page,
    })
