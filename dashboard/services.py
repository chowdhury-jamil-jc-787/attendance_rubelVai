from calendar import month_abbr
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal

from dateutil.relativedelta import relativedelta

from django.contrib.auth.models import Group
from django.db.models import (
    Case,
    Count,
    DecimalField,
    F,
    Sum,
    Value,
    When,
)
from django.db.models.functions import (
    Coalesce,
    TruncMonth,
)
from django.utils import timezone

from attendance.views import build_grouped_rows
from leave_management.models import LeaveApplicationDate
from profiles.models import Department, Factory, Profile
from salary_management.models import (
    CompanyWallet,
    CompanyWalletTransaction,
    EmployeeWallet,
    MonthlySalarySheet,
    PayrollBatch,
)
from shifts.models import Shift


ZERO_DECIMAL = Decimal("0.00")


# ============================================================
# COMMON
# ============================================================


def decimal_value(value):
    if value is None:
        return ZERO_DECIMAL

    if isinstance(value, Decimal):
        return value

    return Decimal(str(value))


def money_string(value):
    return f"{decimal_value(value):.2f}"


def get_today():
    return timezone.localdate()


def get_month_start(value=None):
    value = value or get_today()

    return value.replace(day=1)


def get_next_month_start(value=None):
    return (
        get_month_start(value)
        + relativedelta(months=1)
    )


def get_year_start(value=None):
    value = value or get_today()

    return date(
        value.year,
        1,
        1,
    )


def get_user_display_name(user):
    if not user:
        return "-"

    full_name = (
        user.get_full_name()
        or ""
    ).strip()

    if full_name:
        return full_name

    first_name = (
        getattr(
            user,
            "first_name",
            "",
        )
        or ""
    ).strip()

    if first_name:
        return first_name

    return (
        getattr(
            user,
            "username",
            "",
        )
        or "-"
    )


# ============================================================
# ATTENDANCE
#
# IMPORTANT:
# Reuse the real attendance engine instead of creating another
# attendance calculation inside the dashboard.
# ============================================================


def build_dashboard_attendance_filters(
    start_date,
    end_date,
):
    return {
        "search": "",
        "employee": "",
        "single_date": (
            start_date
            if start_date == end_date
            else None
        ),
        "start_date": start_date,
        "end_date": end_date,
        "quick": "",
        "month": (
            start_date.month
            if (
                start_date.year == end_date.year
                and start_date.month == end_date.month
            )
            else None
        ),
        "year": start_date.year,
        "shift": "",
        "factory": "",
        "factory_category": "",
        "factory_no": "",
        "date_range_label": "",
    }


def row_is_active_employee(row):
    user = row.get("user")
    profile = row.get("profile")

    if not user:
        return False

    if not user.is_active:
        return False

    if not profile:
        return False

    if not profile.is_active:
        return False

    return True


def live_row_sort_value(row):
    row_date = row.get("date")
    login_time = row.get("login_time")

    if not row_date:
        row_date = date.min

    if not login_time:
        return datetime.combine(
            row_date,
            datetime.min.time(),
        )

    return datetime.combine(
        row_date,
        login_time,
    )


