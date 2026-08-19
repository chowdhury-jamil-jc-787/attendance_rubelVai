from datetime import date

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET

from .services import (
    get_dashboard_snapshot,
    get_leave_calendar,
    get_live_employees,
)


# ============================================================
# ACCESS
# ============================================================


def user_can_view_full_dashboard(user):
    """
    Full dashboard access is available only to:

    - Django superusers
    - Users with accounts.view_admin_dashboard permission
    """

    return bool(
        user.is_authenticated
        and (
            user.is_superuser
            or user.has_perm(
                "accounts.view_admin_dashboard"
            )
        )
    )


# ============================================================
# MAIN DASHBOARD PAGE
# ============================================================


@login_required
def dashboard_index(request):
    """
    Single dashboard page for every authenticated user.

    Superuser / Admin:
        Full dynamic dashboard + leave calendar.

    Other users:
        Microsoft-style approved full-day leave calendar only.
    """

    user = request.user

    can_view_full_dashboard = (
        user_can_view_full_dashboard(user)
    )

    if can_view_full_dashboard:
        page_heading = "Dashboard"

        page_description = (
            "Company finance, workforce, attendance, payroll, "
            "operations and leave overview."
        )

    else:
        page_heading = "Leave Calendar"

        page_description = (
            "View approved full-day employee leave schedules."
        )

    full_name = (
        user.get_full_name()
        or ""
    ).strip()

    dashboard_user_name = (
        full_name
        or user.username
    )

    context = {
        "can_view_full_dashboard": (
            can_view_full_dashboard
        ),

        "calendar_only": (
            not can_view_full_dashboard
        ),

        "page_heading": (
            page_heading
        ),

        "page_description": (
            page_description
        ),

        "dashboard_user": (
            user
        ),

        "dashboard_user_name": (
            dashboard_user_name
        ),
    }

    return render(
        request,
        "backend/dashboard/index.html",
        context,
    )


# ============================================================
# FULL DASHBOARD OVERVIEW API
# ============================================================


@login_required
@require_GET
def dashboard_overview_api(request):
    """
    Complete Admin/Super Admin dashboard snapshot.

    Returns:
        - Finance KPIs
        - Workforce KPIs
        - Organisation KPIs
        - Live employees
        - Money trend
        - Payroll trend
        - Factory distribution
        - Recent transactions

    Normal users cannot access this endpoint.
    """

    if not user_can_view_full_dashboard(
        request.user
    ):
        return JsonResponse(
            {
                "success": False,
                "message": (
                    "You do not have permission "
                    "to view dashboard data."
                ),
            },
            status=403,
        )

    try:
        data = (
            get_dashboard_snapshot()
        )

        return JsonResponse(
            {
                "success": True,
                "data": data,
            }
        )

    except Exception as exc:
        return JsonResponse(
            {
                "success": False,
                "message": (
                    "Unable to load dashboard data."
                ),
                "error": str(exc)
                if request.user.is_superuser
                else "",
            },
            status=500,
        )


# ============================================================
# LIVE EMPLOYEES API
# ============================================================


@login_required
@require_GET
def dashboard_live_employees_api(request):
    """
    Live employees endpoint.

    Used separately so the live employee section can refresh
    frequently without reloading finance charts and other
    dashboard data.

    Admin/Super Admin only.
    """

    if not user_can_view_full_dashboard(
        request.user
    ):
        return JsonResponse(
            {
                "success": False,
                "message": (
                    "You do not have permission "
                    "to view live employee data."
                ),
            },
            status=403,
        )

    try:
        employees = (
            get_live_employees()
        )

        return JsonResponse(
            {
                "success": True,
                "count": len(
                    employees
                ),
                "employees": (
                    employees
                ),
            }
        )

    except Exception as exc:
        return JsonResponse(
            {
                "success": False,
                "message": (
                    "Unable to load live employees."
                ),
                "error": str(exc)
                if request.user.is_superuser
                else "",
            },
            status=500,
        )


# ============================================================
# LEAVE CALENDAR API
# ============================================================


@login_required
@require_GET
def dashboard_calendar_api(request):
    """
    Microsoft-style leave calendar API.

    Available to every authenticated user.

    Only approved FULL-DAY leave records are returned.

    Example:

        /dashboard/api/calendar/
            ?start=2026-08-01
            &end=2026-08-31
    """

    start_text = (
        request.GET.get(
            "start",
            ""
        )
        or ""
    ).strip()

    end_text = (
        request.GET.get(
            "end",
            ""
        )
        or ""
    ).strip()

    # --------------------------------------------------------
    # REQUIRE START AND END DATES
    # --------------------------------------------------------

    if not start_text or not end_text:
        return JsonResponse(
            {
                "success": False,
                "message": (
                    "Both start and end dates are required."
                ),
            },
            status=400,
        )

    # --------------------------------------------------------
    # PARSE YYYY-MM-DD
    # --------------------------------------------------------

    try:
        start_date = (
            date.fromisoformat(
                start_text
            )
        )

        end_date = (
            date.fromisoformat(
                end_text
            )
        )

    except ValueError:
        return JsonResponse(
            {
                "success": False,
                "message": (
                    "Invalid date format. "
                    "Use YYYY-MM-DD."
                ),
            },
            status=400,
        )

    # --------------------------------------------------------
    # VALIDATE DATE ORDER
    # --------------------------------------------------------

    if start_date > end_date:
        return JsonResponse(
            {
                "success": False,
                "message": (
                    "Start date cannot be after end date."
                ),
            },
            status=400,
        )

    # --------------------------------------------------------
    # PREVENT HUGE CALENDAR QUERIES
    #
    # 93 days comfortably supports monthly calendar grids,
    # including previous/next month overflow dates.
    # --------------------------------------------------------

    total_days = (
        end_date - start_date
    ).days + 1

    if total_days > 93:
        return JsonResponse(
            {
                "success": False,
                "message": (
                    "Calendar date range cannot "
                    "exceed 93 days."
                ),
            },
            status=400,
        )

    # --------------------------------------------------------
    # LOAD APPROVED FULL-DAY LEAVE
    # --------------------------------------------------------

    try:
        calendar_rows = (
            get_leave_calendar(
                start_date=start_date,
                end_date=end_date,
            )
        )

        total_leave_entries = sum(
            row.get(
                "count",
                0,
            )
            for row in calendar_rows
        )

        return JsonResponse(
            {
                "success": True,

                "range": {
                    "start": (
                        start_date.isoformat()
                    ),
                    "end": (
                        end_date.isoformat()
                    ),
                },

                "leave_type": (
                    "full_day"
                ),

                "total_leave_entries": (
                    total_leave_entries
                ),

                "days": (
                    calendar_rows
                ),
            }
        )

    except Exception as exc:
        return JsonResponse(
            {
                "success": False,
                "message": (
                    "Unable to load leave calendar."
                ),
                "error": str(exc)
                if request.user.is_superuser
                else "",
            },
            status=500,
        )