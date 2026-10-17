
"""Topbar workspace choices; only shows companies the user may enter."""

from django import template

from companies.models import Company, CompanyMembership


register = template.Library()


@register.simple_tag(takes_context=True)
def topbar_company_workspaces(context):
    request = context.get("request")
    user = getattr(request, "user", None)

    empty = {
        "companies": [],
        "selected": None,
        "in_company_area": False,
        "show_switcher": False,
        "is_platform_admin": False,
    }

    if not user or not user.is_authenticated or not getattr(user, "is_active", True):
        return empty

    route = getattr(request, "resolver_match", None)
    in_company_area = "companies" in (
        getattr(route, "namespaces", []) or []
    )

    route_kwargs = getattr(route, "kwargs", {}) or {}
    current_slug = route_kwargs.get("slug") if in_company_area else None

    if user.is_superuser:
        companies = list(
            Company.objects.filter(is_active=True).only(
                "id", "name", "code", "slug", "logo", "is_active"
            ).order_by("name", "id")
        )
    else:
        memberships = CompanyMembership.objects.filter(
            user=user,
            is_active=True,
            company__is_active=True,
        ).select_related(
            "company", "role"
        ).order_by("company__name", "company_id")

        companies = [
            membership.company
            for membership in memberships
            if "workspace.view" in (membership.role.permissions or [])
        ]

    selected = next(
        (item for item in companies if item.slug == current_slug),
        None,
    )

    if user.is_superuser and current_slug and selected is None:
        selected = Company.objects.filter(slug=current_slug).only(
            "id", "name", "code", "slug", "logo", "is_active"
        ).first()

    return {
        "companies": companies,
        "selected": selected,
        "in_company_area": in_company_area,
        "show_switcher": bool(user.is_superuser or companies),
        "is_platform_admin": bool(user.is_superuser),
    }

