"""Company-scoped accounting routes.

Included beneath ``<slug:slug>/accounting/`` in ``companies/urls.py``.
Do not declare ``app_name``: routes inherit the ``companies`` namespace.

The named page routes and generic CRUD routes serve Accounts reference records registered in
``erp_accounting.views.KINDS``: ``unit-projects``, ``regions``,
``territories``, and ``routes``.

A06 serves account photos only through the authenticated, company-scoped
``accounting_photo`` view. Private files must never be exposed through
``MEDIA_URL`` or Django's development static-file helper.

All access control, company scoping, and kind validation stay in the views.
"""

from django.urls import path

from .views import (
    accounting_activity,
    accounting_create,
    accounting_delete,
    accounting_edit,
    accounting_home,
    accounting_list,
    accounting_photo,
    accounting_save,
)


urlpatterns = [
    # Company Accounts landing page and section registers.
    path("", accounting_home, name="accounting"),
    path("main-heads/", accounting_home, name="accounting_main_heads"),
    path("subheads/", accounting_home, name="accounting_subheads"),
    path("accounts/", accounting_home, name="accounting_accounts"),
    path("transports/", accounting_home, name="accounting_transports"),
    path("unit-projects/", accounting_home, name="accounting_unit_projects"),
    path("regions/", accounting_home, name="accounting_regions"),
    path("territories/", accounting_home, name="accounting_territories"),
    path("routes/", accounting_home, name="accounting_routes"),

    # Company-scoped activity history.
    path("activity/data/", accounting_activity, name="accounting_activity"),

    # A06: authenticated account-photo access (company and view permission
    # are verified by accounting_photo). No public file paths are accepted.
    path(
        "accounts/<int:item_id>/photo/",
        accounting_photo,
        name="accounting_photo",
    ),

    # Shared CRUD endpoints: the view validates all allowed kinds.
    # Once views.KINDS is extended, examples include:
    #   unit-projects/data/    regions/data/
    #   territories/data/      routes/data/
    # Corresponding create/edit/save/delete paths are handled below too.
    path("<slug:kind>/data/", accounting_list, name="accounting_list"),
    path("<slug:kind>/create/", accounting_create, name="accounting_create"),
    path(
        "<slug:kind>/<int:item_id>/edit/",
        accounting_edit,
        name="accounting_edit",
    ),
    path("<slug:kind>/save/", accounting_save, name="accounting_save"),
    path(
        "<slug:kind>/<int:item_id>/delete/",
        accounting_delete,
        name="accounting_delete",
    ),
]
