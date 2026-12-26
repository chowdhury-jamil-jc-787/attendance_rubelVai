"""Explicit allow-list of implemented ERP modules and named Django routes."""

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping

from django.urls import NoReverseMatch, reverse

from reports.catalog import REPORTS


@dataclass(frozen=True)
class ModuleChildRoute:
    title: str
    url_name: str
    display_title: str = ""
    group: str = ""


@dataclass(frozen=True)
class ModuleRoute:
    home_url_name: str
    children: tuple[ModuleChildRoute, ...] = field(default_factory=tuple)


MODULE_ROUTE_REGISTRY: Mapping[str, ModuleRoute] = MappingProxyType({

    # ========================================================
    # RICE MILL (books, stock, production)
    # ========================================================

    "rice-mill": ModuleRoute(
        home_url_name="companies:mill_home",
        children=(
            ModuleChildRoute("Purchase", "companies:mill_purchase"),
            ModuleChildRoute("Production", "companies:mill_production"),
            ModuleChildRoute("Sale", "companies:mill_sale"),
            ModuleChildRoute("Cash", "companies:mill_cash"),
            ModuleChildRoute("Stock", "companies:mill_stock"),
            ModuleChildRoute("Reports", "companies:mill_reports"),
            ModuleChildRoute("Day End", "companies:mill_day_end"),
            ModuleChildRoute("Settings", "companies:mill_masters"),
        ),
    ),

    # ========================================================
    # MASTER DATA
    # ========================================================

    "master-data": ModuleRoute(
        home_url_name="companies:master_data",
        children=(
            ModuleChildRoute(
                "Category / Item Information",
                "companies:master_data_categories",
            ),
            ModuleChildRoute(
                "Product / Subitem Information",
                "companies:master_data_products",
            ),
            ModuleChildRoute(
                "Sales Rate Information",
                "companies:master_data_sales_rates",
            ),
            ModuleChildRoute(
                "Purchase Rate Information",
                "companies:master_data_purchase_rates",
            ),
            ModuleChildRoute(
                "Godown Information",
                "companies:master_data_godowns",
            ),
            ModuleChildRoute(
                "Suppliers",
                "companies:master_data_suppliers",
            ),
        ),
    ),

    # ========================================================
    # PURCHASING
    # ========================================================

    "purchasing": ModuleRoute(
        home_url_name="companies:purchases",
    ),

    # ========================================================
    # INVENTORY
    # ========================================================

    "inventory": ModuleRoute(
        home_url_name="companies:inventory",
    ),

    # ========================================================
    # TRANSACTION
    # Navigation follows the original ERP menu sequence.
    # ========================================================

    "transaction": ModuleRoute(
        home_url_name="companies:transaction",
        children=(

            # Cash Transaction
            ModuleChildRoute(
                "Cash Transaction",
                "companies:transaction_cash",
            ),

            # Batch Transaction
            ModuleChildRoute(
                "Batch Transaction",
                "companies:transaction_batch",
            ),

            # Purchase / Sales
            ModuleChildRoute(
                "Purchase/Sales",
                "companies:transaction_purchase_sales",
                display_title="Purchase/ Sales",
            ),

            # Purchase Mon Rate
            ModuleChildRoute(
                "Purchase Mon Rate",
                "companies:transaction_purchase_mon",
                display_title="Purchase (Mon Rate)",
            ),

            # Post Purchase Rate Fixing
            ModuleChildRoute(
                "Post Purchase Rate Fixing",
                "companies:transaction_rate_fixing",
            ),

            # ================================================
            # LABOUR GROUP
            # ================================================

            ModuleChildRoute(
                "Labour Work Rates",
                "companies:transaction_labour_rates",
                display_title="Labour Work Rate",
                group="Labour",
            ),

            ModuleChildRoute(
                "Labour Transaction",
                "companies:transaction_labour",
                display_title="Labour Work Transaction",
                group="Labour",
            ),

            # ================================================
            # PURCHASE / SALES / PRODUCTION
            # ================================================

            ModuleChildRoute(
                "Purchase Bag Rate",
                "companies:transaction_purchase_bag",
                display_title="Purchase -Bag rate",
            ),

            ModuleChildRoute(
                "Serial Wise Sales",
                "companies:transaction_serial_sales",
                display_title="Serial wise sales",
            ),

            ModuleChildRoute(
                "Purchase/Sales Warehouse",
                "companies:transaction_warehouse",
                display_title="Purchase/ Sales (Warehouse)",
            ),

            ModuleChildRoute(
                "Old Production",
                "companies:transaction_old_production",
            ),

            ModuleChildRoute(
                "Production Form",
                "companies:transaction_production_form",
            ),

            ModuleChildRoute(
                "Serial Wise Production",
                "companies:transaction_serial_production",
                display_title="Serial wise Production",
            ),

            ModuleChildRoute(
                "Input / Output",
                "companies:transaction_input_output",
                display_title="Input/Output",
            ),

            ModuleChildRoute(
                "Multi Input Production",
                "companies:transaction_multi_input_production",
                display_title="Production Form (Multi Input)",
            ),

            ModuleChildRoute(
                "Production Factor",
                "companies:transaction_production_factor",
            ),

            ModuleChildRoute(
                "Factorized Production",
                "companies:transaction_factorized_production",
            ),

            # ================================================
            # ORDER GROUP
            # ================================================

            ModuleChildRoute(
                "Delivery Order",
                "companies:transaction_delivery_order",
                display_title="DO/ Purchase Order",
                group="Order",
            ),

            ModuleChildRoute(
                "Sales Order",
                "companies:transaction_sales_order",
                group="Order",
            ),

            # Purchase Order itself remains in the existing
            # Purchasing module with its existing permissions.

            # ================================================
            # MOVEMENT AND DELIVERY
            # ================================================

            ModuleChildRoute(
                "Godown Transfer",
                "companies:transaction_godown_transfer",
            ),

            ModuleChildRoute(
                "Transport Oil",
                "companies:transaction_transport_oil",
                display_title="Transport Oil Entry",
            ),

            ModuleChildRoute(
                "Gate Receive",
                "companies:transaction_gate_receive",
            ),

            ModuleChildRoute(
                "Gate Pass",
                "companies:transaction_gate_pass",
                display_title="Gate pass",
            ),

            ModuleChildRoute(
                "Scale",
                "companies:transaction_scale",
            ),

            ModuleChildRoute(
                "Delivery Register",
                "companies:transaction_delivery_register",
            ),

            ModuleChildRoute(
                "Profit Distribution",
                "companies:transaction_profit_distribution",
            ),

            # ================================================
            # AUTHORIZATION GROUP
            # ================================================

            ModuleChildRoute(
                "Cash Authorization",
                "companies:transaction_cash_authorization",
                group="Authorization",
            ),

            ModuleChildRoute(
                "Inventory Authorization",
                "companies:transaction_inventory_authorization",
                group="Authorization",
            ),

            # ================================================
            # FINANCIAL TRANSACTIONS
            # ================================================

            ModuleChildRoute(
                "Payment Schedule",
                "companies:transaction_payment_schedule",
            ),

            ModuleChildRoute(
                "Advanced Cheque",
                "companies:transaction_advanced_cheque",
            ),

            ModuleChildRoute(
                "Product Rate Update",
                "companies:transaction_product_rate_update",
            ),

            ModuleChildRoute(
                "Customer Commission / Discount",
                "companies:transaction_customer_commission",
                display_title="Customer Comm/Disc",
            ),

            # ================================================
            # ADDITIONAL FEATURES
            # ================================================

            ModuleChildRoute(
                "Proposed Posting Plans",
                "companies:transaction_posting_plans",
            ),

            ModuleChildRoute(
                "Reconciliation",
                "companies:transaction_reconciliation",
            ),
        ),
    ),

    # ========================================================
    # REPORTS
    # ========================================================

    "reports": ModuleRoute(
        home_url_name="companies:reports",
        children=tuple(
            ModuleChildRoute(
                title=report.title,
                url_name=f"companies:reports_{report.key.replace('-', '_')}",
                group=report.group,
            )
            for report in REPORTS
        ),
    ),

    # ========================================================
    # ACCOUNTS
    # ========================================================

    "accounting": ModuleRoute(
        home_url_name="companies:accounting",
        children=(
            ModuleChildRoute(
                "Main Head",
                "companies:accounting_main_heads",
            ),
            ModuleChildRoute(
                "Sub Head",
                "companies:accounting_subheads",
            ),
            ModuleChildRoute(
                "Account Information",
                "companies:accounting_accounts",
            ),
            ModuleChildRoute(
                "Transport Information",
                "companies:accounting_transports",
            ),
            ModuleChildRoute(
                "Unit / Project",
                "companies:accounting_unit_projects",
            ),
            ModuleChildRoute(
                "Region",
                "companies:accounting_regions",
            ),
            ModuleChildRoute(
                "Territory",
                "companies:accounting_territories",
            ),
            ModuleChildRoute(
                "Route",
                "companies:accounting_routes",
            ),
        ),
    ),
})


