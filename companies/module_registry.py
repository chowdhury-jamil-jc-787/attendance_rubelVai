"""Explicit allow-list of implemented ERP modules and named Django routes."""
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping
from django.urls import NoReverseMatch, reverse


@dataclass(frozen=True)
class ModuleChildRoute:
    title: str
    url_name: str


@dataclass(frozen=True)
class ModuleRoute:
    home_url_name: str
    children: tuple[ModuleChildRoute, ...] = field(default_factory=tuple)


MODULE_ROUTE_REGISTRY: Mapping[str, ModuleRoute] = MappingProxyType({
    "master-data": ModuleRoute(
        home_url_name="companies:master_data",
        children=(
            ModuleChildRoute("Category / Item Information", "companies:master_data_categories"),
            ModuleChildRoute("Product / Subitem Information", "companies:master_data_products"),
            ModuleChildRoute("Sales Rate Information", "companies:master_data_sales_rates"),
            ModuleChildRoute("Purchase Rate Information", "companies:master_data_purchase_rates"),
            ModuleChildRoute("Godown Information", "companies:master_data_godowns"),
            ModuleChildRoute("Suppliers", "companies:master_data_suppliers"),
        ),
    ),
    "purchasing": ModuleRoute(home_url_name="companies:purchases"),
    "inventory": ModuleRoute(home_url_name="companies:inventory"),
    # All eight registered Accounts sections use the existing company-scoped
    # Accounting CRUD views and the same module permission checks.
    "accounting": ModuleRoute(
        home_url_name="companies:accounting",
        children=(
            ModuleChildRoute("Main Head", "companies:accounting_main_heads"),
            ModuleChildRoute("Sub Head", "companies:accounting_subheads"),
            ModuleChildRoute("Account Information", "companies:accounting_accounts"),
            ModuleChildRoute("Transport Information", "companies:accounting_transports"),
            ModuleChildRoute("Unit / Project", "companies:accounting_unit_projects"),
            ModuleChildRoute("Region", "companies:accounting_regions"),
            ModuleChildRoute("Territory", "companies:accounting_territories"),
            ModuleChildRoute("Route", "companies:accounting_routes"),
        ),
    ),
})


def _resolve_named_route(route_name: str, slug: str) -> str | None:
    try:
        url = reverse(route_name, kwargs={"slug": slug})
    except NoReverseMatch:
        return None
    return url if url.startswith("/") and not url.startswith("//") else None


def module_route_registered(module_key: str) -> bool:
    return module_key in MODULE_ROUTE_REGISTRY


def module_navigation_entry(company, module):
    if module.company_id != company.pk or not module.is_active:
        return None
    registration = MODULE_ROUTE_REGISTRY.get(module.module_key)
    url = None
    children = []
    if company.is_active and registration:
        url = _resolve_named_route(registration.home_url_name, company.slug)
        if url:
            for item in registration.children:
                child_url = _resolve_named_route(item.url_name, company.slug)
                if child_url:
                    children.append({"title": item.title, "url": child_url, "url_name": item.url_name})
    return {
        "id": module.pk, "module_key": module.module_key, "module_name": module.module_name,
        "description": module.description or "", "icon_name": module.icon_name or "",
        "sort_order": module.sort_order, "is_active": module.is_active,
        "is_implemented": url is not None, "url": url, "children": children,
        "home_url_name": registration.home_url_name if url and registration else "",
    }


def company_module_navigation(company, modules=None):
    if modules is None:
        modules = company.modules.filter(is_active=True).order_by("sort_order", "module_name", "id")
    return [entry for module in modules if (entry := module_navigation_entry(company, module)) is not None]