def build_workforce_state(today=None):
    """
    Build today's dashboard workforce state using the exact attendance
    engine already used by the Attendance Management page.

    Dashboard rules:

    Present Today:
        Employee has a real attendance session today, including employees
        who are still live/pending logout.

    Live Now:
        Attendance status is Pending:
            login exists
            logout has not yet been resolved

        A cross-midnight shift that started yesterday is also considered
        live if it is still Pending.

    Leave Today:
        Approved full-day leave only.
        Attendance takes priority if someone attends despite approved leave.

    Absent Today:
        Active employee who is:
            not present
            not live
            not on approved leave
    """

    today = today or get_today()

    yesterday = (
        today
        - timedelta(days=1)
    )

    filters = (
        build_dashboard_attendance_filters(
            start_date=yesterday,
            end_date=today,
        )
    )

    attendance_rows = (
        build_grouped_rows(
            filters
        )
    )

    active_profiles = (
        Profile.objects
        .select_related(
            "user",
        )
        .filter(
            is_active=True,
            user__is_active=True,
        )
    )

    active_user_ids = set(
        active_profiles.values_list(
            "user_id",
            flat=True,
        )
    )

    crossing_shift_ids = set(
        Shift.objects
        .filter(
            crosses_midnight=True,
        )
        .values_list(
            "id",
            flat=True,
        )
    )

    attended_today_user_ids = set()
    completed_today_user_ids = set()

    live_row_by_user = {}

    for row in attendance_rows:
        if not row_is_active_employee(row):
            continue

        user = row.get("user")

        if not user:
            continue

        user_id = user.id

        if user_id not in active_user_ids:
            continue

        row_date = row.get("date")
        status = row.get("status")
        shift_id = row.get("shift_id")

        # ----------------------------------------------------
        # ANY ATTENDANCE TODAY
        # ----------------------------------------------------

        if (
            row_date == today
            and status in {
                "Present",
                "Pending",
            }
        ):
            attended_today_user_ids.add(
                user_id
            )

        # ----------------------------------------------------
        # COMPLETED ATTENDANCE TODAY
        # ----------------------------------------------------

        if (
            row_date == today
            and status == "Present"
        ):
            completed_today_user_ids.add(
                user_id
            )

        # ----------------------------------------------------
        # LIVE SESSION
        # ----------------------------------------------------

        is_today_pending = (
            row_date == today
            and status == "Pending"
        )

        is_previous_night_pending = (
            row_date == yesterday
            and status == "Pending"
            and shift_id in crossing_shift_ids
        )

        if not (
            is_today_pending
            or is_previous_night_pending
        ):
            continue

        existing = live_row_by_user.get(
            user_id
        )

        if (
            existing is None
            or live_row_sort_value(row)
            > live_row_sort_value(existing)
        ):
            live_row_by_user[
                user_id
            ] = row

    live_user_ids = set(
        live_row_by_user.keys()
    )

    # Cross-midnight staff who started yesterday are working today.
    present_user_ids = (
        attended_today_user_ids
        | live_user_ids
    )

    # --------------------------------------------------------
    # APPROVED FULL-DAY LEAVE
    # --------------------------------------------------------

    approved_leave_user_ids = set(
        LeaveApplicationDate.objects
        .filter(
            leave_date=today,
            status=(
                LeaveApplicationDate
                .STATUS_APPROVED
            ),
            leave_application__employee_id__in=(
                active_user_ids
            ),
            leave_application__employee__is_active=True,
        )
        .values_list(
            "leave_application__employee_id",
            flat=True,
        )
        .distinct()
    )

    # Attendance wins when employee attends despite approved leave.
    leave_user_ids = (
        approved_leave_user_ids
        - present_user_ids
    )

    absent_user_ids = (
        active_user_ids
        - present_user_ids
        - leave_user_ids
    )

    live_rows = list(
        live_row_by_user.values()
    )

    live_rows.sort(
        key=live_row_sort_value,
        reverse=True,
    )

    return {
        "today": today,
        "active_user_ids": active_user_ids,
        "present_user_ids": present_user_ids,
        "completed_today_user_ids": completed_today_user_ids,
        "live_user_ids": live_user_ids,
        "leave_user_ids": leave_user_ids,
        "absent_user_ids": absent_user_ids,
        "live_rows": live_rows,
    }


def workforce_summary_from_state(state):
    return {
        "total_employees": len(
            state["active_user_ids"]
        ),
        "present_today": len(
            state["present_user_ids"]
        ),
        "completed_today": len(
            state["completed_today_user_ids"]
        ),
        "live_now": len(
            state["live_user_ids"]
        ),
        "leave_today": len(
            state["leave_user_ids"]
        ),
        "absent_today": len(
            state["absent_user_ids"]
        ),
    }


def get_workforce_summary(today=None):
    state = build_workforce_state(
        today=today
    )

    return workforce_summary_from_state(
        state
    )


