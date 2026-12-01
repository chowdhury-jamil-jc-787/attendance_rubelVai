"""Transaction module URL routes.

Included inside companies.urls at:
    /companies/<slug>/transaction/

Do not define app_name here. All named routes remain inside
the existing 'companies' namespace.

T01-T04: Existing dedicated transaction routes.
T05-T27: Shared transaction register routes.
T06/T25/T28: Specialized workflow routes.

All register and workflow types are explicitly registered.
No financial or inventory posting is performed by these routes.
"""

from django.urls import path

from . import views


urlpatterns = [
    # ========================================================
    # T01 — TRANSACTION HOME
    # ========================================================

    path(
        "",
        views.cash_home,
        name="transaction",
    ),

    # ========================================================
    # T01 — CASH TRANSACTION
    # ========================================================

    path(
        "cash/",
        views.cash_home,
        name="transaction_cash",
    ),

    path(
        "cash/data/",
        views.cash_data,
        name="transaction_cash_data",
    ),

    path(
        "cash/lookup/",
        views.cash_lookup,
        name="transaction_cash_lookup",
    ),

    path(
        "cash/save/",
        views.cash_save,
        name="transaction_cash_save",
    ),

    path(
        "cash/<int:item_id>/",
        views.cash_detail,
        name="transaction_cash_detail",
    ),

    path(
        "cash/<int:item_id>/void/",
        views.cash_void,
        name="transaction_cash_void",
    ),

    # ========================================================
    # T02 — PURCHASE / SALES TRANSACTION
    # ========================================================

    path(
        "purchase-sales/",
        views.purchase_sale_home,
        name="transaction_purchase_sales",
    ),

    path(
        "purchase-sales/data/",
        views.purchase_sale_data,
        name="transaction_purchase_sales_data",
    ),

    path(
        "purchase-sales/lookup/",
        views.purchase_sale_lookup,
        name="transaction_purchase_sales_lookup",
    ),

    path(
        "purchase-sales/save/",
        views.purchase_sale_save,
        name="transaction_purchase_sales_save",
    ),

    path(
        "purchase-sales/<int:item_id>/",
        views.purchase_sale_detail,
        name="transaction_purchase_sales_detail",
    ),

    path(
        "purchase-sales/<int:item_id>/void/",
        views.purchase_sale_void,
        name="transaction_purchase_sales_void",
    ),

    # ========================================================
    # T03 — BATCH TRANSACTION
    # ========================================================

    path(
        "batch/",
        views.batch_home,
        name="transaction_batch",
    ),

    path(
        "batch/data/",
        views.batch_data,
        name="transaction_batch_data",
    ),

    path(
        "batch/lookup/",
        views.batch_lookup,
        name="transaction_batch_lookup",
    ),

    path(
        "batch/save/",
        views.batch_save,
        name="transaction_batch_save",
    ),

    path(
        "batch/<int:item_id>/",
        views.batch_detail,
        name="transaction_batch_detail",
    ),

    path(
        "batch/<int:item_id>/void/",
        views.batch_void,
        name="transaction_batch_void",
    ),

    # ========================================================
    # T04 — PURCHASE MON RATE
    # ========================================================

    path(
        "purchase-mon/",
        views.purchase_mon_home,
        name="transaction_purchase_mon",
    ),

    path(
        "purchase-mon/data/",
        views.purchase_mon_data,
        name="transaction_purchase_mon_data",
    ),

    path(
        "purchase-mon/lookup/",
        views.purchase_mon_lookup,
        name="transaction_purchase_mon_lookup",
    ),

    path(
        "purchase-mon/save/",
        views.purchase_mon_save,
        name="transaction_purchase_mon_save",
    ),

    path(
        "purchase-mon/<int:item_id>/",
        views.purchase_mon_detail,
        name="transaction_purchase_mon_detail",
    ),

    path(
        "purchase-mon/<int:item_id>/void/",
        views.purchase_mon_void,
        name="transaction_purchase_mon_void",
    ),
]


# ============================================================
# T05-T27 — SHARED TRANSACTION REGISTER ROUTES
# ============================================================

