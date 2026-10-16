from django import template

from companies.models import Company


register = template.Library()


@register.simple_tag(takes_context=True)
def topbar_company_workspaces(context):
    request = context.get("request")

    user = getattr(
        request,
        "user",
        None,
    )

    if (
        not user
        or not user.is_authenticated
        or not user.is_superuser
    ):
        return {
            "companies": [],
            "selected": None,
            "in_company_area": False,
        }

    route = getattr(
        request,
        "resolver_match",
        None,
    )

    namespaces = (
        getattr(route, "namespaces", [])
        or []
    )

    in_company_area = (
        "companies" in namespaces
    )

    route_kwargs = (
        getattr(route, "kwargs", {})
        or {}
    )

    current_slug = (
        route_kwargs.get("slug")
        if in_company_area
        else None
    )

    companies = list(
        Company.objects
        .filter(is_active=True)
        .only(
            "id",
            "name",
            "code",
            "slug",
            "logo",
            "is_active",
        )
        .order_by(
            "name",
            "id",
        )
    )

    selected = next(
        (
            company
            for company in companies
            if company.slug == current_slug
        ),
        None,
    )

    if selected is None and current_slug:
        context_company = context.get(
            "company"
        )

        if (
            isinstance(context_company, Company)
            and context_company.slug == current_slug
        ):
            selected = context_company

        else:
            selected = (
                Company.objects
                .filter(
                    slug=current_slug,
                )
                .only(
                    "id",
                    "name",
                    "code",
                    "slug",
                    "logo",
                    "is_active",
                )
                .first()
            )

    return {
        "companies": companies,
        "selected": selected,
        "in_company_area": in_company_area,
    }