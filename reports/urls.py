"""Include at <slug:slug>/reports/ in companies.urls."""

from django.urls import path

from . import views
from .catalog import REPORTS


urlpatterns = [
    # ========================================================
    # REPORTS HOME
    # ========================================================

    path(
        "",
        views.home,
        name="reports",
    ),

    # ========================================================
    # REPORT FILTER LOOKUPS
    # ========================================================

    path(
        "lookup/<slug:field>/",
        views.lookup,
        name="reports_lookup",
    ),

    # ========================================================
    # INDIVIDUAL REPORT ROUTES
    # Transaction, Inventory and Management Reports
    # ========================================================

    *[
        path(
            f"{report.key}/",
            views.report_detail,
            {"key": report.key},
            name=f"reports_{report.key.replace('-', '_')}",
        )
        for report in REPORTS
    ],

    # ========================================================
    # REPORT DETAILS
    # ========================================================

    path(
        "<slug:key>/",
        views.report_detail,
        name="reports_detail",
    ),

    # ========================================================
    # REPORT DATA
    # ========================================================

    path(
        "<slug:key>/data/",
        views.report_data,
        name="reports_data",
    ),

    # ========================================================
    # REPORT EXPORT — EXCEL / PDF
    # ========================================================

    path(
        "<slug:key>/export/<slug:format>/",
        views.report_export,
        name="reports_export",
    ),
]