def serialize_live_employees(state):
    today = state["today"]

    result = []

    for row in state["live_rows"]:
        user = row.get("user")
        profile = row.get("profile")

        if not user:
            continue

        factory_display = (
            row.get(
                "factory_display",
                "",
            )
            or "-"
        )

        department_display = "-"

        if (
            profile
            and getattr(
                profile,
                "department",
                None,
            )
        ):
            department_display = (
                profile
                .department
                .department_name
            )

        login_time = (
            row.get(
                "login_time"
            )
        )

        login_date = (
            row.get(
                "date"
            )
        )

        result.append(
            {
                "user_id": user.id,
                "name": (
                    get_user_display_name(
                        user
                    )
                ),
                "username": (
                    user.username
                ),
                "machine_name": (
                    row.get(
                        "machine_name",
                        "",
                    )
                    or ""
                ),
                "enrollid": (
                    row.get(
                        "enrollid"
                    )
                ),
                "device_id": (
                    row.get(
                        "device_id",
                        "-"
                    )
                ),
                "factory": (
                    factory_display
                ),
                "department": (
                    department_display
                ),
                "shift": (
                    row.get(
                        "shift_name",
                        "Not Assigned",
                    )
                    or "Not Assigned"
                ),
                "login_time": (
                    login_time.strftime(
                        "%I:%M %p"
                    )
                    if login_time
                    else "-"
                ),
                "login_date": (
                    login_date.isoformat()
                    if login_date
                    else ""
                ),
                "login_date_display": (
                    "Today"
                    if login_date == today
                    else (
                        login_date.strftime(
                            "%d %b"
                        )
                        if login_date
                        else ""
                    )
                ),
                "status": "live",
            }
        )

    return result


def get_live_employees(today=None):
    state = build_workforce_state(
        today=today
    )

    return serialize_live_employees(
        state
    )


# ============================================================
# ORGANISATION
# ============================================================


def get_organisation_summary():
    active_profiles = (
        Profile.objects
        .filter(
            is_active=True,
            user__is_active=True,
        )
    )

    return {
        "total_employees": (
            active_profiles.count()
        ),

        "total_factories": (
            Factory.objects
            .filter(
                factory_status=(
                    Factory.STATUS_ACTIVE
                )
            )
            .count()
        ),

        "total_departments": (
            Department.objects
            .filter(
                department_status=(
                    Department.STATUS_ACTIVE
                )
            )
            .count()
        ),

        "total_shifts": (
            Shift.objects
            .filter(
                is_active=True,
            )
            .count()
        ),

        "total_roles": (
            Group.objects.count()
        ),
    }


# ============================================================
# FINANCE
# ============================================================


