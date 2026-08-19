from django.urls import path

from . import views


urlpatterns = [
    # =========================================================
    # SINGLE DASHBOARD PAGE
    # =========================================================
    path(
        "",
        views.dashboard_index,
        name="dashboard",
    ),

    # =========================================================
    # FULL DASHBOARD DATA
    # ADMIN / SUPERUSER ONLY
    # =========================================================
    path(
        "api/overview/",
        views.dashboard_overview_api,
        name="dashboard_overview_api",
    ),

    # =========================================================
    # LIVE EMPLOYEES
    # ADMIN / SUPERUSER ONLY
    # =========================================================
    path(
        "api/live-employees/",
        views.dashboard_live_employees_api,
        name="dashboard_live_employees_api",
    ),

    # =========================================================
    # MICROSOFT-STYLE FULL-DAY LEAVE CALENDAR
    # ALL AUTHENTICATED USERS
    # =========================================================
    path(
        "api/calendar/",
        views.dashboard_calendar_api,
        name="dashboard_calendar_api",
    ),
]