# ============================================================
# RESOLVE NAMED ROUTES SAFELY
# ============================================================

def _resolve_named_route(route_name: str, slug: str) -> str | None:
    try:
        url = reverse(
            route_name,
            kwargs={"slug": slug},
        )
    except NoReverseMatch:
        return None

    return (
        url
        if url.startswith("/") and not url.startswith("//")
        else None
    )


# ============================================================
# CHECK MODULE REGISTRATION
# ============================================================

def module_route_registered(module_key: str) -> bool:
    return module_key in MODULE_ROUTE_REGISTRY


# ============================================================
# BUILD GROUPED SIDEBAR CHILDREN
# ============================================================

def _build_sidebar_children(children):
    """Convert flat navigation entries into ordered sidebar groups.

    The original flat children list remains available for existing
    navigation consumers and automated tests.
    """

    sidebar_children = []
    groups = {}

    for item in children:
        group_name = item.get("group", "")

        link = {
            "type": "link",
            "title": item.get("display_title") or item["title"],
            "url": item["url"],
            "url_name": item["url_name"],
        }

        if not group_name:
            sidebar_children.append(link)
            continue

        if group_name not in groups:
            group = {
                "type": "group",
                "title": group_name,
                "key": group_name.lower().replace(" ", "-"),
                "children": [],
            }

            groups[group_name] = group
            sidebar_children.append(group)

        groups[group_name]["children"].append(link)

    return sidebar_children