def get_finance_summary(today=None):
    today = today or get_today()

    month_start = get_month_start(
        today
    )

    next_month_start = (
        get_next_month_start(
            today
        )
    )

    year_start = get_year_start(
        today
    )

    money_field = DecimalField(
        max_digits=18,
        decimal_places=2,
    )

    # --------------------------------------------------------
    # COMPANY WALLET
    # --------------------------------------------------------

    company_wallet_totals = (
        CompanyWallet.objects
        .filter(
            is_active=True,
        )
        .aggregate(
            current_balance=Coalesce(
                Sum(
                    "current_balance"
                ),
                Value(
                    ZERO_DECIMAL
                ),
                output_field=money_field,
            ),

            total_in=Coalesce(
                Sum(
                    "total_in"
                ),
                Value(
                    ZERO_DECIMAL
                ),
                output_field=money_field,
            ),

            total_out=Coalesce(
                Sum(
                    "total_out"
                ),
                Value(
                    ZERO_DECIMAL
                ),
                output_field=money_field,
            ),
        )
    )

    # --------------------------------------------------------
    # CURRENT MONTH
    # --------------------------------------------------------

    month_transactions = (
        CompanyWalletTransaction.objects
        .filter(
            created_at__date__gte=(
                month_start
            ),
            created_at__date__lt=(
                next_month_start
            ),
        )
        .aggregate(
            money_in=Coalesce(
                Sum(
                    Case(
                        When(
                            direction="in",
                            then=F("amount"),
                        ),
                        default=Value(
                            ZERO_DECIMAL
                        ),
                        output_field=money_field,
                    )
                ),
                Value(
                    ZERO_DECIMAL
                ),
                output_field=money_field,
            ),

            money_out=Coalesce(
                Sum(
                    Case(
                        When(
                            direction="out",
                            then=F("amount"),
                        ),
                        default=Value(
                            ZERO_DECIMAL
                        ),
                        output_field=money_field,
                    )
                ),
                Value(
                    ZERO_DECIMAL
                ),
                output_field=money_field,
            ),
        )
    )

    # --------------------------------------------------------
    # YEAR TO DATE EXPENSE
    # --------------------------------------------------------

    year_expense = (
        CompanyWalletTransaction.objects
        .filter(
            direction="out",
            created_at__date__gte=(
                year_start
            ),
            created_at__date__lte=(
                today
            ),
        )
        .aggregate(
            total=Coalesce(
                Sum("amount"),
                Value(
                    ZERO_DECIMAL
                ),
                output_field=money_field,
            )
        )
        .get(
            "total",
            ZERO_DECIMAL,
        )
    )

    # --------------------------------------------------------
    # EMPLOYEE WALLET BALANCE
    # --------------------------------------------------------

    employee_wallet_balance = (
        EmployeeWallet.objects
        .aggregate(
            total=Coalesce(
                Sum(
                    "current_balance"
                ),
                Value(
                    ZERO_DECIMAL
                ),
                output_field=money_field,
            )
        )
        .get(
            "total",
            ZERO_DECIMAL,
        )
    )

    # --------------------------------------------------------
    # PAYROLL
    # --------------------------------------------------------

    payroll_batch = (
        PayrollBatch.objects
        .filter(
            year=today.year,
            month=today.month,
        )
        .first()
    )

    approved_payroll = ZERO_DECIMAL

    if (
        payroll_batch
        and payroll_batch.is_final_approved
    ):
        approved_payroll = (
            payroll_batch
            .approved_total_final_salary
        )

    projected_payroll = (
        MonthlySalarySheet.objects
        .filter(
            year=today.year,
            month=today.month,
        )
        .aggregate(
            total=Coalesce(
                Sum(
                    "final_salary"
                ),
                Value(
                    ZERO_DECIMAL
                ),
                output_field=money_field,
            )
        )
        .get(
            "total",
            ZERO_DECIMAL,
        )
    )

    return {
        "total_company_money": money_string(
            company_wallet_totals.get(
                "current_balance"
            )
        ),

        "total_company_money_in": money_string(
            company_wallet_totals.get(
                "total_in"
            )
        ),

        "total_company_money_out": money_string(
            company_wallet_totals.get(
                "total_out"
            )
        ),

        "this_month_money_in": money_string(
            month_transactions.get(
                "money_in"
            )
        ),

        "this_month_expense": money_string(
            month_transactions.get(
                "money_out"
            )
        ),

        "year_to_date_expense": money_string(
            year_expense
        ),

        "employee_wallet_balance": money_string(
            employee_wallet_balance
        ),

        "this_month_payroll": money_string(
            approved_payroll
        ),

        "this_month_projected_payroll": money_string(
            projected_payroll
        ),

        "payroll_status": (
            payroll_batch.status
            if payroll_batch
            else "not_generated"
        ),

        "payroll_status_display": (
            payroll_batch
            .get_status_display()
            if payroll_batch
            else "Not Generated"
        ),

        "payroll_employee_count": (
            payroll_batch
            .approved_employee_count
            if payroll_batch
            else 0
        ),
    }


# ============================================================
# LEAVE CALENDAR
# ============================================================


