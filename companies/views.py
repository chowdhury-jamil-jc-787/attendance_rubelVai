from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import EmptyPage, Paginator
from django.db.models import Count, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from .forms import CompanyForm
from .models import Company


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

            company.save()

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

@superuser_required
def company_detail(request, slug):
    full_navigation = _full_navigation_on_htmx(request)
    if full_navigation is not None:
        return full_navigation

    company = get_object_or_404(Company, slug=slug)

    # Active, actually configured modules are the only ones shown in
    # navigation. A module row alone does not mean its ERP screens exist.
    modules = list(
        company.modules.filter(is_active=True).order_by(
            "sort_order", "module_name", "id"
        )
    )
    configured_module_count = company.modules.count()

    return render(
        request,
        "backend/companies/company_detail.html",
        {
            "page_heading": company.name,
            "page_description": "Company workspace",
            "company": company,
            "modules": modules,
            "module_count": len(modules),
            "configured_module_count": configured_module_count,
            "inactive_module_count": max(0, configured_module_count - len(modules)),
            "company_workspace_mode": True,
        },
    )


# ============================================================
# WORKSPACE APPLICATIONS DATA (INFINITE SCROLL)
# ============================================================

@superuser_required
def company_modules_data(request, slug):
    company = get_object_or_404(Company, slug=slug)
    search = str(request.GET.get("q", "") or "").strip()[:120]

    try:
        page_number = max(1, int(request.GET.get("page", 1)))
    except (TypeError, ValueError):
        page_number = 1

    modules = company.modules.filter(is_active=True)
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