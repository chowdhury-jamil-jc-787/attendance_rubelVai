
"""Company sidebar state for company-specific ERP pages.

Automatically resolves the correct company workspace
without affecting the existing Management System sidebar.
"""

from django import template

from companies.company_access import get_company_access
from companies.module_registry import company_module_navigation


register = template.Library()


@register.simple_tag(takes_context=True)
def company_sidebar_state(context):
    request = context.get("request")

    if request is None:
        return None

    resolver = getattr(request, "resolver_match", None)

    if resolver is None:
        return None

    namespaces = getattr(resolver, "namespaces", None) or []

    if "companies" not in namespaces:
        return None

    kwargs = getattr(resolver, "kwargs", None) or {}
    slug = kwargs.get("slug")

    if not slug:
        return None

    access = getattr(request, "company_access", None)

    if (
        access is None
        or access.company.slug != slug
    ):
        access = get_company_access(request, slug)

    company = access.company

    visible_modules = [
        module
        for module in company.modules.filter(
            is_active=True
        ).order_by(
            "sort_order",
            "module_name",
            "id",
        )
        if access.can_module(
            module.module_key,
            "view",
        )
    ]

    navigation = company_module_navigation(
        company,
        visible_modules,
    )

    from mill import menu
    navigation = menu.shape(navigation, company, access, request.COOKIES.get("mill_lang", "en"))

    return {
        "mill": menu.info(company, access),
        "company": company,
        "module_navigation": navigation,
        "module_count": len(navigation),
        **access.template_flags(),
    }