def get_leave_calendar(
    start_date,
    end_date,
):
    if (
        not start_date
        or not end_date
        or start_date > end_date
    ):
        return []

    leave_rows = (
        LeaveApplicationDate.objects
        .select_related(
            "leave_application",
            "leave_application__employee",
        )
        .filter(
            leave_date__gte=start_date,
            leave_date__lte=end_date,
            status=(
                LeaveApplicationDate
                .STATUS_APPROVED
            ),
            leave_application__employee__is_active=True,
        )
        .order_by(
            "leave_date",
            "leave_application__employee__first_name",
            "leave_application__employee__last_name",
            "leave_application__employee__username",
        )
    )

    calendar_data = defaultdict(
        list
    )

    for leave_date in leave_rows:
        employee = (
            leave_date
            .leave_application
            .employee
        )

        calendar_data[
            leave_date.leave_date
        ].append(
            {
                "user_id": (
                    employee.id
                ),

                "name": (
                    get_user_display_name(
                        employee
                    )
                ),

                "username": (
                    employee.username
                ),

                "leave_type": (
                    "full_day"
                ),
            }
        )

    result = []

    for leave_day in sorted(
        calendar_data.keys()
    ):
        employees = (
            calendar_data[
                leave_day
            ]
        )

        result.append(
            {
                "date": (
                    leave_day.isoformat()
                ),

                "count": (
                    len(employees)
                ),

                "employees": (
                    employees
                ),
            }
        )

    return result


# ============================================================
# MONEY TREND
# ============================================================


def get_money_trend(
    months=12,
    today=None,
):
    today = today or get_today()

    months = max(
        1,
        min(
            int(months or 12),
            24,
        ),
    )

    current_month = (
        get_month_start(
            today
        )
    )

    first_month = (
        current_month
        - relativedelta(
            months=(
                months - 1
            )
        )
    )

    money_field = DecimalField(
        max_digits=18,
        decimal_places=2,
    )

    query_rows = (
        CompanyWalletTransaction.objects
        .filter(
            created_at__date__gte=(
                first_month
            )
        )
        .annotate(
            period=TruncMonth(
                "created_at"
            )
        )
        .values(
            "period"
        )
        .annotate(
            money_in=Coalesce(
                Sum(
                    Case(
                        When(
                            direction="in",
                            then=F("amount"),
                        ),
                        default=Value(
                            ZERO_DECIMAL
                        ),
                        output_field=money_field,
                    )
                ),
                Value(
                    ZERO_DECIMAL
                ),
                output_field=money_field,
            ),

            money_out=Coalesce(
                Sum(
                    Case(
                        When(
                            direction="out",
                            then=F("amount"),
                        ),
                        default=Value(
                            ZERO_DECIMAL
                        ),
                        output_field=money_field,
                    )
                ),
                Value(
                    ZERO_DECIMAL
                ),
                output_field=money_field,
            ),
        )
        .order_by(
            "period"
        )
    )

    query_map = {}

    for row in query_rows:
        period = row.get(
            "period"
        )

        if not period:
            continue

        query_map[
            (
                period.year,
                period.month,
            )
        ] = row

    result = []

    month_value = first_month

    while month_value <= current_month:
        row = query_map.get(
            (
                month_value.year,
                month_value.month,
            ),
            {},
        )

        result.append(
            {
                "year": (
                    month_value.year
                ),

                "month": (
                    month_value.month
                ),

                "label": (
                    f"{month_abbr[month_value.month]} "
                    f"{month_value.year}"
                ),

                "money_in": money_string(
                    row.get(
                        "money_in"
                    )
                ),

                "money_out": money_string(
                    row.get(
                        "money_out"
                    )
                ),
            }
        )

        month_value = (
            month_value
            + relativedelta(
                months=1
            )
        )

    return result


# ============================================================
# PAYROLL TREND
# ============================================================


def get_payroll_trend(
    months=12,
    today=None,
):
    today = today or get_today()

    months = max(
        1,
        min(
            int(months or 12),
            24,
        ),
    )

    current_month = (
        get_month_start(
            today
        )
    )

    first_month = (
        current_month
        - relativedelta(
            months=(
                months - 1
            )
        )
    )

    batches = (
        PayrollBatch.objects
        .filter(
            year__gte=(
                first_month.year
            )
        )
        .values(
            "year",
            "month",
            "status",
            "approved_total_final_salary",
        )
    )

    batch_map = {
        (
            row["year"],
            row["month"],
        ): row
        for row in batches
    }

    result = []

    month_value = first_month

    while month_value <= current_month:
        batch = batch_map.get(
            (
                month_value.year,
                month_value.month,
            )
        )

        amount = ZERO_DECIMAL
        status = "not_generated"

        if batch:
            status = (
                batch.get(
                    "status"
                )
                or "draft"
            )

            if status in {
                "approved",
                "wallet_posted",
                "closed",
            }:
                amount = decimal_value(
                    batch.get(
                        "approved_total_final_salary"
                    )
                )

        result.append(
            {
                "year": (
                    month_value.year
                ),

                "month": (
                    month_value.month
                ),

                "label": (
                    f"{month_abbr[month_value.month]} "
                    f"{month_value.year}"
                ),

                "amount": money_string(
                    amount
                ),

                "status": status,
            }
        )

        month_value = (
            month_value
            + relativedelta(
                months=1
            )
        )

    return result