# ============================================================
# BUILD COMPANY MODULE NAVIGATION ENTRY
# ============================================================

def module_navigation_entry(company, module):
    if (
        module.company_id != company.pk
        or not module.is_active
    ):
        return None

    registration = MODULE_ROUTE_REGISTRY.get(
        module.module_key
    )

    url = None
    children = []

    if company.is_active and registration:
        url = _resolve_named_route(
            registration.home_url_name,
            company.slug,
        )

        if url:
            for item in registration.children:
                child_url = _resolve_named_route(
                    item.url_name,
                    company.slug,
                )

                if not child_url:
                    continue

                child = {
                    "title": item.title,
                    "url": child_url,
                    "url_name": item.url_name,
                }

                if item.display_title:
                    child["display_title"] = item.display_title

                if item.group:
                    child["group"] = item.group

                children.append(child)

    return {
        "id": module.pk,
        "module_key": module.module_key,
        "module_name": module.module_name,
        "description": module.description or "",
        "icon_name": module.icon_name or "",
        "sort_order": module.sort_order,
        "is_active": module.is_active,
        "is_implemented": url is not None,
        "url": url,

        # Existing flat navigation contract.
        "children": children,

        # New grouped navigation for the sidebar.
        "sidebar_children": _build_sidebar_children(children),

        "home_url_name": (
            registration.home_url_name
            if url and registration
            else ""
        ),
    }


# ============================================================
# BUILD COMPLETE COMPANY APPLICATION NAVIGATION
# ============================================================

def company_module_navigation(company, modules=None):
    if modules is None:
        modules = company.modules.filter(
            is_active=True
        ).order_by(
            "sort_order",
            "module_name",
            "id",
        )

    return [
        entry
        for module in modules
        if (
            entry := module_navigation_entry(
                company,
                module,
            )
        ) is not None
    ]