def _register_urlpatterns(register):
    """Generate named routes for one explicitly registered transaction.

    Register identity is supplied through fixed URL kwargs rather
    than accepted from submitted browser data.

    Example:
        rate-fixing/
        rate-fixing/schema/
        rate-fixing/data/
        rate-fixing/lookup/
        rate-fixing/save/
        rate-fixing/<item_id>/
        rate-fixing/<item_id>/void/
    """

    route_name = f"transaction_{register.replace('-', '_')}"

    return [
        path(
            f"{register}/",
            views.transaction_register_home,
            kwargs={"register": register},
            name=route_name,
        ),

        path(
            f"{register}/schema/",
            views.transaction_register_schema,
            kwargs={"register": register},
            name=f"{route_name}_schema",
        ),

        path(
            f"{register}/data/",
            views.transaction_register_data,
            kwargs={"register": register},
            name=f"{route_name}_data",
        ),

        path(
            f"{register}/lookup/",
            views.transaction_register_lookup,
            kwargs={"register": register},
            name=f"{route_name}_lookup",
        ),

        path(
            f"{register}/save/",
            views.transaction_register_save,
            kwargs={"register": register},
            name=f"{route_name}_save",
        ),

        path(
            f"{register}/<int:item_id>/",
            views.transaction_register_detail,
            kwargs={"register": register},
            name=f"{route_name}_detail",
        ),

        path(
            f"{register}/<int:item_id>/void/",
            views.transaction_register_void,
            kwargs={"register": register},
            name=f"{route_name}_void",
        ),
    ]


# The views registry is the single source of truth.
# Only explicitly registered transaction types receive URLs.

for register in views.TRANSACTION_REGISTER_SLUGS:
    urlpatterns.extend(
        _register_urlpatterns(register)
    )


# ============================================================
# T06 / T25 / T28 — SPECIALIZED WORKFLOW ROUTES
# ============================================================

def _workflow_urlpatterns(workflow):
    """Generate named routes for one registered workflow.

    Only workflows supporting decisions or deactivation receive
    the corresponding mutation endpoints.
    """

    route_name = f"transaction_{workflow.replace('-', '_')}"

    patterns = [
        path(
            f"{workflow}/",
            views.transaction_workflow_home,
            kwargs={"workflow": workflow},
            name=route_name,
        ),

        path(
            f"{workflow}/schema/",
            views.transaction_workflow_schema,
            kwargs={"workflow": workflow},
            name=f"{route_name}_schema",
        ),

        path(
            f"{workflow}/data/",
            views.transaction_workflow_data,
            kwargs={"workflow": workflow},
            name=f"{route_name}_data",
        ),

        path(
            f"{workflow}/lookup/",
            views.transaction_workflow_lookup,
            kwargs={"workflow": workflow},
            name=f"{route_name}_lookup",
        ),

        path(
            f"{workflow}/save/",
            views.transaction_workflow_save,
            kwargs={"workflow": workflow},
            name=f"{route_name}_save",
        ),

        path(
            f"{workflow}/<int:item_id>/",
            views.transaction_workflow_detail,
            kwargs={"workflow": workflow},
            name=f"{route_name}_detail",
        ),
    ]

    # Authorization decisions and posting-plan reviews.
    if workflow in (
        "cash-authorization",
        "inventory-authorization",
        "posting-plans",
    ):
        patterns.append(
            path(
                f"{workflow}/<int:item_id>/decision/",
                views.transaction_workflow_decision,
                kwargs={"workflow": workflow},
                name=f"{route_name}_decision",
            )
        )

    # Labour rate deactivation.
    if workflow == "labour-rates":
        patterns.append(
            path(
                f"{workflow}/<int:item_id>/deactivate/",
                views.transaction_workflow_deactivate,
                kwargs={"workflow": workflow},
                name=f"{route_name}_deactivate",
            )
        )

    return patterns


for workflow in views.TRANSACTION_WORKFLOWS:
    urlpatterns.extend(
        _workflow_urlpatterns(workflow)
    )