# ============================================================
# FACTORY DISTRIBUTION
# ============================================================


def get_factory_distribution():
    rows = (
        Profile.objects
        .filter(
            is_active=True,
            user__is_active=True,
        )
        .values(
            "factory_id",
            "factory__factory_name",
            "factory__factory_no",
        )
        .annotate(
            employee_count=Count(
                "id"
            )
        )
        .order_by(
            "-employee_count",
            "factory__factory_name",
            "factory__factory_no",
        )
    )

    result = []

    for row in rows:
        factory_name = (
            row.get(
                "factory__factory_name"
            )
        )

        factory_no = (
            row.get(
                "factory__factory_no"
            )
        )

        if factory_name:
            label = factory_name

            if factory_no:
                label = (
                    f"{factory_name} - "
                    f"{factory_no}"
                )
        else:
            label = "Not Assigned"

        result.append(
            {
                "factory_id": (
                    row.get(
                        "factory_id"
                    )
                ),

                "factory": label,

                "employees": (
                    row.get(
                        "employee_count"
                    )
                    or 0
                ),
            }
        )

    return result


# ============================================================
# RECENT COMPANY TRANSACTIONS
# ============================================================


def get_recent_company_transactions(
    limit=10,
):
    limit = max(
        1,
        min(
            int(limit or 10),
            50,
        ),
    )

    transactions = (
        CompanyWalletTransaction.objects
        .select_related(
            "employee",
        )
        .order_by(
            "-created_at"
        )[:limit]
    )

    result = []

    for transaction in transactions:
        created_at = (
            timezone.localtime(
                transaction.created_at
            )
        )

        result.append(
            {
                "id": (
                    transaction.id
                ),

                "type": (
                    transaction
                    .get_transaction_type_display()
                ),

                "direction": (
                    transaction.direction
                ),

                "amount": money_string(
                    transaction.amount
                ),

                "balance_after": money_string(
                    transaction.balance_after
                ),

                "employee": (
                    get_user_display_name(
                        transaction.employee
                    )
                    if transaction.employee
                    else "-"
                ),

                "date": (
                    created_at.strftime(
                        "%d %b %Y"
                    )
                ),

                "time": (
                    created_at.strftime(
                        "%I:%M %p"
                    )
                ),
            }
        )

    return result


# ============================================================
# COMPLETE SNAPSHOT
# ============================================================


def get_dashboard_snapshot():
    today = get_today()

    workforce_state = (
        build_workforce_state(
            today=today
        )
    )

    return {
        "today": (
            today.isoformat()
        ),

        "today_display": (
            today.strftime(
                "%d %B %Y"
            )
        ),

        "generated_at": (
            timezone.localtime(
                timezone.now()
            ).isoformat()
        ),

        "finance": (
            get_finance_summary(
                today=today
            )
        ),

        "workforce": (
            workforce_summary_from_state(
                workforce_state
            )
        ),

        "organisation": (
            get_organisation_summary()
        ),

        "live_employees": (
            serialize_live_employees(
                workforce_state
            )
        ),

        "money_trend": (
            get_money_trend(
                months=12,
                today=today,
            )
        ),

        "payroll_trend": (
            get_payroll_trend(
                months=12,
                today=today,
            )
        ),

        "factory_distribution": (
            get_factory_distribution()
        ),

        "recent_transactions": (
            get_recent_company_transactions(
                limit=10
            )
        ),
    }