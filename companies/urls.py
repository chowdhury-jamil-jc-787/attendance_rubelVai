from django.urls import include, path

from .inventory import (
    inventory_home,
    inventory_balances,
    inventory_movements,
    inventory_receivable,
    inventory_receive_purchase,
)

from .purchases import (
    purchase_home,
    purchase_list,
    purchase_lookups,
    purchase_detail,
    purchase_save,
    purchase_transition,
)

from .master_data import (
    master_data_home,
    master_data_list,
    master_data_save,
    master_data_delete,
    master_data_activity,
    master_data_create,
    master_data_edit,
    master_data_suggestions,
)

from .views import (
    company_create,
    company_detail,
    company_list,
    company_list_data,
    company_modules_data,
    company_module_navigation_data,
    company_module_manage,
    company_module_manage_data,
    company_module_create,
    company_module_update,
    company_module_toggle,
    company_module_move,
    company_toggle_status,
    company_update,
)

from .access_views import (
    company_access_center,
    company_members_data,
    company_roles_data,
    company_member_user_search,
    company_member_assign,
    company_member_update,
    company_role_create,
    company_role_update,
    company_role_delete,
)


app_name = "companies"


urlpatterns = [
    # ============================================================
    # REPORTS MODULE (NEW)
    # ============================================================
    # Transaction Reports
    # Inventory Reports
    # Management Reports
    # Report filters, data, lookups and exports
    # ============================================================

    path(
        "<slug:slug>/reports/",
        include("reports.urls"),
    ),

    # ============================================================
    # T01 — TRANSACTIONS
    # ============================================================
    # Cash Transaction drafts; no financial/stock posting

    path(
        "<slug:slug>/transaction/",
        include("erp_transactions.urls"),
    ),

    # ============================================================
    # C09 — ACCOUNTING (MULTI-TENANT)
    # ============================================================
    # Uses the existing company slug and permissions.
    # Child route names stay in the "companies" namespace.

    path(
        "<slug:slug>/accounting/",
        include("erp_accounting.urls"),
    ),

    # ============================================================
    # C08 — INVENTORY
    # ============================================================

    path(
        "<slug:slug>/inventory/",
        inventory_home,
        name="inventory",
    ),

    path(
        "<slug:slug>/inventory/balances/",
        inventory_balances,
        name="inventory_balances",
    ),

    path(
        "<slug:slug>/inventory/movements/",
        inventory_movements,
        name="inventory_movements",
    ),

    path(
        "<slug:slug>/inventory/receivable/",
        inventory_receivable,
        name="inventory_receivable",
    ),

    path(
        "<slug:slug>/inventory/purchases/<int:purchase_id>/receive/",
        inventory_receive_purchase,
        name="inventory_receive_purchase",
    ),

    # ============================================================
    # C07 — PURCHASING
    # ============================================================

    path(
        "<slug:slug>/purchases/",
        purchase_home,
        name="purchases",
    ),

    path(
        "<slug:slug>/purchases/data/",
        purchase_list,
        name="purchase_list",
    ),

    path(
        "<slug:slug>/purchases/lookups/",
        purchase_lookups,
        name="purchase_lookups",
    ),

    path(
        "<slug:slug>/purchases/save/",
        purchase_save,
        name="purchase_save",
    ),

    path(
        "<slug:slug>/purchases/<int:purchase_id>/",
        purchase_detail,
        name="purchase_detail",
    ),

    path(
        "<slug:slug>/purchases/<int:purchase_id>/<slug:operation>/",
        purchase_transition,
        name="purchase_transition",
    ),

    # ============================================================
    # C06 — MASTER DATA
    # ============================================================

    path(
        "<slug:slug>/master-data/",
        master_data_home,
        name="master_data",
    ),

    path(
        "<slug:slug>/master-data/activity/data/",
        master_data_activity,
        name="master_data_activity",
    ),

    path(
        "<slug:slug>/master-data/categories/",
        master_data_home,
        name="master_data_categories",
    ),

    path(
        "<slug:slug>/master-data/products/",
        master_data_home,
        name="master_data_products",
    ),

    path(
        "<slug:slug>/master-data/sales-rates/",
        master_data_home,
        name="master_data_sales_rates",
    ),

    path(
        "<slug:slug>/master-data/purchase-rates/",
        master_data_home,
        name="master_data_purchase_rates",
    ),

    path(
        "<slug:slug>/master-data/godowns/",
        master_data_home,
        name="master_data_godowns",
    ),

    path(
        "<slug:slug>/master-data/suppliers/",
        master_data_home,
        name="master_data_suppliers",
    ),

    path(
        "<slug:slug>/master-data/<slug:kind>/create/",
        master_data_create,
        name="master_data_create",
    ),

    path(
        "<slug:slug>/master-data/<slug:kind>/<int:item_id>/edit/",
        master_data_edit,
        name="master_data_edit",
    ),

    path(
        "<slug:slug>/master-data/<slug:kind>/suggestions/",
        master_data_suggestions,
        name="master_data_suggestions",
    ),

    path(
        "<slug:slug>/master-data/<slug:kind>/data/",
        master_data_list,
        name="master_data_list",
    ),

    path(
        "<slug:slug>/master-data/<slug:kind>/save/",
        master_data_save,
        name="master_data_save",
    ),

    path(
        "<slug:slug>/master-data/<slug:kind>/<int:item_id>/delete/",
        master_data_delete,
        name="master_data_delete",
    ),

    # ============================================================
    # COMPANY MANAGEMENT
    # ============================================================

    path(
        "",
        company_list,
        name="list",
    ),

    path(
        "data/",
        company_list_data,
        name="data",
    ),

    path(
        "create/",
        company_create,
        name="create",
    ),

    path(
        "<slug:slug>/",
        company_detail,
        name="detail",
    ),

    # ============================================================
    # C05 — COMPANY ACCESS / MEMBERS / ROLES
    # ============================================================

    path(
        "<slug:slug>/access/",
        company_access_center,
        name="access_center",
    ),

    path(
        "<slug:slug>/access/members/data/",
        company_members_data,
        name="members_data",
    ),

    path(
        "<slug:slug>/access/roles/data/",
        company_roles_data,
        name="roles_data",
    ),

    path(
        "<slug:slug>/access/users/search/",
        company_member_user_search,
        name="member_user_search",
    ),

    path(
        "<slug:slug>/access/members/assign/",
        company_member_assign,
        name="member_assign",
    ),

    path(
        "<slug:slug>/access/members/<int:member_id>/update/",
        company_member_update,
        name="member_update",
    ),

    path(
        "<slug:slug>/access/roles/create/",
        company_role_create,
        name="role_create",
    ),

    path(
        "<slug:slug>/access/roles/<int:role_id>/update/",
        company_role_update,
        name="role_update",
    ),

    path(
        "<slug:slug>/access/roles/<int:role_id>/delete/",
        company_role_delete,
        name="role_delete",
    ),

    # ============================================================
    # C04 — COMPANY MODULE MANAGEMENT
    # ============================================================

    path(
        "<slug:slug>/modules/data/",
        company_modules_data,
        name="modules_data",
    ),

    path(
        "<slug:slug>/modules/navigation/data/",
        company_module_navigation_data,
        name="module_navigation_data",
    ),

    path(
        "<slug:slug>/modules/manage/",
        company_module_manage,
        name="module_manage",
    ),

    path(
        "<slug:slug>/modules/manage/data/",
        company_module_manage_data,
        name="module_manage_data",
    ),

    path(
        "<slug:slug>/modules/manage/create/",
        company_module_create,
        name="module_create",
    ),

    path(
        "<slug:slug>/modules/manage/<int:module_id>/update/",
        company_module_update,
        name="module_update",
    ),

    path(
        "<slug:slug>/modules/manage/<int:module_id>/toggle/",
        company_module_toggle,
        name="module_toggle",
    ),

    path(
        "<slug:slug>/modules/manage/<int:module_id>/move/",
        company_module_move,
        name="module_move",
    ),

    # ============================================================
    # COMPANY SETTINGS
    # ============================================================

    path(
        "<slug:slug>/edit/",
        company_update,
        name="update",
    ),

    path(
        "<slug:slug>/toggle-status/",
        company_toggle_status,
        name="toggle_status",
    ),

    # ============================================================
    # RICE MILL (vouchers, stock, cash, reports)
    # ============================================================

    path(
        "<slug:slug>/mill/",
        include("mill.urls"),
    ),
]
