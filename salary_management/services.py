from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
import calendar
import hashlib
import json

from django.db import connection, transaction, IntegrityError
from django.db.models import Min, Max, Count
from django.utils import timezone

from attendance.models import Attendance

from accounts.models import (
    AttendanceUserMap,
    UNKNOWN_DEVICE_ID,
)

from shift_assignment.models import ShiftAssignment
from leave_management.models import LeaveApplicationDate

from .models import (
    EmployeeSalary,
    PayrollBatch,
    MonthlySalarySheet,
    SalaryAuditLog,
    EmployeeWallet,
    EmployeeWalletTransaction,
    CompanyWallet,
    CompanyWalletTransaction,
)


# ============================================================
# SALARY BUSINESS RULES
# ============================================================

DAILY_EXPECTED_HOURS = Decimal("12.00")
DAILY_EXPECTED_MINUTES = 12 * 60

# ------------------------------------------------------------
# MONTHLY FREE NON-WORKING DAY RULE
#
# This implements the rule discussed:
#
#   2 leave days                     -> no deduction
#   2 absent days                    -> no deduction
#   1 leave + 1 absent               -> no deduction
#   anything above 2 combined days   -> system deduction
#
# Admin still has to review/approve the system result.
# ------------------------------------------------------------

DEFAULT_FREE_NON_WORKING_DAYS = 2


# ------------------------------------------------------------
# Late / Early deduction defaults
#
# Current business rule does not automatically deduct a fixed
# amount for late or early-out. System records them and Admin
# can review them.
# ------------------------------------------------------------

DEFAULT_LATE_DEDUCTION_PER_DAY = Decimal("0.00")
DEFAULT_EARLY_OUT_DEDUCTION_PER_DAY = Decimal("0.00")


# ------------------------------------------------------------
# Exception limits
#
# These are only automatic WARNING / EXCEPTION checks.
# They do not automatically change salary.
# ------------------------------------------------------------

HIGH_DEDUCTION_PERCENT = Decimal("30.00")


# ============================================================
# COMMON MONEY / VALUE HELPERS
# ============================================================

def money(value):
    """
    Return Decimal with exactly 2 decimal places.
    """
    if value is None:
        value = Decimal("0.00")

    if not isinstance(value, Decimal):
        value = Decimal(str(value))

    return value.quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP,
    )


def decimal_percent(
    amount,
    total,
):
    """
    Return percentage with two decimals.
    """
    amount = money(amount)
    total = money(total)

    if total <= 0:
        return Decimal("0.00")

    return money(
        (amount / total)
        * Decimal("100.00")
    )


def minutes_to_hours_decimal(minutes):
    if not minutes:
        return Decimal("0.00")

    return (
        Decimal(str(minutes))
        / Decimal("60")
    )


def format_minutes(minutes):
    if not minutes or minutes <= 0:
        return "-"

    hours = minutes // 60
    mins = minutes % 60

    if hours > 0:
        return f"{hours:02d}h {mins:02d}m"

    return f"{mins}m"


def month_range(
    year,
    month,
):
    month_days = calendar.monthrange(
        year,
        month,
    )[1]

    start_date = date(
        year,
        month,
        1,
    )

    end_date = date(
        year,
        month,
        month_days,
    )

    return (
        start_date,
        end_date,
        month_days,
    )


def combine_dt(
    date_value,
    time_value,
):
    if (
        not date_value
        or not time_value
    ):
        return None

    return datetime.combine(
        date_value,
        time_value,
    )


def calculate_duration_minutes_by_datetime(
    start_dt,
    end_dt,
):
    if (
        not start_dt
        or not end_dt
    ):
        return 0

    diff = (
        end_dt
        - start_dt
    )

    total_minutes = int(
        diff.total_seconds()
        // 60
    )

    if total_minutes < 0:
        return 0

    return total_minutes


def calculate_duration_minutes(
    start_time,
    end_time,
):
    if (
        not start_time
        or not end_time
    ):
        return 0

    start_dt = datetime.combine(
        date.today(),
        start_time,
    )

    end_dt = datetime.combine(
        date.today(),
        end_time,
    )

    return (
        calculate_duration_minutes_by_datetime(
            start_dt,
            end_dt,
        )
    )


# ============================================================
# DEVICE / ATTENDANCE IDENTITY
# ============================================================

def normalize_device_id(device_id):
    """
    Attendance identity must use:

        device_id + enrollid

    whenever device_id exists.

    This prevents two attendance machines using the same
    enroll number from being merged into one employee.
    """
    if device_id is None:
        return UNKNOWN_DEVICE_ID

    value = str(
        device_id
    ).strip()

    if not value:
        return UNKNOWN_DEVICE_ID

    return value


def normalize_enrollid(enrollid):
    if enrollid is None:
        return None

    value = str(
        enrollid
    ).strip()

    if not value:
        return None

    return value


# ============================================================
# JSON / SNAPSHOT HELPERS
# ============================================================

def json_text(value):
    """
    Stable JSON representation for audit/snapshot storage.
    """
    return json.dumps(
        value,
        default=str,
        sort_keys=True,
        separators=(
            ",",
            ":",
        ),
    )


def hash_text(value):
    """
    SHA256 fingerprint.
    """
    if value is None:
        value = ""

    if not isinstance(
        value,
        str,
    ):
        value = str(
            value
        )

    return hashlib.sha256(
        value.encode(
            "utf-8"
        )
    ).hexdigest()


def build_attendance_snapshot(summary):
    """
    Store only salary-relevant attendance information.

    This allows us to later detect:

        attendance changed
            ->
        salary calculation stale
            ->
        recalculation required
            ->
        Admin must review again
    """
    snapshot = {
        "device_id": (
            summary.get(
                "device_id"
            )
        ),

        "enrollid": (
            summary.get(
                "enrollid"
            )
        ),

        "period_start": (
            summary.get(
                "period_start"
            )
        ),

        "period_end": (
            summary.get(
                "period_end"
            )
        ),

        "effective_end_date": (
            summary.get(
                "effective_end_date"
            )
        ),

        "present_days": (
            summary.get(
                "present_days",
                0,
            )
        ),

        "leave_days": (
            summary.get(
                "leave_days",
                0,
            )
        ),

        "absent_days": (
            summary.get(
                "absent_days",
                0,
            )
        ),

        "late_days": (
            summary.get(
                "late_days",
                0,
            )
        ),

        "early_out_days": (
            summary.get(
                "early_out_days",
                0,
            )
        ),

        "worked_minutes": (
            summary.get(
                "worked_minutes",
                0,
            )
        ),

        "expected_work_minutes": (
            summary.get(
                "expected_work_minutes",
                0,
            )
        ),

        "less_work_minutes": (
            summary.get(
                "less_work_minutes",
                0,
            )
        ),

        "pending_attendance_dates": (
            summary.get(
                "pending_attendance_dates",
                [],
            )
        ),

        "pending_leave_dates": (
            summary.get(
                "pending_leave_dates",
                [],
            )
        ),

        "missing_shift_dates": (
            summary.get(
                "missing_shift_dates",
                [],
            )
        ),
    }

    text = json_text(
        snapshot
    )

    return (
        text,
        hash_text(
            text
        ),
    )


# ============================================================
# AUDIT LOG
# ============================================================

def create_salary_audit_log(
    action,
    created_by=None,
    payroll_batch=None,
    salary_sheet=None,
    employee_salary=None,
    employee=None,
    old_values=None,
    new_values=None,
    reason=None,
):
    """
    Permanent payroll audit history.

    Audit failure should not silently disappear because salary
    is financial data.
    """
    if (
        employee is None
        and salary_sheet is not None
    ):
        employee = (
            salary_sheet.employee
        )

    if (
        employee is None
        and employee_salary is not None
    ):
        employee = (
            employee_salary.employee
        )

    return SalaryAuditLog.objects.create(
        payroll_batch=payroll_batch,
        salary_sheet=salary_sheet,
        employee_salary=employee_salary,
        employee=employee,
        action=action,
        old_values=(
            json_text(
                old_values
            )
            if old_values is not None
            else ""
        ),
        new_values=(
            json_text(
                new_values
            )
            if new_values is not None
            else ""
        ),
        reason=reason,
        created_by=created_by,
    )


# ============================================================
# SHIFT HELPERS
# ============================================================

def get_default_employee_shift(employee):
    """
    Use Profile.shift as permanent/default shift where available.
    """
    try:
        profile = employee.profile
    except Exception:
        profile = None

    if not profile:
        return None

    shift = getattr(
        profile,
        "shift",
        None,
    )

    if (
        shift
        and getattr(
            shift,
            "is_active",
            True,
        )
    ):
        return shift

    return None


def calculate_late_early(
    row_date,
    login_time,
    logout_date,
    logout_time,
    shift,
):
    late_minutes = 0
    early_out_minutes = 0

    if not shift:
        return (
            late_minutes,
            early_out_minutes,
        )

    # --------------------------------------------------------
    # LATE
    # --------------------------------------------------------

    if (
        login_time
        and getattr(
            shift,
            "login_end",
            None,
        )
    ):
        login_dt = combine_dt(
            row_date,
            login_time,
        )

        allowed_login_dt = combine_dt(
            row_date,
            shift.login_end,
        )

        if (
            login_dt
            and allowed_login_dt
            and login_dt
            > allowed_login_dt
        ):
            late_minutes = int(
                (
                    login_dt
                    - allowed_login_dt
                ).total_seconds()
                // 60
            )

    # --------------------------------------------------------
    # EARLY OUT
    # --------------------------------------------------------

    if (
        logout_time
        and logout_date
        and getattr(
            shift,
            "logout_start",
            None,
        )
    ):
        logout_dt = combine_dt(
            logout_date,
            logout_time,
        )

        expected_logout_date = (
            row_date
        )

        if getattr(
            shift,
            "crosses_midnight",
            False,
        ):
            expected_logout_date = (
                row_date
                + timedelta(
                    days=1
                )
            )

        allowed_logout_dt = combine_dt(
            expected_logout_date,
            shift.logout_start,
        )

        if (
            logout_dt
            and allowed_logout_dt
            and logout_dt
            < allowed_logout_dt
        ):
            early_out_minutes = int(
                (
                    allowed_logout_dt
                    - logout_dt
                ).total_seconds()
                // 60
            )

    return (
        late_minutes,
        early_out_minutes,
    )


# ============================================================
# RAW ATTENDANCE LOADING
# ============================================================

def get_employee_raw_attendance(
    employee_map,
    start_date,
    end_date,
):
    """
    Load attendance using real machine identity:

        device_id + enrollid

    Attendance.deviceid exists in the database but is not exposed
    by the Django Attendance model, therefore raw SQL is required.

    Query one extra day so night shifts can use the next day's
    checkout punch.
    """
    if not employee_map:
        return {}

    enrollid = normalize_enrollid(
        employee_map.enrollid
    )

    if enrollid is None:
        return {}

    device_id = normalize_device_id(
        getattr(
            employee_map,
            "device_id",
            UNKNOWN_DEVICE_ID,
        )
    )

    table_name = (
        connection.ops.quote_name(
            Attendance._meta.db_table
        )
    )

    query_end_date = (
        end_date
        + timedelta(
            days=1
        )
    )

    params = [
        enrollid,
        start_date,
        query_end_date,
    ]

    query = f"""
        SELECT
            deviceid,
            enrollid,
            `date`,
            MIN(`time`) AS login_time,
            MAX(`time`) AS logout_time,
            COUNT(id) AS total_punches
        FROM {table_name}
        WHERE enrollid = %s
          AND `date` >= %s
          AND `date` <= %s
    """

    # --------------------------------------------------------
    # Only filter by device when map has a real device ID.
    #
    # Old mappings may not have a device_id. In that case we
    # preserve backward compatibility and use enrollid only.
    # --------------------------------------------------------

    if (
        device_id
        != UNKNOWN_DEVICE_ID
    ):
        query += """
          AND (
              CAST(deviceid AS CHAR) = %s
          )
        """

        params.append(
            device_id
        )

    query += """
        GROUP BY
            deviceid,
            enrollid,
            `date`
        ORDER BY
            `date`
    """

    with connection.cursor() as cursor:
        cursor.execute(
            query,
            params,
        )

        rows = cursor.fetchall()

    attendance = {}

    for row in rows:
        (
            raw_device_id,
            raw_enrollid,
            attendance_date,
            login_time,
            logout_time,
            total_punches,
        ) = row

        attendance[
            attendance_date
        ] = {
            "device_id": (
                normalize_device_id(
                    raw_device_id
                )
            ),

            "enrollid": (
                normalize_enrollid(
                    raw_enrollid
                )
            ),

            "date": (
                attendance_date
            ),

            "login_time": (
                login_time
            ),

            "logout_time": (
                logout_time
            ),

            "total_punches": (
                total_punches
                or 0
            ),
        }

    return attendance


# ============================================================
# LEAVE HELPERS
# ============================================================

def get_employee_leave_summary(
    employee,
    start_date,
    end_date,
):
    """
    Important:

    Only APPROVED leave becomes salary leave.

    Pending leave makes payroll attendance Pending.

    Rejected leave does not count as leave and therefore the day
    may become absent when no valid attendance exists.
    """
    leave_rows = list(
        LeaveApplicationDate.objects
        .filter(
            leave_application__employee=employee,
            leave_date__gte=start_date,
            leave_date__lte=end_date,
        )
        .values(
            "leave_date",
            "status",
        )
    )

    approved_dates = set()
    pending_dates = set()
    rejected_dates = set()

    for row in leave_rows:
        leave_date = row[
            "leave_date"
        ]

        status = (
            row.get(
                "status"
            )
            or ""
        ).strip().lower()

        if status == "approved":
            approved_dates.add(
                leave_date
            )

        elif status == "pending":
            pending_dates.add(
                leave_date
            )

        elif status == "rejected":
            rejected_dates.add(
                leave_date
            )

    return {
        "approved_dates": (
            approved_dates
        ),

        "pending_dates": (
            pending_dates
        ),

        "rejected_dates": (
            rejected_dates
        ),
    }


# ============================================================
# ATTENDANCE SUMMARY
# ============================================================

def get_employee_attendance_summary(
    employee,
    year,
    month,
):
    """
    Produce salary-safe attendance summary.

    Important safety rules:

    1. Attendance identity uses device_id + enrollid.
    2. Only APPROVED leave counts as leave.
    3. Pending leave makes salary attendance Pending.
    4. One/incomplete punch makes attendance Pending.
    5. Missing attendance mapping makes attendance Pending.
    6. Missing shift makes attendance Pending because late/early
       cannot safely be validated.
    7. Future dates are ignored.
    8. Current month is considered incomplete until month end.
    9. Night shifts can use next-day checkout.
    10. System prepares data only. Admin still approves it.
    """
    start_date, end_date, month_days = (
        month_range(
            year,
            month,
        )
    )

    today = date.today()

    # --------------------------------------------------------
    # FUTURE PAYROLL MONTH
    # --------------------------------------------------------

    if start_date > today:
        return {
            "employee_map": None,
            "device_id": None,
            "enrollid": None,

            "period_start": start_date,
            "period_end": end_date,
            "effective_end_date": start_date,

            "month_days": month_days,

            "present_days": 0,
            "leave_days": 0,
            "absent_days": 0,
            "late_days": 0,
            "early_out_days": 0,

            "worked_minutes": 0,
            "expected_work_minutes": 0,
            "less_work_minutes": 0,

            "pending_attendance_dates": [],
            "pending_leave_dates": [],
            "missing_shift_dates": [],

            "is_complete": False,

            "pending_reasons": [
                "Payroll month has not started yet."
            ],
        }

    # --------------------------------------------------------
    # CURRENT MONTH
    # --------------------------------------------------------

    effective_end_date = end_date

    if (
        today.year == year
        and today.month == month
        and today < end_date
    ):
        effective_end_date = today

    try:
        employee_map = (
            AttendanceUserMap.objects
            .select_related(
                "user"
            )
            .get(
                user=employee
            )
        )

    except AttendanceUserMap.DoesNotExist:
        return {
            "employee_map": None,
            "device_id": None,
            "enrollid": None,

            "period_start": start_date,
            "period_end": end_date,
            "effective_end_date": (
                effective_end_date
            ),

            "month_days": month_days,

            "present_days": 0,
            "leave_days": 0,
            "absent_days": 0,
            "late_days": 0,
            "early_out_days": 0,

            "worked_minutes": 0,
            "expected_work_minutes": 0,
            "less_work_minutes": 0,

            "pending_attendance_dates": [],
            "pending_leave_dates": [],
            "missing_shift_dates": [],

            "is_complete": False,

            "pending_reasons": [
                (
                    "Attendance machine mapping "
                    "is missing."
                )
            ],
        }

    device_id = normalize_device_id(
        getattr(
            employee_map,
            "device_id",
            UNKNOWN_DEVICE_ID,
        )
    )

    enrollid = normalize_enrollid(
        employee_map.enrollid
    )

    raw_attendance = (
        get_employee_raw_attendance(
            employee_map=employee_map,
            start_date=start_date,
            end_date=effective_end_date,
        )
    )

    leave_summary = (
        get_employee_leave_summary(
            employee=employee,
            start_date=start_date,
            end_date=effective_end_date,
        )
    )

    approved_leave_dates = (
        leave_summary[
            "approved_dates"
        ]
    )

    pending_leave_dates = (
        leave_summary[
            "pending_dates"
        ]
    )

    assignments = (
        ShiftAssignment.objects
        .select_related(
            "shift"
        )
        .filter(
            employee=employee_map,
            shift_date__gte=start_date,
            shift_date__lte=effective_end_date,
            is_active=True,
        )
    )

    assignment_by_date = {
        item.shift_date: item
        for item in assignments
    }

    default_shift = (
        get_default_employee_shift(
            employee
        )
    )

    # --------------------------------------------------------
    # COUNTERS
    # --------------------------------------------------------

    present_days = 0
    leave_days = 0
    absent_days = 0
    late_days = 0
    early_out_days = 0

    worked_minutes = 0
    expected_work_minutes = 0
    less_work_minutes = 0

    pending_attendance_dates = []
    missing_shift_dates = []

    current_day = start_date

    while (
        current_day
        <= effective_end_date
    ):
        attendance_row = (
            raw_attendance.get(
                current_day
            )
        )

        assignment = (
            assignment_by_date.get(
                current_day
            )
        )

        shift = (
            assignment.shift
            if assignment
            else default_shift
        )

        is_approved_leave = (
            current_day
            in approved_leave_dates
        )

        is_pending_leave = (
            current_day
            in pending_leave_dates
        )

        # ----------------------------------------------------
        # ATTENDANCE EXISTS
        # ----------------------------------------------------

        if attendance_row:
            present_days += 1

            expected_work_minutes += (
                DAILY_EXPECTED_MINUTES
            )

            login_time = (
                attendance_row.get(
                    "login_time"
                )
            )

            same_day_last_punch = (
                attendance_row.get(
                    "logout_time"
                )
            )

            total_punches = (
                attendance_row.get(
                    "total_punches"
                )
                or 0
            )

            actual_logout_time = None
            actual_logout_date = None
            day_work_minutes = 0

            # ------------------------------------------------
            # SHIFT IS REQUIRED TO SAFELY VALIDATE LATE/EARLY
            # ------------------------------------------------

            if not shift:
                missing_shift_dates.append(
                    current_day
                )

            # ------------------------------------------------
            # CROSS-MIDNIGHT SHIFT
            # ------------------------------------------------

            if (
                shift
                and getattr(
                    shift,
                    "crosses_midnight",
                    False,
                )
            ):
                next_day = (
                    current_day
                    + timedelta(
                        days=1
                    )
                )

                next_day_row = (
                    raw_attendance.get(
                        next_day
                    )
                )

                login_dt = combine_dt(
                    current_day,
                    login_time,
                )

                if next_day_row:
                    candidate_logout_time = (
                        next_day_row.get(
                            "logout_time"
                        )
                    )

                    candidate_logout_dt = (
                        combine_dt(
                            next_day,
                            candidate_logout_time,
                        )
                    )

                    logout_start = getattr(
                        shift,
                        "logout_start",
                        None,
                    )

                    logout_end = getattr(
                        shift,
                        "logout_end",
                        None,
                    )

                    is_valid_candidate = False

                    if (
                        candidate_logout_dt
                        and logout_start
                        and logout_end
                    ):
                        start_bound = (
                            combine_dt(
                                next_day,
                                logout_start,
                            )
                        )

                        end_bound = (
                            combine_dt(
                                next_day,
                                logout_end,
                            )
                        )

                        if (
                            start_bound
                            and end_bound
                            and start_bound
                            <= candidate_logout_dt
                            <= end_bound
                        ):
                            is_valid_candidate = True

                    elif candidate_logout_dt:
                        # Backward-safe fallback when shift does
                        # not define both logout bounds.
                        is_valid_candidate = True

                    if is_valid_candidate:
                        actual_logout_time = (
                            candidate_logout_time
                        )

                        actual_logout_date = (
                            next_day
                        )

                        day_work_minutes = (
                            calculate_duration_minutes_by_datetime(
                                login_dt,
                                candidate_logout_dt,
                            )
                        )

            # ------------------------------------------------
            # SAME-DAY SHIFT
            # ------------------------------------------------

            else:
                if (
                    total_punches > 1
                    and same_day_last_punch
                    and login_time
                    and same_day_last_punch
                    != login_time
                ):
                    actual_logout_time = (
                        same_day_last_punch
                    )

                    actual_logout_date = (
                        current_day
                    )

                    login_dt = combine_dt(
                        current_day,
                        login_time,
                    )

                    logout_dt = combine_dt(
                        current_day,
                        actual_logout_time,
                    )

                    day_work_minutes = (
                        calculate_duration_minutes_by_datetime(
                            login_dt,
                            logout_dt,
                        )
                    )

            # ------------------------------------------------
            # INCOMPLETE ATTENDANCE
            #
            # Employee punched in but there is no trustworthy
            # checkout. Salary must stay Pending.
            # ------------------------------------------------

            if (
                not actual_logout_time
                or day_work_minutes <= 0
            ):
                pending_attendance_dates.append(
                    current_day
                )

                # IMPORTANT:
                # Always move to the next calendar day before
                # continuing. Without this increment the loop stays
                # on the same incomplete attendance date forever,
                # which is why current-month payroll generation can
                # remain stuck on "Processing...".
                current_day += timedelta(
                    days=1
                )

                # Do not create automatic less-work salary cut
                # from incomplete data. Admin must fix attendance.
                continue

            worked_minutes += (
                day_work_minutes
            )

            if (
                day_work_minutes
                < DAILY_EXPECTED_MINUTES
            ):
                less_work_minutes += (
                    DAILY_EXPECTED_MINUTES
                    - day_work_minutes
                )

            late_minutes, early_minutes = (
                calculate_late_early(
                    row_date=current_day,
                    login_time=login_time,
                    logout_date=actual_logout_date,
                    logout_time=actual_logout_time,
                    shift=shift,
                )
            )

            if late_minutes > 0:
                late_days += 1

            if early_minutes > 0:
                early_out_days += 1

        # ----------------------------------------------------
        # APPROVED LEAVE
        # ----------------------------------------------------

        elif is_approved_leave:
            leave_days += 1

        # ----------------------------------------------------
        # PENDING LEAVE
        #
        # Do NOT count as absence yet.
        # Admin must first approve/reject the leave.
        # ----------------------------------------------------

        elif is_pending_leave:
            pass

        # ----------------------------------------------------
        # ABSENT
        # ----------------------------------------------------

        else:
            absent_days += 1

        current_day += timedelta(
            days=1
        )

    # --------------------------------------------------------
    # PENDING REASONS
    # --------------------------------------------------------

    pending_reasons = []

    if pending_attendance_dates:
        pending_reasons.append(
            (
                f"{len(pending_attendance_dates)} "
                "attendance day(s) have "
                "incomplete punch data."
            )
        )

    if pending_leave_dates:
        pending_reasons.append(
            (
                f"{len(pending_leave_dates)} "
                "leave day(s) are still "
                "waiting for approval."
            )
        )

    if missing_shift_dates:
        pending_reasons.append(
            (
                f"{len(missing_shift_dates)} "
                "attendance day(s) do not "
                "have a valid shift."
            )
        )

    # Current month is not complete.
    if effective_end_date < end_date:
        pending_reasons.append(
            (
                "The payroll month is still "
                "in progress."
            )
        )

    is_complete = (
        len(
            pending_reasons
        )
        == 0
    )

    return {
        "employee_map": (
            employee_map
        ),

        "device_id": (
            device_id
        ),

        "enrollid": (
            enrollid
        ),

        "period_start": (
            start_date
        ),

        "period_end": (
            end_date
        ),

        "effective_end_date": (
            effective_end_date
        ),

        "month_days": (
            month_days
        ),

        "present_days": (
            present_days
        ),

        "leave_days": (
            leave_days
        ),

        "absent_days": (
            absent_days
        ),

        "late_days": (
            late_days
        ),

        "early_out_days": (
            early_out_days
        ),

        "worked_minutes": (
            worked_minutes
        ),

        "expected_work_minutes": (
            expected_work_minutes
        ),

        "less_work_minutes": (
            less_work_minutes
        ),

        "pending_attendance_dates": (
            sorted(
                pending_attendance_dates
            )
        ),

        "pending_leave_dates": (
            sorted(
                pending_leave_dates
            )
        ),

        "missing_shift_dates": (
            sorted(
                missing_shift_dates
            )
        ),

        "is_complete": (
            is_complete
        ),

        "pending_reasons": (
            pending_reasons
        ),
    }


# ============================================================
# SYSTEM DEDUCTION CALCULATION
# ============================================================

def calculate_system_deduction(
    base_salary,
    per_day_salary,
    per_hour_salary,
    absent_days,
    leave_days,
    late_days,
    early_out_days,
    less_work_minutes,
    free_day_allowance=DEFAULT_FREE_NON_WORKING_DAYS,
):
    """
    Calculate SYSTEM recommendation only.

    Admin still has to approve it.

    ------------------------------------------------------------
    COMBINED 2-DAY RULE
    ------------------------------------------------------------

    Eligible non-working days:

        approved leave + absent

    First 2 combined days:
        no salary deduction

    Days after that:
        system deduction

    Example:
        Leave 1 + Absent 3 = 4
        Free allowance      = 2
        Chargeable          = 2

    ------------------------------------------------------------
    COMPONENT ALLOCATION
    ------------------------------------------------------------

    Free allowance is consumed from approved leave first,
    then absence.

    This allocation is only for showing transparent component
    calculations. Total result is always based on combined days.
    """
    base_salary = money(
        base_salary
    )

    per_day_salary = money(
        per_day_salary
    )

    per_hour_salary = money(
        per_hour_salary
    )

    absent_days = max(
        int(
            absent_days
            or 0
        ),
        0,
    )

    leave_days = max(
        int(
            leave_days
            or 0
        ),
        0,
    )

    late_days = max(
        int(
            late_days
            or 0
        ),
        0,
    )

    early_out_days = max(
        int(
            early_out_days
            or 0
        ),
        0,
    )

    less_work_minutes = max(
        int(
            less_work_minutes
            or 0
        ),
        0,
    )

    free_day_allowance = max(
        int(
            free_day_allowance
            or 0
        ),
        0,
    )

    eligible_non_working_days = (
        absent_days
        + leave_days
    )

    chargeable_days = max(
        eligible_non_working_days
        - free_day_allowance,
        0,
    )

    # --------------------------------------------------------
    # ALLOWANCE DISTRIBUTION
    # --------------------------------------------------------

    remaining_allowance = (
        free_day_allowance
    )

    free_leave_days = min(
        leave_days,
        remaining_allowance,
    )

    remaining_allowance -= (
        free_leave_days
    )

    free_absent_days = min(
        absent_days,
        remaining_allowance,
    )

    chargeable_leave_days = max(
        leave_days
        - free_leave_days,
        0,
    )

    chargeable_absent_days = max(
        absent_days
        - free_absent_days,
        0,
    )

    # --------------------------------------------------------
    # DAY DEDUCTION
    # --------------------------------------------------------

    suggested_leave_deduction = (
        money(
            per_day_salary
            * Decimal(
                chargeable_leave_days
            )
        )
    )

    suggested_absent_deduction = (
        money(
            per_day_salary
            * Decimal(
                chargeable_absent_days
            )
        )
    )

    # --------------------------------------------------------
    # LATE / EARLY
    # --------------------------------------------------------

    suggested_late_deduction = (
        money(
            Decimal(
                late_days
            )
            * DEFAULT_LATE_DEDUCTION_PER_DAY
        )
    )

    suggested_early_out_deduction = (
        money(
            Decimal(
                early_out_days
            )
            * DEFAULT_EARLY_OUT_DEDUCTION_PER_DAY
        )
    )

    # --------------------------------------------------------
    # LESS WORK
    #
    # System suggests this calculation.
    # Admin still approves/overrides it.
    # --------------------------------------------------------

    less_work_hours = (
        minutes_to_hours_decimal(
            less_work_minutes
        )
    )

    suggested_less_work_deduction = (
        money(
            per_hour_salary
            * less_work_hours
        )
    )

    total_deduction = money(
        suggested_absent_deduction
        + suggested_leave_deduction
        + suggested_late_deduction
        + suggested_early_out_deduction
        + suggested_less_work_deduction
    )

    system_final_salary = money(
        base_salary
        - total_deduction
    )

    if system_final_salary < 0:
        system_final_salary = (
            Decimal("0.00")
        )

    return {
        "free_day_allowance": (
            free_day_allowance
        ),

        "eligible_non_working_days": (
            eligible_non_working_days
        ),

        "chargeable_days": (
            chargeable_days
        ),

        "free_leave_days": (
            free_leave_days
        ),

        "free_absent_days": (
            free_absent_days
        ),

        "chargeable_leave_days": (
            chargeable_leave_days
        ),

        "chargeable_absent_days": (
            chargeable_absent_days
        ),

        "suggested_leave_deduction": (
            suggested_leave_deduction
        ),

        "suggested_absent_deduction": (
            suggested_absent_deduction
        ),

        "suggested_late_deduction": (
            suggested_late_deduction
        ),

        "suggested_early_out_deduction": (
            suggested_early_out_deduction
        ),

        "suggested_less_work_deduction": (
            suggested_less_work_deduction
        ),

        "system_total_deduction": (
            total_deduction
        ),

        "system_final_salary": (
            system_final_salary
        ),
    }



# ============================================================
# EFFECTIVE SALARY CALCULATION
# ============================================================

def calculate_effective_salary_breakdown(
    base_salary,
    system_total_deduction,
    manual_deduction=Decimal("0.00"),
    bonus_amount=Decimal("0.00"),
    decision="system",
    custom_deduction_amount=None,
    manual_final_salary=None,
):
    """
    Return the authoritative effective salary calculation.

    This helper is intentionally shared by every workflow path so:

        System Deduction
            -> use system_total_deduction

        No Deduction
            -> use zero attendance/system deduction

        Custom Deduction
            -> use the Admin supplied custom deduction

    SalaryAdjustment deductions remain separate from the selected
    attendance/system deduction decision, and bonuses are then added.

    manual_final_salary remains the final override when explicitly set.

    This is the single backend calculation rule used before final
    approval, force approval and wallet credit.
    """
    base_salary = money(
        base_salary
    )

    system_total_deduction = money(
        system_total_deduction
    )

    manual_deduction = money(
        manual_deduction
    )

    bonus_amount = money(
        bonus_amount
    )

    decision = (
        decision
        or "system"
    ).strip().lower()

    if decision not in {
        "system",
        "no_deduction",
        "custom",
    }:
        decision = "system"

    if decision == "no_deduction":
        effective_deduction = (
            Decimal("0.00")
        )

    elif decision == "custom":
        effective_deduction = money(
            custom_deduction_amount
            or Decimal("0.00")
        )

    else:
        effective_deduction = money(
            system_total_deduction
        )

    if effective_deduction < 0:
        effective_deduction = (
            Decimal("0.00")
        )

    if manual_deduction < 0:
        manual_deduction = (
            Decimal("0.00")
        )

    total_deduction = money(
        effective_deduction
        + manual_deduction
    )

    calculated_final_salary = money(
        base_salary
        - total_deduction
        + bonus_amount
    )

    if manual_final_salary is not None:
        final_salary = money(
            manual_final_salary
        )
    else:
        final_salary = (
            calculated_final_salary
        )

    if final_salary < 0:
        final_salary = (
            Decimal("0.00")
        )

    return {
        "decision": decision,
        "effective_deduction": (
            money(
                effective_deduction
            )
        ),
        "manual_deduction": (
            money(
                manual_deduction
            )
        ),
        "total_deduction": (
            money(
                total_deduction
            )
        ),
        "bonus_amount": (
            money(
                bonus_amount
            )
        ),
        "calculated_final_salary": (
            money(
                calculated_final_salary
            )
        ),
        "final_salary": (
            money(
                final_salary
            )
        ),
    }


# ============================================================
# EXCEPTION DETECTION
# ============================================================

def get_salary_calculation_exceptions(
    sheet,
):
    """
    Detect unusual salary values.

    These checks DO NOT modify salary.
    They only force Admin attention.
    """
    issues = []

    if sheet.base_salary <= 0:
        issues.append(
            "Base salary is zero."
        )

    if sheet.final_salary < 0:
        issues.append(
            "Final salary is negative."
        )

    if (
        sheet.system_total_deduction
        > sheet.base_salary
    ):
        issues.append(
            (
                "System deduction is greater "
                "than base salary."
            )
        )

    deduction_percent = (
        decimal_percent(
            sheet.system_total_deduction,
            sheet.base_salary,
        )
    )

    if (
        deduction_percent
        > HIGH_DEDUCTION_PERCENT
    ):
        issues.append(
            (
                "System deduction is "
                f"{deduction_percent}% of base "
                "salary and requires review."
            )
        )

    if (
        sheet.present_days == 0
        and (
            sheet.absent_days
            > 0
            or sheet.leave_days
            > 0
        )
    ):
        issues.append(
            (
                "Employee has zero present "
                "days for the payroll period."
            )
        )

    if sheet.manual_final_salary is not None:
        issues.append(
            "Final salary has a manual override."
        )

    if (
        sheet.deduction_decision
        != "system"
    ):
        issues.append(
            (
                "Admin deduction decision "
                "differs from system calculation."
            )
        )

    return issues


# ============================================================
# PAYROLL BATCH
# ============================================================

def get_or_create_payroll_batch(
    year,
    month,
    generated_by=None,
):
    """
    Return the payroll batch for a month without holding a row/gap
    lock during the whole salary generation process.

    Why this is intentionally NOT wrapped in @transaction.atomic:

    The monthly generation service can take a while because it reads
    attendance, leave and shift data for multiple employees. Keeping
    select_for_update() on PayrollBatch while that work runs causes a
    second generate request to wait on the same batch row and can end
    with MySQL error 1205 (lock wait timeout).

    The unique (year, month) database constraint remains the source of
    truth. A short create transaction plus IntegrityError fallback makes
    concurrent first-time creation safe without a long-lived batch lock.
    """
    try:
        batch = (
            PayrollBatch.objects
            .get(
                year=year,
                month=month,
            )
        )

        created = False

    except PayrollBatch.DoesNotExist:
        try:
            with transaction.atomic():
                batch = (
                    PayrollBatch.objects
                    .create(
                        year=year,
                        month=month,
                        status="draft",
                        generated_by=(
                            generated_by
                        ),
                        generated_at=(
                            timezone.now()
                        ),
                    )
                )

            created = True

        except IntegrityError:
            # Another request created the same unique year/month
            # batch first. Read that committed row instead.
            batch = (
                PayrollBatch.objects
                .get(
                    year=year,
                    month=month,
                )
            )

            created = False

    if created:
        create_salary_audit_log(
            action="payroll_generated",
            created_by=generated_by,
            payroll_batch=batch,
            new_values={
                "year": year,
                "month": month,
                "status": batch.status,
            },
        )

    elif (
        generated_by
        and not batch.generated_by
    ):
        # Keep this update short. Do not lock the batch for the
        # complete month-generation operation.
        updated = (
            PayrollBatch.objects
            .filter(
                id=batch.id,
                generated_by__isnull=True,
            )
            .update(
                generated_by=generated_by,
                generated_at=timezone.now(),
                version=(
                    batch.version
                    + 1
                ),
                updated_at=timezone.now(),
            )
        )

        if updated:
            batch.refresh_from_db()

    return batch



# ============================================================
# SALARY RECALCULATION
# ============================================================

def recalculate_salary_sheet(
    sheet,
    save=True,
):
    """
    Recalculate the EFFECTIVE salary from one authoritative rule.

    Current workflow:

        system
            -> use system_total_deduction

        no_deduction
            -> use zero system/attendance deduction

        custom
            -> use custom_deduction_amount

    Explicit SalaryAdjustment deductions remain separate and bonuses
    are added after deductions.

    manual_final_salary remains an explicit final override.

    Legacy admin_* deduction fields are still calculated and stored for
    backward-compatible display/audit history, but they no longer
    silently replace the selected System/No Deduction/Custom decision.
    This prevents the Salary Sheets popup, table and final approval from
    producing different values for the same deduction choice.
    """
    deduction_adjustments = (
        sheet.adjustments.filter(
            adjustment_type="deduction"
        )
    )

    bonus_adjustments = (
        sheet.adjustments.filter(
            adjustment_type="bonus"
        )
    )

    manual_deduction = sum(
        (
            item.amount
            for item
            in deduction_adjustments
        ),
        Decimal("0.00"),
    )

    bonus_amount = sum(
        (
            item.amount
            for item
            in bonus_adjustments
        ),
        Decimal("0.00"),
    )

    sheet.manual_deduction = money(
        manual_deduction
    )

    sheet.bonus_amount = money(
        bonus_amount
    )

    # --------------------------------------------------------
    # LEGACY ADMIN FIELDS
    #
    # Keep these values for old pages / audit history only.
    # The authoritative effective salary is controlled by the
    # deduction_decision field below.
    # --------------------------------------------------------

    admin_absent_days = (
        sheet.admin_absent_deduct_days
        or 0
    )

    admin_leave_days = (
        sheet.admin_leave_deduct_days
        or 0
    )

    sheet.admin_absent_deduction = (
        money(
            sheet.per_day_salary
            * Decimal(
                admin_absent_days
            )
        )
    )

    sheet.admin_leave_deduction = (
        money(
            sheet.per_day_salary
            * Decimal(
                admin_leave_days
            )
        )
    )

    sheet.admin_late_deduction = (
        money(
            sheet.admin_late_deduction
        )
    )

    sheet.admin_early_out_deduction = (
        money(
            sheet.admin_early_out_deduction
        )
    )

    sheet.admin_less_work_deduction = (
        money(
            sheet.admin_less_work_deduction
        )
    )

    # --------------------------------------------------------
    # AUTHORITATIVE EFFECTIVE SALARY
    # --------------------------------------------------------

    result = (
        calculate_effective_salary_breakdown(
            base_salary=(
                sheet.base_salary
            ),
            system_total_deduction=(
                sheet.system_total_deduction
            ),
            manual_deduction=(
                sheet.manual_deduction
            ),
            bonus_amount=(
                sheet.bonus_amount
            ),
            decision=(
                sheet.deduction_decision
                or "system"
            ),
            custom_deduction_amount=(
                sheet.custom_deduction_amount
            ),
            manual_final_salary=(
                sheet.manual_final_salary
            ),
        )
    )

    sheet.effective_deduction = (
        result[
            "effective_deduction"
        ]
    )

    sheet.total_deduction = (
        result[
            "total_deduction"
        ]
    )

    sheet.final_salary = (
        result[
            "final_salary"
        ]
    )

    if save:
        sheet.save(
            update_fields=[
                "manual_deduction",
                "bonus_amount",

                "admin_absent_deduction",
                "admin_leave_deduction",
                "admin_late_deduction",
                "admin_early_out_deduction",
                "admin_less_work_deduction",

                "effective_deduction",
                "total_deduction",
                "final_salary",
                "updated_at",
            ]
        )

    return sheet

# ============================================================
# GENERATE ONE EMPLOYEE
# ============================================================

@transaction.atomic
def generate_salary_for_employee(
    employee,
    year,
    month,
    generated_by=None,
    batch=None,
):
    """
    Generate/update one salary draft.

    Safety:
    - Salary setup must exist and be active.
    - Salary setup must be approved.
    - Approved salary is never overwritten.
    - Attendance snapshot is stored.
    - Pending attendance stays pending.
    - System deduction is only a recommendation.
    - Admin must approve attendance and salary calculation later.
    """
    salary_setup = (
        EmployeeSalary.objects
        .filter(
            employee=employee,
            is_active=True,
            setup_status="approved",
        )
        .first()
    )

    if not salary_setup:
        return (
            None,
            "Salary setup missing or not approved",
        )

    if batch is None:
        batch = get_or_create_payroll_batch(
            year=year,
            month=month,
            generated_by=generated_by,
        )
    else:
        # Use the already-created monthly batch passed by the
        # month generator. This avoids repeatedly touching and
        # potentially locking the same PayrollBatch row.
        batch = (
            PayrollBatch.objects
            .get(
                id=batch.id
            )
        )

    if batch.status == "closed":
        return (
            None,
            "Payroll batch is closed",
        )

    (
        start_date,
        end_date,
        month_days,
    ) = month_range(
        year,
        month,
    )

    base_salary = money(
        salary_setup.monthly_salary
    )

    month_days_decimal = (
        Decimal(
            str(
                month_days
            )
        )
    )

    per_day_salary = money(
        base_salary
        / month_days_decimal
    )

    per_hour_salary = money(
        per_day_salary
        / DAILY_EXPECTED_HOURS
    )

    summary = (
        get_employee_attendance_summary(
            employee=employee,
            year=year,
            month=month,
        )
    )

    snapshot_text, snapshot_hash = (
        build_attendance_snapshot(
            summary
        )
    )

    system = (
        calculate_system_deduction(
            base_salary=base_salary,
            per_day_salary=per_day_salary,
            per_hour_salary=per_hour_salary,

            absent_days=(
                summary[
                    "absent_days"
                ]
            ),

            leave_days=(
                summary[
                    "leave_days"
                ]
            ),

            late_days=(
                summary[
                    "late_days"
                ]
            ),

            early_out_days=(
                summary[
                    "early_out_days"
                ]
            ),

            less_work_minutes=(
                summary[
                    "less_work_minutes"
                ]
            ),

            free_day_allowance=(
                DEFAULT_FREE_NON_WORKING_DAYS
            ),
        )
    )

    sheet, created = (
        MonthlySalarySheet.objects
        .select_for_update()
        .get_or_create(
            employee=employee,
            year=year,
            month=month,
            defaults={
                "batch": batch,
                "base_salary": (
                    base_salary
                ),
                "generated_by": (
                    generated_by
                ),
            },
        )
    )

    if (
        sheet.status
        == "approved"
    ):
        return (
            sheet,
            "Already approved",
        )

    old_values = {
        "attendance_snapshot_hash": (
            sheet.attendance_snapshot_hash
        ),

        "system_total_deduction": (
            sheet.system_total_deduction
        ),

        "final_salary": (
            sheet.final_salary
        ),

        "calculation_review_status": (
            sheet.calculation_review_status
        ),
    }

    old_snapshot_hash = (
        sheet.attendance_snapshot_hash
    )

    # --------------------------------------------------------
    # BASIC SALARY
    # --------------------------------------------------------

    sheet.batch = batch

    sheet.base_salary = (
        base_salary
    )

    sheet.month_days = (
        month_days
    )

    sheet.expected_daily_hours = (
        DAILY_EXPECTED_HOURS
    )

    sheet.expected_monthly_hours = (
        DAILY_EXPECTED_HOURS
        * month_days_decimal
    )

    sheet.per_day_salary = (
        per_day_salary
    )

    sheet.per_hour_salary = (
        per_hour_salary
    )

    # --------------------------------------------------------
    # ATTENDANCE
    # --------------------------------------------------------

    sheet.present_days = (
        summary[
            "present_days"
        ]
    )

    sheet.leave_days = (
        summary[
            "leave_days"
        ]
    )

    sheet.absent_days = (
        summary[
            "absent_days"
        ]
    )

    sheet.late_days = (
        summary[
            "late_days"
        ]
    )

    sheet.early_out_days = (
        summary[
            "early_out_days"
        ]
    )

    sheet.worked_minutes = (
        summary[
            "worked_minutes"
        ]
    )

    sheet.expected_work_minutes = (
        summary[
            "expected_work_minutes"
        ]
    )

    sheet.less_work_minutes = (
        summary[
            "less_work_minutes"
        ]
    )

    # --------------------------------------------------------
    # ATTENDANCE SNAPSHOT
    # --------------------------------------------------------

    sheet.attendance_snapshot = (
        snapshot_text
    )

    sheet.attendance_snapshot_hash = (
        snapshot_hash
    )

    pending_reasons = (
        summary.get(
            "pending_reasons",
            [],
        )
    )

    if pending_reasons:
        sheet.attendance_review_status = (
            "pending"
        )

        sheet.attendance_pending_reason = (
            "\n".join(
                pending_reasons
            )
        )

    else:
        sheet.attendance_review_status = (
            "ready"
        )

        sheet.attendance_pending_reason = (
            ""
        )

    # --------------------------------------------------------
    # SYSTEM SUGGESTION COUNTS
    # --------------------------------------------------------

    sheet.suggested_absent_days = (
        summary[
            "absent_days"
        ]
    )

    sheet.suggested_leave_days = (
        summary[
            "leave_days"
        ]
    )

    sheet.suggested_late_days = (
        summary[
            "late_days"
        ]
    )

    sheet.suggested_early_out_days = (
        summary[
            "early_out_days"
        ]
    )

    sheet.suggested_less_work_minutes = (
        summary[
            "less_work_minutes"
        ]
    )

    # --------------------------------------------------------
    # TWO-DAY RULE
    # --------------------------------------------------------

    sheet.system_free_day_allowance = (
        system[
            "free_day_allowance"
        ]
    )

    sheet.system_eligible_non_working_days = (
        system[
            "eligible_non_working_days"
        ]
    )

    sheet.system_chargeable_days = (
        system[
            "chargeable_days"
        ]
    )

    # --------------------------------------------------------
    # SYSTEM DEDUCTION
    # --------------------------------------------------------

    sheet.suggested_absent_deduction = (
        system[
            "suggested_absent_deduction"
        ]
    )

    sheet.suggested_leave_deduction = (
        system[
            "suggested_leave_deduction"
        ]
    )

    sheet.suggested_late_deduction = (
        system[
            "suggested_late_deduction"
        ]
    )

    sheet.suggested_early_out_deduction = (
        system[
            "suggested_early_out_deduction"
        ]
    )

    sheet.suggested_less_work_deduction = (
        system[
            "suggested_less_work_deduction"
        ]
    )

    sheet.system_total_deduction = (
        system[
            "system_total_deduction"
        ]
    )

    sheet.system_final_salary = (
        system[
            "system_final_salary"
        ]
    )

    # Backward compatibility
    sheet.absent_deduction = (
        sheet.suggested_absent_deduction
    )

    sheet.leave_deduction = (
        sheet.suggested_leave_deduction
    )

    sheet.less_work_deduction = (
        sheet.suggested_less_work_deduction
    )

    # --------------------------------------------------------
    # GENERATION METADATA
    # --------------------------------------------------------

    sheet.generated_by = (
        generated_by
        or sheet.generated_by
    )

    sheet.calculated_at = (
        timezone.now()
    )

    # --------------------------------------------------------
    # REGENERATION SAFETY
    #
    # If previously reviewed attendance/calculation changed,
    # force Admin to review again.
    # --------------------------------------------------------

    if (
        not created
        and old_snapshot_hash
        and old_snapshot_hash
        != snapshot_hash
    ):
        sheet.is_recalculation_required = (
            False
        )

        # We already recalculated now, but approval must restart.
        sheet.attendance_approved_by = None
        sheet.attendance_approved_at = None

        sheet.calculation_reviewed_by = None
        sheet.calculation_reviewed_at = None

        if pending_reasons:
            sheet.calculation_review_status = (
                "pending"
            )
        else:
            sheet.calculation_review_status = (
                "ready"
            )

        sheet.recalculation_reason = (
            (
                "Attendance changed from the "
                "previous salary calculation. "
                "Admin approval is required again."
            )
        )

    else:
        if pending_reasons:
            sheet.calculation_review_status = (
                "pending"
            )
        else:
            sheet.calculation_review_status = (
                "ready"
            )

        sheet.is_recalculation_required = (
            False
        )

        sheet.recalculation_reason = (
            ""
        )

    sheet.version += 1

    sheet.save()

    # Effective salary based on current Admin/system decision.
    recalculate_salary_sheet(
        sheet
    )

    # --------------------------------------------------------
    # EXCEPTION CHECK
    # --------------------------------------------------------

    exceptions = (
        get_salary_calculation_exceptions(
            sheet
        )
    )

    if (
        not pending_reasons
        and exceptions
    ):
        sheet.calculation_review_status = (
            "exception"
        )

        sheet.calculation_exception_reason = (
            "\n".join(
                exceptions
            )
        )

        sheet.review_message = (
            exceptions[0]
        )

    elif not pending_reasons:
        sheet.calculation_review_status = (
            "ready"
        )

        sheet.calculation_exception_reason = (
            ""
        )

        if sheet.system_chargeable_days > 0:
            sheet.review_message = (
                (
                    f"System calculated "
                    f"{sheet.system_chargeable_days} "
                    "chargeable day(s)."
                )
            )
        else:
            sheet.review_message = (
                (
                    "Within 2-day monthly "
                    "non-deductible allowance."
                )
            )

    else:
        sheet.review_message = (
            pending_reasons[0]
            if pending_reasons
            else ""
        )

    sheet.save(
        update_fields=[
            "calculation_review_status",
            "calculation_exception_reason",
            "review_message",
            "updated_at",
        ]
    )

    new_values = {
        "attendance_review_status": (
            sheet.attendance_review_status
        ),

        "attendance_snapshot_hash": (
            sheet.attendance_snapshot_hash
        ),

        "system_free_day_allowance": (
            sheet.system_free_day_allowance
        ),

        "system_eligible_non_working_days": (
            sheet.system_eligible_non_working_days
        ),

        "system_chargeable_days": (
            sheet.system_chargeable_days
        ),

        "system_total_deduction": (
            sheet.system_total_deduction
        ),

        "system_final_salary": (
            sheet.system_final_salary
        ),

        "final_salary": (
            sheet.final_salary
        ),

        "calculation_review_status": (
            sheet.calculation_review_status
        ),
    }

    create_salary_audit_log(
        action=(
            "salary_calculated"
            if created
            else "salary_recalculated"
        ),
        created_by=generated_by,
        payroll_batch=batch,
        salary_sheet=sheet,
        old_values=old_values,
        new_values=new_values,
    )

    return (
        sheet,
        (
            "Created"
            if created
            else "Updated"
        ),
    )


# ============================================================
# GENERATE MONTH
# ============================================================

def generate_salary_for_month(
    year,
    month,
    generated_by=None,
    employee=None,
):
    """
    Generate payroll drafts.

    This DOES NOT approve anything.

    System only prepares data for Admin review.

    Locking strategy:

    - Do not keep one transaction open for the complete month.
    - Create/read PayrollBatch in a short operation.
    - Generate each employee in its own atomic transaction.
    - Pass the same batch into the employee generator so it does
      not repeatedly call get_or_create on PayrollBatch.
    - Update the batch status in one short final transaction.

    This keeps MySQL row locks short and prevents the previous
    PayrollBatch lock-wait timeout during generation.
    """
    batch = get_or_create_payroll_batch(
        year=year,
        month=month,
        generated_by=generated_by,
    )

    # Read fresh state before doing any expensive attendance work.
    batch.refresh_from_db()

    if batch.status == "closed":
        raise ValueError(
            (
                "Payroll is closed. "
                "Reopen the payroll month first."
            )
        )

    salary_setups = (
        EmployeeSalary.objects
        .filter(
            is_active=True,
            setup_status="approved",
            employee__is_active=True,
        )
        .select_related(
            "employee"
        )
        .order_by(
            "employee_id"
        )
    )

    if employee:
        salary_setups = (
            salary_setups.filter(
                employee=employee
            )
        )

    # Evaluate outside a long database transaction.
    salary_setups = list(
        salary_setups
    )

    result = {
        "created": 0,
        "updated": 0,
        "approved_skipped": 0,
        "missing": 0,

        "attendance_ready": 0,
        "attendance_pending": 0,

        "calculation_ready": 0,
        "calculation_exception": 0,
        "calculation_pending": 0,

        "sheets": [],
    }

    for salary_setup in salary_setups:
        sheet, status = (
            generate_salary_for_employee(
                employee=(
                    salary_setup.employee
                ),
                year=year,
                month=month,
                generated_by=generated_by,
                batch=batch,
            )
        )

        if not sheet:
            result[
                "missing"
            ] += 1

            continue

        result[
            "sheets"
        ].append(
            sheet
        )

        if status == "Created":
            result[
                "created"
            ] += 1

        elif status == "Updated":
            result[
                "updated"
            ] += 1

        elif status == "Already approved":
            result[
                "approved_skipped"
            ] += 1

        if (
            sheet.attendance_review_status
            == "ready"
        ):
            result[
                "attendance_ready"
            ] += 1

        elif (
            sheet.attendance_review_status
            == "pending"
        ):
            result[
                "attendance_pending"
            ] += 1

        if (
            sheet.calculation_review_status
            == "ready"
        ):
            result[
                "calculation_ready"
            ] += 1

        elif (
            sheet.calculation_review_status
            == "exception"
        ):
            result[
                "calculation_exception"
            ] += 1

        else:
            result[
                "calculation_pending"
            ] += 1

    # --------------------------------------------------------
    # Move monthly batch to attendance review.
    #
    # Lock only for this tiny final state update, not while
    # attendance is being calculated for all employees.
    # --------------------------------------------------------

    with transaction.atomic():
        locked_batch = (
            PayrollBatch.objects
            .select_for_update()
            .get(
                id=batch.id
            )
        )

        if locked_batch.status == "closed":
            raise ValueError(
                (
                    "Payroll was closed while salary "
                    "generation was running."
                )
            )

        if (
            locked_batch.status
            in [
                "draft",
                "attendance_review",
            ]
        ):
            locked_batch.status = (
                "attendance_review"
            )

            locked_batch.generated_by = (
                generated_by
                or locked_batch.generated_by
            )

            locked_batch.generated_at = (
                timezone.now()
            )

            locked_batch.version += 1

            locked_batch.save(
                update_fields=[
                    "status",
                    "generated_by",
                    "generated_at",
                    "version",
                    "updated_at",
                ]
            )

        batch = locked_batch

    return {
        **result,
        "batch": batch,
    }


# ============================================================
# ATTENDANCE SNAPSHOT VALIDATION
# ============================================================

def get_current_attendance_fingerprint(
    sheet,
):
    summary = (
        get_employee_attendance_summary(
            employee=sheet.employee,
            year=sheet.year,
            month=sheet.month,
        )
    )

    snapshot_text, snapshot_hash = (
        build_attendance_snapshot(
            summary
        )
    )

    return {
        "summary": summary,
        "snapshot": snapshot_text,
        "hash": snapshot_hash,
    }


@transaction.atomic
def validate_salary_attendance_snapshot(
    sheet,
    changed_by=None,
):
    """
    Detect attendance change after salary generation.

    Returns:
        True  = snapshot still valid
        False = attendance changed, recalculation required
    """
    sheet = (
        MonthlySalarySheet.objects
        .select_for_update()
        .get(
            id=sheet.id
        )
    )

    current = (
        get_current_attendance_fingerprint(
            sheet
        )
    )

    if (
        sheet.attendance_snapshot_hash
        == current[
            "hash"
        ]
    ):
        return True

    old_hash = (
        sheet.attendance_snapshot_hash
    )

    sheet.is_recalculation_required = (
        True
    )

    sheet.recalculation_reason = (
        (
            "Attendance changed after the "
            "salary calculation. Recalculate "
            "salary before continuing."
        )
    )

    sheet.calculation_review_status = (
        "recalculation_required"
    )

    sheet.version += 1

    sheet.save(
        update_fields=[
            "is_recalculation_required",
            "recalculation_reason",
            "calculation_review_status",
            "version",
            "updated_at",
        ]
    )

    create_salary_audit_log(
        action="attendance_changed",
        created_by=changed_by,
        payroll_batch=sheet.batch,
        salary_sheet=sheet,
        old_values={
            "attendance_snapshot_hash": (
                old_hash
            ),
        },
        new_values={
            "attendance_snapshot_hash": (
                current[
                    "hash"
                ]
            ),

            "recalculation_required": (
                True
            ),
        },
        reason=(
            sheet.recalculation_reason
        ),
    )

    return False



# ============================================================
# ATTENDANCE WORKFLOW ISSUE DETAILS
# ============================================================

def get_salary_attendance_issue_details(
    sheet,
):
    """
    Return salary-page-friendly attendance issue information.

    This helper does not change attendance or salary data. It gives
    the Salary Sheets workflow enough information to explain why a
    record is blocked and which correction path is appropriate.

    The returned structure is intentionally JSON-friendly so views can
    expose it directly to the Salary Sheets popup.

    Fix paths:

        incomplete_punch
            -> add/correct the missing attendance punch
            -> recalculate salary
            -> normal Attendance Approval

        pending_leave
            -> resolve the pending leave
            -> recalculate salary
            -> normal Attendance Approval

        missing_shift
            -> assign/correct the shift
            -> recalculate salary
            -> normal Attendance Approval

        month_in_progress / other pending reason
            -> wait/correct the underlying source data, or
            -> Super Admin may explicitly Force Attendance Approval

    Force Attendance Approval never edits the raw attendance table.
    It only records that Super Admin accepts the current generated
    attendance snapshot for this salary workflow.
    """
    if sheet is None:
        raise ValueError(
            "Salary sheet is required."
        )

    sheet = (
        MonthlySalarySheet.objects
        .select_related(
            "batch",
            "employee",
        )
        .get(
            id=sheet.id
        )
    )

    current = (
        get_current_attendance_fingerprint(
            sheet
        )
    )

    summary = (
        current[
            "summary"
        ]
    )

    def serialize_dates(
        values,
    ):
        result = []

        for value in (
            values
            or []
        ):
            if hasattr(
                value,
                "isoformat",
            ):
                result.append(
                    value.isoformat()
                )
            else:
                result.append(
                    str(
                        value
                    )
                )

        return result

    pending_attendance_dates = (
        serialize_dates(
            summary.get(
                "pending_attendance_dates",
                [],
            )
        )
    )

    pending_leave_dates = (
        serialize_dates(
            summary.get(
                "pending_leave_dates",
                [],
            )
        )
    )

    missing_shift_dates = (
        serialize_dates(
            summary.get(
                "missing_shift_dates",
                [],
            )
        )
    )

    pending_reasons = [
        str(
            reason
        )
        for reason
        in (
            summary.get(
                "pending_reasons",
                [],
            )
            or []
        )
        if str(
            reason
        ).strip()
    ]

    snapshot_changed = (
        (
            sheet.attendance_snapshot_hash
            or ""
        )
        != (
            current[
                "hash"
            ]
            or ""
        )
    )

    issues = []

    for issue_date in (
        pending_attendance_dates
    ):
        issues.append({
            "type": "incomplete_punch",
            "date": issue_date,
            "message": (
                f"{issue_date}: attendance punch "
                "is incomplete."
            ),
            "recommended_action": (
                "add_or_fix_attendance"
            ),
        })

    for issue_date in (
        pending_leave_dates
    ):
        issues.append({
            "type": "pending_leave",
            "date": issue_date,
            "message": (
                f"{issue_date}: leave is still "
                "waiting for approval."
            ),
            "recommended_action": (
                "resolve_leave"
            ),
        })

    for issue_date in (
        missing_shift_dates
    ):
        issues.append({
            "type": "missing_shift",
            "date": issue_date,
            "message": (
                f"{issue_date}: no valid shift "
                "is available."
            ),
            "recommended_action": (
                "assign_shift"
            ),
        })

    known_messages = {
        item[
            "message"
        ]
        for item
        in issues
    }

    for reason in (
        pending_reasons
    ):
        if reason in known_messages:
            continue

        reason_lower = (
            reason.lower()
        )

        issue_type = (
            "attendance_pending"
        )

        recommended_action = (
            "review_or_force"
        )

        if (
            "month is still"
            in reason_lower
            or "month has not started"
            in reason_lower
        ):
            issue_type = (
                "month_in_progress"
            )

        elif (
            "mapping"
            in reason_lower
        ):
            issue_type = (
                "missing_mapping"
            )

        issues.append({
            "type": issue_type,
            "date": None,
            "message": reason,
            "recommended_action": (
                recommended_action
            ),
        })

    can_normal_approve = (
        sheet.status != "approved"
        and not snapshot_changed
        and not sheet.is_recalculation_required
        and sheet.attendance_review_status
        == "ready"
    )

    can_force_approve = (
        sheet.status != "approved"
        and not (
            sheet.batch
            and sheet.batch.status
            == "closed"
        )
    )

    return {
        "salary_id": (
            sheet.id
        ),

        "employee_id": (
            sheet.employee_id
        ),

        "employee": (
            sheet.employee.get_full_name()
            or sheet.employee.username
        ),

        "year": (
            sheet.year
        ),

        "month": (
            sheet.month
        ),

        "status": (
            sheet.attendance_review_status
        ),

        "pending_reason": (
            sheet.attendance_pending_reason
            or ""
        ),

        "pending_reasons": (
            pending_reasons
        ),

        "pending_attendance_dates": (
            pending_attendance_dates
        ),

        "pending_leave_dates": (
            pending_leave_dates
        ),

        "missing_shift_dates": (
            missing_shift_dates
        ),

        "issues": issues,

        "snapshot_changed": (
            snapshot_changed
        ),

        "recalculation_required": (
            bool(
                sheet.is_recalculation_required
            )
        ),

        "can_normal_approve": (
            can_normal_approve
        ),

        "can_force_approve": (
            can_force_approve
        ),

        "force_requires_reason": True,

        "force_will_recalculate": (
            snapshot_changed
            or bool(
                sheet.is_recalculation_required
            )
        ),

        "force_warning": (
            "Force Attendance Approval refreshes the "
            "current salary attendance snapshot first when "
            "needed, then accepts that generated snapshot. "
            "It does not create or repair raw punches."
        ),
    }


# ============================================================
# SUPER ADMIN FORCE ATTENDANCE APPROVAL
# ============================================================

@transaction.atomic
def force_approve_salary_attendance(
    sheet,
    approved_by,
    reason,
):
    """
    Force one blocked attendance review to Approved.

    This is an emergency Super Admin workflow for the Salary Sheets
    page. It intentionally does NOT modify raw attendance, leave or
    shift data.

    Safety rules:

    - Super Admin only.
    - A reason is mandatory.
    - Approved salary cannot be changed.
    - Closed payroll must be reopened first.
    - If attendance changed or salary is marked for recalculation,
      the service recalculates the draft first so Force Approval
      never accepts stale salary data.
    - Original pending reasons are preserved in the audit log.
    - After the forced attendance approval, calculation is moved to
      Ready or Exception so Admin can continue to Step 2 from the
      same Salary Sheets workflow.
    """
    reason = (
        reason
        or ""
    ).strip()

    if not reason:
        raise ValueError(
            (
                "Force Attendance Approval "
                "reason is required."
            )
        )

    if (
        approved_by is None
        or not getattr(
            approved_by,
            "is_superuser",
            False,
        )
    ):
        raise ValueError(
            (
                "Only Super Admin can force "
                "Attendance Approval."
            )
        )

    sheet = (
        MonthlySalarySheet.objects
        .select_for_update()
        .select_related(
            "batch",
            "employee",
        )
        .get(
            id=sheet.id
        )
    )

    if sheet.status == "approved":
        raise ValueError(
            (
                "Approved salary attendance "
                "cannot be changed."
            )
        )

    if (
        sheet.batch
        and sheet.batch.status
        == "closed"
    ):
        raise ValueError(
            (
                "Payroll month is closed. "
                "Reopen the payroll first."
            )
        )

    current = (
        get_current_attendance_fingerprint(
            sheet
        )
    )

    current_hash = (
        current[
            "hash"
        ]
    )

    snapshot_changed = (
        (
            sheet.attendance_snapshot_hash
            or ""
        )
        != (
            current_hash
            or ""
        )
    )

    force_recalculated = False

    # --------------------------------------------------------
    # FORCE WORKFLOW MUST NEVER ACCEPT STALE SALARY DATA
    #
    # If attendance changed or the salary was previously marked
    # for recalculation, refresh the salary first using the normal
    # generation service. The result may still contain incomplete
    # punch/leave/shift issues, but all salary values now match the
    # latest attendance snapshot before Super Admin accepts it.
    # --------------------------------------------------------

    if (
        snapshot_changed
        or sheet.is_recalculation_required
    ):
        refreshed_sheet, refresh_status = (
            generate_salary_for_employee(
                employee=sheet.employee,
                year=sheet.year,
                month=sheet.month,
                generated_by=approved_by,
                batch=sheet.batch,
            )
        )

        if refreshed_sheet is None:
            raise ValueError(
                (
                    "Salary could not be recalculated "
                    "before Force Attendance Approval: "
                    f"{refresh_status}."
                )
            )

        sheet = (
            MonthlySalarySheet.objects
            .select_for_update()
            .select_related(
                "batch",
                "employee",
            )
            .get(
                id=sheet.id
            )
        )

        current = (
            get_current_attendance_fingerprint(
                sheet
            )
        )

        current_hash = (
            current[
                "hash"
            ]
        )

        if (
            (
                sheet.attendance_snapshot_hash
                or ""
            )
            != (
                current_hash
                or ""
            )
        ):
            raise ValueError(
                (
                    "Attendance changed again while "
                    "salary was being recalculated. "
                    "Please run the action again."
                )
            )

        force_recalculated = True

    current_summary = (
        current[
            "summary"
        ]
    )

    current_snapshot = (
        current[
            "snapshot"
        ]
    )

    old_values = {
        "attendance_review_status": (
            sheet.attendance_review_status
        ),

        "attendance_pending_reason": (
            sheet.attendance_pending_reason
        ),

        "attendance_snapshot_hash": (
            sheet.attendance_snapshot_hash
        ),

        "calculation_review_status": (
            sheet.calculation_review_status
        ),
    }

    original_pending_reasons = list(
        current_summary.get(
            "pending_reasons",
            [],
        )
        or []
    )

    original_pending_attendance_dates = list(
        current_summary.get(
            "pending_attendance_dates",
            [],
        )
        or []
    )

    original_pending_leave_dates = list(
        current_summary.get(
            "pending_leave_dates",
            [],
        )
        or []
    )

    original_missing_shift_dates = list(
        current_summary.get(
            "missing_shift_dates",
            [],
        )
        or []
    )

    # Keep the accepted snapshot explicit even though the hash
    # currently matches. This makes the forced approval snapshot
    # self-contained and auditable.
    sheet.attendance_snapshot = (
        current_snapshot
    )

    sheet.attendance_snapshot_hash = (
        current_hash
    )

    sheet.attendance_review_status = (
        "approved"
    )

    sheet.attendance_approved_by = (
        approved_by
    )

    sheet.attendance_approved_at = (
        timezone.now()
    )

    sheet.attendance_rejected_by = None
    sheet.attendance_rejected_at = None
    sheet.attendance_rejection_reason = ""

    # Clear the live pending label because Super Admin explicitly
    # accepted this snapshot. The original reasons stay permanently
    # available in SalaryAuditLog below.
    sheet.attendance_pending_reason = ""

    sheet.version += 1

    sheet.save(
        update_fields=[
            "attendance_snapshot",
            "attendance_snapshot_hash",
            "attendance_review_status",
            "attendance_approved_by",
            "attendance_approved_at",
            "attendance_rejected_by",
            "attendance_rejected_at",
            "attendance_rejection_reason",
            "attendance_pending_reason",
            "version",
            "updated_at",
        ]
    )

    # Recalculate the effective salary using the already generated
    # system values / current Admin deduction decision, then decide
    # whether Step 2 should be Ready or Exception.
    recalculate_salary_sheet(
        sheet
    )

    calculation_exceptions = (
        get_salary_calculation_exceptions(
            sheet
        )
    )

    if calculation_exceptions:
        sheet.calculation_review_status = (
            "exception"
        )

        sheet.calculation_exception_reason = (
            "\n".join(
                calculation_exceptions
            )
        )

        sheet.review_message = (
            calculation_exceptions[
                0
            ]
        )

    else:
        sheet.calculation_review_status = (
            "ready"
        )

        sheet.calculation_exception_reason = ""

        sheet.review_message = (
            (
                "Attendance was force approved "
                "by Super Admin. Calculation "
                "review is required."
            )
        )

    sheet.version += 1

    sheet.save(
        update_fields=[
            "calculation_review_status",
            "calculation_exception_reason",
            "review_message",
            "version",
            "updated_at",
        ]
    )

    create_salary_audit_log(
        action="attendance_force_approved",
        created_by=approved_by,
        payroll_batch=sheet.batch,
        salary_sheet=sheet,
        old_values=old_values,
        new_values={
            "attendance_review_status": (
                sheet.attendance_review_status
            ),

            "attendance_snapshot_hash": (
                sheet.attendance_snapshot_hash
            ),

            "calculation_review_status": (
                sheet.calculation_review_status
            ),

            "forced": True,

            "recalculated_before_force": (
                force_recalculated
            ),

            "accepted_pending_reasons": (
                original_pending_reasons
            ),

            "accepted_pending_attendance_dates": (
                original_pending_attendance_dates
            ),

            "accepted_pending_leave_dates": (
                original_pending_leave_dates
            ),

            "accepted_missing_shift_dates": (
                original_missing_shift_dates
            ),
        },
        reason=reason,
    )

    return sheet


# ============================================================
# ATTENDANCE ADMIN APPROVAL
# ============================================================

@transaction.atomic
def approve_salary_attendance(
    sheet,
    approved_by,
):
    sheet = (
        MonthlySalarySheet.objects
        .select_for_update()
        .get(
            id=sheet.id
        )
    )

    if sheet.status == "approved":
        raise ValueError(
            (
                "Approved salary attendance "
                "cannot be changed."
            )
        )

    if (
        sheet.attendance_review_status
        != "ready"
    ):
        raise ValueError(
            (
                "Attendance is not ready for "
                "Admin approval."
            )
        )

    if not validate_salary_attendance_snapshot(
        sheet,
        changed_by=approved_by,
    ):
        raise ValueError(
            (
                "Attendance changed after salary "
                "generation. Recalculate first."
            )
        )

    sheet.refresh_from_db()

    old_status = (
        sheet.attendance_review_status
    )

    sheet.attendance_review_status = (
        "approved"
    )

    sheet.attendance_approved_by = (
        approved_by
    )

    sheet.attendance_approved_at = (
        timezone.now()
    )

    sheet.attendance_rejected_by = None
    sheet.attendance_rejected_at = None
    sheet.attendance_rejection_reason = ""

    sheet.version += 1

    sheet.save(
        update_fields=[
            "attendance_review_status",
            "attendance_approved_by",
            "attendance_approved_at",
            "attendance_rejected_by",
            "attendance_rejected_at",
            "attendance_rejection_reason",
            "version",
            "updated_at",
        ]
    )

    create_salary_audit_log(
        action="attendance_approved",
        created_by=approved_by,
        payroll_batch=sheet.batch,
        salary_sheet=sheet,
        old_values={
            "status": old_status,
        },
        new_values={
            "status": (
                sheet.attendance_review_status
            ),
        },
    )

    return sheet


@transaction.atomic
def reject_salary_attendance(
    sheet,
    rejected_by,
    reason,
):
    reason = (
        reason
        or ""
    ).strip()

    if not reason:
        raise ValueError(
            "Attendance rejection reason is required."
        )

    sheet = (
        MonthlySalarySheet.objects
        .select_for_update()
        .get(
            id=sheet.id
        )
    )

    if sheet.status == "approved":
        raise ValueError(
            (
                "Approved salary attendance "
                "cannot be rejected."
            )
        )

    old_status = (
        sheet.attendance_review_status
    )

    sheet.attendance_review_status = (
        "rejected"
    )

    sheet.attendance_rejected_by = (
        rejected_by
    )

    sheet.attendance_rejected_at = (
        timezone.now()
    )

    sheet.attendance_rejection_reason = (
        reason
    )

    sheet.attendance_approved_by = None
    sheet.attendance_approved_at = None

    sheet.calculation_review_status = (
        "pending"
    )

    sheet.version += 1

    sheet.save(
        update_fields=[
            "attendance_review_status",
            "attendance_rejected_by",
            "attendance_rejected_at",
            "attendance_rejection_reason",
            "attendance_approved_by",
            "attendance_approved_at",
            "calculation_review_status",
            "version",
            "updated_at",
        ]
    )

    create_salary_audit_log(
        action="attendance_rejected",
        created_by=rejected_by,
        payroll_batch=sheet.batch,
        salary_sheet=sheet,
        old_values={
            "status": old_status,
        },
        new_values={
            "status": (
                sheet.attendance_review_status
            ),
        },
        reason=reason,
    )

    return sheet


@transaction.atomic
def approve_ready_attendance_for_month(
    year,
    month,
    approved_by,
    salary_ids=None,
):
    """
    One-click Admin approval for SAFE attendance records.

    System does not approve anything automatically.

    Only rows already marked Ready are included.
    Pending rows are skipped.
    """
    queryset = (
        MonthlySalarySheet.objects
        .select_for_update()
        .filter(
            year=year,
            month=month,
            status="draft",
            attendance_review_status="ready",
            is_recalculation_required=False,
        )
    )

    if salary_ids:
        queryset = queryset.filter(
            id__in=salary_ids
        )

    approved = 0
    skipped = 0

    sheets = list(
        queryset
    )

    for sheet in sheets:
        try:
            approve_salary_attendance(
                sheet=sheet,
                approved_by=approved_by,
            )

            approved += 1

        except ValueError:
            skipped += 1

    batch = (
        PayrollBatch.objects
        .filter(
            year=year,
            month=month,
        )
        .first()
    )

    if batch:
        remaining_attendance = (
            MonthlySalarySheet.objects
            .filter(
                batch=batch,
                status="draft",
            )
            .exclude(
                attendance_review_status="approved"
            )
            .exists()
        )

        if not remaining_attendance:
            batch.status = (
                "salary_review"
            )

            batch.attendance_approved_by = (
                approved_by
            )

            batch.attendance_approved_at = (
                timezone.now()
            )

            batch.version += 1

            batch.save(
                update_fields=[
                    "status",
                    "attendance_approved_by",
                    "attendance_approved_at",
                    "version",
                    "updated_at",
                ]
            )

    return {
        "approved": approved,
        "skipped": skipped,
    }



# ============================================================
# ADMIN DEDUCTION DECISION
# ============================================================

@transaction.atomic
def apply_salary_deduction_decision(
    sheet,
    decision,
    decided_by,
    custom_amount=None,
    reason=None,
):
    """
    Apply one explicit Admin deduction decision.

    Available decisions:

        system
            Use the system calculated deduction.

        no_deduction
            Use zero system/attendance deduction.

        custom
            Use the supplied custom deduction amount.

    A separate typed reason is not required for normal workflow
    approval. When No Deduction or Custom Deduction is selected and
    no reason is supplied, a deterministic audit reason is generated
    automatically. Force Final Approval still has its own mandatory
    Super Admin reason in the view workflow.

    The original system calculation is never overwritten.
    """
    sheet = (
        MonthlySalarySheet.objects
        .select_for_update()
        .get(
            id=sheet.id
        )
    )

    if sheet.status == "approved":
        raise ValueError(
            (
                "Approved salary cannot be edited. "
                "Unlock it first."
            )
        )

    decision = (
        decision
        or ""
    ).strip().lower()

    valid_decisions = {
        "system",
        "no_deduction",
        "custom",
    }

    if decision not in valid_decisions:
        raise ValueError(
            "Invalid deduction decision."
        )

    reason = (
        reason
        or ""
    ).strip()

    old_values = {
        "deduction_decision": (
            sheet.deduction_decision
        ),

        "custom_deduction_amount": (
            sheet.custom_deduction_amount
        ),

        "effective_deduction": (
            sheet.effective_deduction
        ),

        "total_deduction": (
            sheet.total_deduction
        ),

        "final_salary": (
            sheet.final_salary
        ),
    }

    if decision == "system":
        sheet.custom_deduction_amount = None
        sheet.deduction_decision_reason = ""

    elif decision == "no_deduction":
        if not reason:
            reason = (
                "Admin selected No Deduction "
                "from the salary workflow."
            )

        sheet.custom_deduction_amount = (
            Decimal("0.00")
        )

        sheet.deduction_decision_reason = (
            reason
        )

    elif decision == "custom":
        if custom_amount is None:
            raise ValueError(
                (
                    "Custom deduction amount "
                    "is required."
                )
            )

        custom_amount = money(
            custom_amount
        )

        if custom_amount < 0:
            raise ValueError(
                (
                    "Custom deduction cannot "
                    "be negative."
                )
            )

        if custom_amount > sheet.base_salary:
            raise ValueError(
                (
                    "Custom deduction cannot be "
                    "greater than base salary."
                )
            )

        if not reason:
            reason = (
                "Admin selected Custom Deduction "
                "from the salary workflow."
            )

        sheet.custom_deduction_amount = (
            custom_amount
        )

        sheet.deduction_decision_reason = (
            reason
        )

    sheet.deduction_decision = (
        decision
    )

    sheet.deduction_decision_by = (
        decided_by
    )

    sheet.deduction_decision_at = (
        timezone.now()
    )

    sheet.version += 1

    sheet.save(
        update_fields=[
            "deduction_decision",
            "custom_deduction_amount",
            "deduction_decision_reason",
            "deduction_decision_by",
            "deduction_decision_at",
            "version",
            "updated_at",
        ]
    )

    recalculate_salary_sheet(
        sheet
    )

    action_map = {
        "system": (
            "deduction_system"
        ),

        "no_deduction": (
            "deduction_no_deduction"
        ),

        "custom": (
            "deduction_custom"
        ),
    }

    create_salary_audit_log(
        action=action_map[
            decision
        ],
        created_by=decided_by,
        payroll_batch=sheet.batch,
        salary_sheet=sheet,
        old_values=old_values,
        new_values={
            "deduction_decision": (
                sheet.deduction_decision
            ),

            "custom_deduction_amount": (
                sheet.custom_deduction_amount
            ),

            "effective_deduction": (
                sheet.effective_deduction
            ),

            "total_deduction": (
                sheet.total_deduction
            ),

            "final_salary": (
                sheet.final_salary
            ),
        },
        reason=reason,
    )

    return sheet

# ============================================================
# CALCULATION ADMIN REVIEW
# ============================================================

@transaction.atomic
def approve_salary_calculation(
    sheet,
    approved_by,
):
    sheet = (
        MonthlySalarySheet.objects
        .select_for_update()
        .get(
            id=sheet.id
        )
    )

    if sheet.status == "approved":
        raise ValueError(
            "Salary is already approved."
        )

    if (
        sheet.attendance_review_status
        != "approved"
    ):
        raise ValueError(
            (
                "Attendance must be approved "
                "before salary calculation."
            )
        )

    if sheet.is_recalculation_required:
        raise ValueError(
            (
                "Salary requires recalculation "
                "before review."
            )
        )

    if not validate_salary_attendance_snapshot(
        sheet,
        changed_by=approved_by,
    ):
        raise ValueError(
            (
                "Attendance changed. "
                "Recalculate salary first."
            )
        )

    sheet.refresh_from_db()

    if (
        sheet.calculation_review_status
        not in [
            "ready",
            "exception",
        ]
    ):
        raise ValueError(
            (
                "Salary calculation is not "
                "ready for approval."
            )
        )

    # Make sure final values are current.
    recalculate_salary_sheet(
        sheet
    )

    old_status = (
        sheet.calculation_review_status
    )

    sheet.calculation_review_status = (
        "approved"
    )

    sheet.calculation_reviewed_by = (
        approved_by
    )

    sheet.calculation_reviewed_at = (
        timezone.now()
    )

    sheet.calculation_rejected_by = None
    sheet.calculation_rejected_at = None
    sheet.calculation_rejection_reason = ""

    sheet.version += 1

    sheet.save(
        update_fields=[
            "calculation_review_status",
            "calculation_reviewed_by",
            "calculation_reviewed_at",
            "calculation_rejected_by",
            "calculation_rejected_at",
            "calculation_rejection_reason",
            "version",
            "updated_at",
        ]
    )

    create_salary_audit_log(
        action="salary_review_approved",
        created_by=approved_by,
        payroll_batch=sheet.batch,
        salary_sheet=sheet,
        old_values={
            "status": old_status,
        },
        new_values={
            "status": (
                sheet.calculation_review_status
            ),

            "effective_deduction": (
                sheet.effective_deduction
            ),

            "final_salary": (
                sheet.final_salary
            ),
        },
    )

    return sheet


@transaction.atomic
def reject_salary_calculation(
    sheet,
    rejected_by,
    reason,
):
    reason = (
        reason
        or ""
    ).strip()

    if not reason:
        raise ValueError(
            (
                "Calculation rejection "
                "reason is required."
            )
        )

    sheet = (
        MonthlySalarySheet.objects
        .select_for_update()
        .get(
            id=sheet.id
        )
    )

    if sheet.status == "approved":
        raise ValueError(
            "Approved salary cannot be rejected."
        )

    old_status = (
        sheet.calculation_review_status
    )

    sheet.calculation_review_status = (
        "rejected"
    )

    sheet.calculation_rejected_by = (
        rejected_by
    )

    sheet.calculation_rejected_at = (
        timezone.now()
    )

    sheet.calculation_rejection_reason = (
        reason
    )

    sheet.calculation_reviewed_by = None
    sheet.calculation_reviewed_at = None

    sheet.version += 1

    sheet.save(
        update_fields=[
            "calculation_review_status",
            "calculation_rejected_by",
            "calculation_rejected_at",
            "calculation_rejection_reason",
            "calculation_reviewed_by",
            "calculation_reviewed_at",
            "version",
            "updated_at",
        ]
    )

    create_salary_audit_log(
        action="salary_review_rejected",
        created_by=rejected_by,
        payroll_batch=sheet.batch,
        salary_sheet=sheet,
        old_values={
            "status": old_status,
        },
        new_values={
            "status": (
                sheet.calculation_review_status
            ),
        },
        reason=reason,
    )

    return sheet


@transaction.atomic
def approve_ready_calculations_for_month(
    year,
    month,
    approved_by,
    salary_ids=None,
    include_exceptions=False,
):
    """
    Bulk Admin approval of salary calculations.

    By default:
        only normal Ready rows

    Exception rows require explicit include_exceptions=True.

    This prevents a normal "Approve Ready" button from silently
    approving exception employees.
    """
    statuses = [
        "ready",
    ]

    if include_exceptions:
        statuses.append(
            "exception"
        )

    queryset = (
        MonthlySalarySheet.objects
        .select_for_update()
        .filter(
            year=year,
            month=month,
            status="draft",
            attendance_review_status="approved",
            calculation_review_status__in=statuses,
            is_recalculation_required=False,
        )
    )

    if salary_ids:
        queryset = queryset.filter(
            id__in=salary_ids
        )

    approved = 0
    skipped = 0

    for sheet in list(
        queryset
    ):
        try:
            approve_salary_calculation(
                sheet=sheet,
                approved_by=approved_by,
            )

            approved += 1

        except ValueError:
            skipped += 1

    batch = (
        PayrollBatch.objects
        .filter(
            year=year,
            month=month,
        )
        .first()
    )

    if batch:
        remaining = (
            MonthlySalarySheet.objects
            .filter(
                batch=batch,
                status="draft",
            )
            .exclude(
                calculation_review_status="approved"
            )
            .exists()
        )

        if not remaining:
            batch.status = (
                "ready_for_approval"
            )

            batch.salary_review_approved_by = (
                approved_by
            )

            batch.salary_review_approved_at = (
                timezone.now()
            )

            batch.version += 1

            batch.save(
                update_fields=[
                    "status",
                    "salary_review_approved_by",
                    "salary_review_approved_at",
                    "version",
                    "updated_at",
                ]
            )

    return {
        "approved": approved,
        "skipped": skipped,
    }


# ============================================================
# FINAL SALARY VALIDATION
# ============================================================

def validate_salary_before_final_approval(
    sheet,
):
    """
    Central final-approval gate.

    UI cannot bypass these rules.
    """
    errors = []

    if sheet.status == "approved":
        errors.append(
            "Salary is already approved."
        )

    if (
        sheet.attendance_review_status
        != "approved"
    ):
        errors.append(
            "Attendance is not approved."
        )

    if (
        sheet.calculation_review_status
        != "approved"
    ):
        errors.append(
            "Salary calculation is not approved."
        )

    if sheet.is_recalculation_required:
        errors.append(
            "Salary requires recalculation."
        )

    if sheet.base_salary <= 0:
        errors.append(
            "Base salary must be greater than 0."
        )

    if sheet.final_salary < 0:
        errors.append(
            "Final salary cannot be negative."
        )

    # Mathematical reconciliation.
    expected_final = (
        money(
            sheet.base_salary
            - sheet.total_deduction
            + sheet.bonus_amount
        )
    )

    if (
        sheet.manual_final_salary
        is not None
    ):
        expected_final = money(
            sheet.manual_final_salary
        )

    if (
        money(
            sheet.final_salary
        )
        != expected_final
    ):
        errors.append(
            (
                "Final salary does not match "
                "the approved calculation."
            )
        )

    return errors


# ============================================================
# FINAL APPROVAL OF ONE SALARY
# ============================================================

@transaction.atomic
def approve_salary_sheet(
    sheet,
    approved_by,
    final_comment='',
):
    """
    Approve and LOCK one salary, then immediately credit the
    approved salary to the employee wallet.

    Business rule:

        Admin Final Approve
            -> salary becomes Approved
            -> immutable approval snapshot is stored
            -> employee wallet is credited automatically

    The whole operation is atomic. If wallet credit fails, the
    salary approval is rolled back as well.

    Duplicate salary credit is prevented by the deterministic
    wallet reference used by credit_salary_to_employee_wallet().

    Backward compatibility:
    If a salary was approved by the old workflow but its wallet
    was never credited, calling this service again safely performs
    the missing wallet credit without creating a duplicate.
    """
    sheet = (
        MonthlySalarySheet.objects
        .select_for_update()
        .select_related(
            "batch"
        )
        .get(
            id=sheet.id
        )
    )


    final_comment = (
        final_comment
        or ''
    ).strip()

    # --------------------------------------------------------
    # BACKWARD-COMPATIBLE CATCH-UP
    # --------------------------------------------------------

    if sheet.status == "approved":
        if (
            sheet.is_wallet_credited
            and sheet.wallet_status == "credited"
        ):
            return sheet

        if (
            sheet.batch
            and sheet.batch.status == "closed"
        ):
            raise ValueError(
                (
                    "Salary is approved but its wallet credit "
                    "is missing. Reopen the closed payroll "
                    "before repairing this salary."
                )
            )

        credit_salary_to_employee_wallet(
            sheet=sheet,
            created_by=approved_by,
        )

        sheet.refresh_from_db()

        return sheet

    # --------------------------------------------------------
    # NORMAL FINAL APPROVAL VALIDATION
    # --------------------------------------------------------

    if (
        sheet.batch
        and sheet.batch.status in [
            "approved",
            "wallet_posted",
            "closed",
        ]
    ):
        raise ValueError(
            (
                "Payroll batch is already finalized. "
                "Reopen/correct the payroll workflow before "
                "approving a draft salary in this month."
            )
        )

    if not validate_salary_attendance_snapshot(
        sheet,
        changed_by=approved_by,
    ):
        raise ValueError(
            (
                "Attendance changed after "
                "calculation. Recalculate first."
            )
        )

    sheet.refresh_from_db()

    recalculate_salary_sheet(
        sheet
    )

    errors = (
        validate_salary_before_final_approval(
            sheet
        )
    )

    if errors:
        raise ValueError(
            " ".join(
                errors
            )
        )

    approved_at = (
        timezone.now()
    )

    sheet.status = "approved"

    sheet.approved_by = (
        approved_by
    )

    sheet.approved_at = (
        approved_at
    )

    # Immutable approval snapshot
    sheet.approved_base_salary = (
        money(
            sheet.base_salary
        )
    )

    sheet.approved_total_deduction = (
        money(
            sheet.total_deduction
        )
    )

    sheet.approved_bonus_amount = (
        money(
            sheet.bonus_amount
        )
    )

    sheet.approved_final_salary = (
        money(
            sheet.final_salary
        )
    )

    # Mark ready only inside this transaction. The next call
    # immediately changes it to credited before commit.
    sheet.wallet_status = (
        "ready"
    )

    sheet.wallet_ready_at = (
        approved_at
    )

    sheet.version += 1

    sheet.save(
        update_fields=[
            "status",
            "approved_by",
            "approved_at",
            "approved_base_salary",
            "approved_total_deduction",
            "approved_bonus_amount",
            "approved_final_salary",
            "wallet_status",
            "wallet_ready_at",
            "version",
            "updated_at",
        ]
    )

    create_salary_audit_log(
        action="salary_approved",
        created_by=approved_by,
        payroll_batch=sheet.batch,
        salary_sheet=sheet,
        new_values={
            "base_salary": (
                sheet.approved_base_salary
            ),

            "total_deduction": (
                sheet.approved_total_deduction
            ),

            "bonus": (
                sheet.approved_bonus_amount
            ),

            "final_salary": (
                sheet.approved_final_salary
            ),

            "wallet_credit": (
                "automatic"
            ),

            "final_approval_comment": (
                final_comment
            ),
        },
        reason=(
            final_comment
            or None
        ),
    )

    # --------------------------------------------------------
    # AUTOMATIC EMPLOYEE WALLET CREDIT
    #
    # This call is part of the same outer transaction.
    # If it fails, the salary approval above is rolled back.
    # --------------------------------------------------------

    credit_salary_to_employee_wallet(
        sheet=sheet,
        created_by=approved_by,
    )

    sheet.refresh_from_db()

    return sheet


# ============================================================
# MONTHLY PAYROLL VALIDATION
# ============================================================

def get_payroll_batch_validation(
    batch,
):
    """
    Validate full monthly payroll before one-click final approval.

    For zero-mistake final approval we require all current salary
    drafts in the batch to have passed both Admin approval gates.
    """
    sheets = list(
        MonthlySalarySheet.objects
        .filter(
            batch=batch
        )
        .select_related(
            "employee"
        )
    )

    expected_employee_ids = set(
        EmployeeSalary.objects
        .filter(
            is_active=True,
            setup_status="approved",
            employee__is_active=True,
        )
        .values_list(
            "employee_id",
            flat=True,
        )
    )

    generated_employee_ids = {
        sheet.employee_id
        for sheet in sheets
    }

    missing_employee_ids = (
        expected_employee_ids
        - generated_employee_ids
    )

    problems = []

    if missing_employee_ids:
        problems.append({
            "type": "missing_salary",
            "count": len(
                missing_employee_ids
            ),
            "message": (
                f"{len(missing_employee_ids)} "
                "active employee(s) do not have "
                "a salary sheet for this month."
            ),
        })

    for sheet in sheets:
        if (
            sheet.status
            == "approved"
        ):
            continue

        errors = (
            validate_salary_before_final_approval(
                sheet
            )
        )

        if errors:
            problems.append({
                "type": "salary",
                "salary_id": (
                    sheet.id
                ),
                "employee_id": (
                    sheet.employee_id
                ),
                "employee": (
                    sheet.employee.get_full_name()
                    or sheet.employee.username
                ),
                "errors": errors,
            })

    return {
        "valid": (
            len(
                problems
            )
            == 0
        ),

        "problems": (
            problems
        ),

        "total_sheets": (
            len(
                sheets
            )
        ),

        "missing_employee_ids": (
            list(
                missing_employee_ids
            )
        ),
    }


# ============================================================
# ONE-CLICK MONTHLY FINAL APPROVAL
# ============================================================

@transaction.atomic
def approve_payroll_batch(
    batch,
    approved_by,
):
    """
    One-click final monthly salary approval.

    Important:
    - System never performs this automatically.
    - Every attendance must already be Admin approved.
    - Every salary calculation must already be Admin approved.
    - No stale/recalculation-required salary allowed.
    - No employee salary sheet may be missing.
    - Final salary approval automatically credits each employee
      wallet in the same database transaction.
    - The batch moves directly to wallet_posted after successful
      reconciliation because no separate wallet-post step is
      required anymore.

    Backward compatibility:
    An old batch already in Approved state can still be passed to
    this function. Missing wallet credits are safely completed by
    the legacy/catch-up wallet posting service.
    """
    batch = (
        PayrollBatch.objects
        .select_for_update()
        .get(
            id=batch.id
        )
    )

    if batch.status == "closed":
        raise ValueError(
            "Closed payroll cannot be approved."
        )

    if batch.status == "wallet_posted":
        reconciliation = (
            reconcile_payroll_batch(
                batch
            )
        )

        if not reconciliation[
            "matches"
        ]:
            raise ValueError(
                (
                    "Payroll is marked wallet posted, "
                    "but wallet reconciliation does not match."
                )
            )

        return batch

    if batch.status == "approved":
        result = (
            post_payroll_batch_to_wallets(
                batch=batch,
                posted_by=approved_by,
            )
        )

        return result[
            "batch"
        ]

    validation = (
        get_payroll_batch_validation(
            batch
        )
    )

    if not validation[
        "valid"
    ]:
        raise ValueError(
            (
                "Payroll cannot be approved. "
                "Pending, exception, stale or "
                "missing salary records still exist."
            )
        )

    sheets = list(
        MonthlySalarySheet.objects
        .select_for_update()
        .filter(
            batch=batch
        )
        .order_by(
            "id"
        )
    )

    for sheet in sheets:
        if sheet.status != "approved":
            approve_salary_sheet(
                sheet=sheet,
                approved_by=approved_by,
            )

        elif (
            not sheet.is_wallet_credited
            or sheet.wallet_status != "credited"
        ):
            # Catch up salary rows that were approved under the
            # previous workflow where wallet credit was separate.
            credit_salary_to_employee_wallet(
                sheet=sheet,
                created_by=approved_by,
            )

    # Refresh approved snapshots and wallet states.
    approved_sheets = list(
        MonthlySalarySheet.objects
        .filter(
            batch=batch,
            status="approved",
        )
        .order_by(
            "id"
        )
    )

    approved_employee_count = len(
        approved_sheets
    )

    total_base = sum(
        (
            money(
                sheet.approved_base_salary
                or sheet.base_salary
            )
            for sheet
            in approved_sheets
        ),
        Decimal("0.00"),
    )

    total_deduction = sum(
        (
            money(
                sheet.approved_total_deduction
                if (
                    sheet.approved_total_deduction
                    is not None
                )
                else sheet.total_deduction
            )
            for sheet
            in approved_sheets
        ),
        Decimal("0.00"),
    )

    total_bonus = sum(
        (
            money(
                sheet.approved_bonus_amount
                if (
                    sheet.approved_bonus_amount
                    is not None
                )
                else sheet.bonus_amount
            )
            for sheet
            in approved_sheets
        ),
        Decimal("0.00"),
    )

    total_final = sum(
        (
            money(
                sheet.approved_final_salary
                if (
                    sheet.approved_final_salary
                    is not None
                )
                else sheet.final_salary
            )
            for sheet
            in approved_sheets
        ),
        Decimal("0.00"),
    )

    reconciliation = (
        reconcile_payroll_batch(
            batch
        )
    )

    if not reconciliation[
        "matches"
    ]:
        raise ValueError(
            (
                "Wallet reconciliation failed during final "
                "payroll approval. The whole approval has been "
                "rolled back."
            )
        )

    completed_at = (
        timezone.now()
    )

    # Wallets are already credited, so the batch is fully posted.
    batch.status = (
        "wallet_posted"
    )

    batch.final_approved_by = (
        approved_by
    )

    batch.final_approved_at = (
        completed_at
    )

    batch.wallet_posted_by = (
        approved_by
    )

    batch.wallet_posted_at = (
        completed_at
    )

    batch.approved_employee_count = (
        approved_employee_count
    )

    batch.approved_total_base_salary = (
        money(
            total_base
        )
    )

    batch.approved_total_deduction = (
        money(
            total_deduction
        )
    )

    batch.approved_total_bonus = (
        money(
            total_bonus
        )
    )

    batch.approved_total_final_salary = (
        money(
            total_final
        )
    )

    batch.version += 1

    batch.save(
        update_fields=[
            "status",
            "final_approved_by",
            "final_approved_at",
            "wallet_posted_by",
            "wallet_posted_at",
            "approved_employee_count",
            "approved_total_base_salary",
            "approved_total_deduction",
            "approved_total_bonus",
            "approved_total_final_salary",
            "version",
            "updated_at",
        ]
    )

    create_salary_audit_log(
        action="payroll_batch_approved",
        created_by=approved_by,
        payroll_batch=batch,
        new_values={
            "status": (
                batch.status
            ),

            "employee_count": (
                batch.approved_employee_count
            ),

            "base_salary": (
                batch.approved_total_base_salary
            ),

            "deduction": (
                batch.approved_total_deduction
            ),

            "bonus": (
                batch.approved_total_bonus
            ),

            "final_salary": (
                batch.approved_total_final_salary
            ),

            "wallet_credit": (
                "automatic"
            ),

            "reconciliation": (
                reconciliation
            ),
        },
    )

    return batch


# ============================================================
# EMPLOYEE WALLET HELPERS
# ============================================================

def get_or_create_employee_wallet(
    employee,
):
    wallet, created = (
        EmployeeWallet.objects
        .get_or_create(
            employee=employee,
            defaults={
                "current_balance": (
                    Decimal("0.00")
                ),

                "total_salary_credit": (
                    Decimal("0.00")
                ),

                "total_external_deposit": (
                    Decimal("0.00")
                ),

                "total_paid": (
                    Decimal("0.00")
                ),

                "total_advance": (
                    Decimal("0.00")
                ),

                "total_manual_credit": (
                    Decimal("0.00")
                ),

                "total_manual_debit": (
                    Decimal("0.00")
                ),
            },
        )
    )

    return wallet


def get_or_create_company_wallet(
    created_by=None,
):
    wallet = (
        CompanyWallet.objects
        .filter(
            is_active=True
        )
        .order_by(
            "id"
        )
        .first()
    )

    if wallet:
        return wallet

    wallet = (
        CompanyWallet.objects
        .create(
            name="Company Wallet",

            opening_balance=(
                Decimal(
                    "10000000.00"
                )
            ),

            current_balance=(
                Decimal(
                    "10000000.00"
                )
            ),

            total_in=(
                Decimal("0.00")
            ),

            total_out=(
                Decimal("0.00")
            ),

            is_active=True,

            created_by=created_by,
            updated_by=created_by,
        )
    )

    CompanyWalletTransaction.objects.create(
        company_wallet=wallet,

        transaction_type=(
            "opening_balance"
        ),

        direction="in",

        amount=(
            Decimal(
                "10000000.00"
            )
        ),

        balance_before=(
            Decimal("0.00")
        ),

        balance_after=(
            wallet.current_balance
        ),

        comment=(
            "Opening balance created "
            "automatically. Default company "
            "wallet balance is 1 crore."
        ),

        created_by=created_by,
    )

    return wallet


# ============================================================
# EMPLOYEE WALLET TRANSACTION
# ============================================================

@transaction.atomic
def create_employee_wallet_transaction(
    employee,
    transaction_type,
    direction,
    amount,
    comment,
    created_by=None,
    salary_sheet=None,
    reference="",
):
    amount = money(
        amount
    )

    if amount <= 0:
        raise ValueError(
            (
                "Transaction amount must "
                "be greater than 0."
            )
        )

    if direction not in [
        "credit",
        "debit",
    ]:
        raise ValueError(
            (
                "Employee wallet direction "
                "must be credit or debit."
            )
        )

    reference = (
        reference
        or ""
    ).strip()

    # --------------------------------------------------------
    # DUPLICATE PROTECTION
    # --------------------------------------------------------

    if reference:
        existing = (
            EmployeeWalletTransaction.objects
            .filter(
                reference=reference
            )
            .first()
        )

        if existing:
            return existing

    wallet = (
        get_or_create_employee_wallet(
            employee
        )
    )

    wallet = (
        EmployeeWallet.objects
        .select_for_update()
        .get(
            id=wallet.id
        )
    )

    balance_before = money(
        wallet.current_balance
    )

    if direction == "credit":
        balance_after = money(
            balance_before
            + amount
        )

    else:
        balance_after = money(
            balance_before
            - amount
        )

    transaction_obj = (
        EmployeeWalletTransaction.objects
        .create(
            employee=employee,
            wallet=wallet,
            salary_sheet=salary_sheet,
            transaction_type=(
                transaction_type
            ),
            direction=direction,
            amount=amount,
            balance_before=(
                balance_before
            ),
            balance_after=(
                balance_after
            ),
            reference=reference,
            comment=comment,
            created_by=created_by,
        )
    )

    wallet.current_balance = (
        balance_after
    )

    wallet.last_transaction_at = (
        timezone.now()
    )

    if (
        transaction_type
        == "salary_credit"
    ):
        wallet.total_salary_credit = (
            money(
                wallet.total_salary_credit
                + amount
            )
        )

    elif (
        transaction_type
        == "salary_reversal"
    ):
        wallet.total_salary_credit = (
            money(
                wallet.total_salary_credit
                - amount
            )
        )

    elif (
        transaction_type
        == "external_deposit"
    ):
        wallet.total_external_deposit = (
            money(
                wallet.total_external_deposit
                + amount
            )
        )

    elif (
        transaction_type
        == "cash_payment"
    ):
        wallet.total_paid = (
            money(
                wallet.total_paid
                + amount
            )
        )

    elif (
        transaction_type
        == "advance_payment"
    ):
        wallet.total_advance = (
            money(
                wallet.total_advance
                + amount
            )
        )

    elif transaction_type in [
        "manual_credit",
        "correction_credit",
    ]:
        wallet.total_manual_credit = (
            money(
                wallet.total_manual_credit
                + amount
            )
        )

    elif transaction_type in [
        "manual_debit",
        "correction_debit",
    ]:
        wallet.total_manual_debit = (
            money(
                wallet.total_manual_debit
                + amount
            )
        )

    wallet.save(
        update_fields=[
            "current_balance",
            "total_salary_credit",
            "total_external_deposit",
            "total_paid",
            "total_advance",
            "total_manual_credit",
            "total_manual_debit",
            "last_transaction_at",
            "updated_at",
        ]
    )

    return transaction_obj


# ============================================================
# COMPANY WALLET TRANSACTION
# ============================================================

@transaction.atomic
def create_company_wallet_transaction(
    transaction_type,
    direction,
    amount,
    comment,
    created_by=None,
    employee=None,
    employee_wallet_transaction=None,
    salary_sheet=None,
):
    amount = money(
        amount
    )

    if amount <= 0:
        raise ValueError(
            (
                "Company wallet transaction "
                "amount must be greater than 0."
            )
        )

    if direction not in [
        "in",
        "out",
    ]:
        raise ValueError(
            (
                "Company wallet direction "
                "must be in or out."
            )
        )

    wallet = (
        get_or_create_company_wallet(
            created_by=created_by
        )
    )

    wallet = (
        CompanyWallet.objects
        .select_for_update()
        .get(
            id=wallet.id
        )
    )

    balance_before = money(
        wallet.current_balance
    )

    if direction == "in":
        balance_after = money(
            balance_before
            + amount
        )

        wallet.total_in = money(
            wallet.total_in
            + amount
        )

    else:
        balance_after = money(
            balance_before
            - amount
        )

        wallet.total_out = money(
            wallet.total_out
            + amount
        )

    transaction_obj = (
        CompanyWalletTransaction.objects
        .create(
            company_wallet=wallet,
            employee=employee,
            employee_wallet_transaction=(
                employee_wallet_transaction
            ),
            salary_sheet=salary_sheet,
            transaction_type=(
                transaction_type
            ),
            direction=direction,
            amount=amount,
            balance_before=(
                balance_before
            ),
            balance_after=(
                balance_after
            ),
            comment=comment,
            created_by=created_by,
        )
    )

    wallet.current_balance = (
        balance_after
    )

    wallet.updated_by = (
        created_by
    )

    wallet.save(
        update_fields=[
            "current_balance",
            "total_in",
            "total_out",
            "updated_by",
            "updated_at",
        ]
    )

    return transaction_obj


# ============================================================
# NORMAL WALLET BUSINESS ACTIONS
# ============================================================

@transaction.atomic
def add_external_deposit(
    employee,
    amount,
    comment,
    created_by=None,
):
    """
    Employee gives externally received money to company/admin.

    Employee wallet:
        + amount

    Company wallet:
        + amount
    """
    employee_tx = (
        create_employee_wallet_transaction(
            employee=employee,
            transaction_type=(
                "external_deposit"
            ),
            direction="credit",
            amount=amount,
            comment=comment,
            created_by=created_by,
        )
    )

    create_company_wallet_transaction(
        transaction_type=(
            "external_deposit_received"
        ),
        direction="in",
        amount=amount,
        comment=comment,
        created_by=created_by,
        employee=employee,
        employee_wallet_transaction=(
            employee_tx
        ),
    )

    return employee_tx


@transaction.atomic
def add_cash_payment(
    employee,
    amount,
    comment,
    created_by=None,
    salary_sheet=None,
):
    """
    Company physically pays employee.

    Employee wallet:
        - amount

    Company wallet:
        - amount
    """
    employee_tx = (
        create_employee_wallet_transaction(
            employee=employee,
            transaction_type=(
                "cash_payment"
            ),
            direction="debit",
            amount=amount,
            comment=comment,
            created_by=created_by,
            salary_sheet=salary_sheet,
        )
    )

    create_company_wallet_transaction(
        transaction_type=(
            "salary_cash_payment"
        ),
        direction="out",
        amount=amount,
        comment=comment,
        created_by=created_by,
        employee=employee,
        employee_wallet_transaction=(
            employee_tx
        ),
        salary_sheet=salary_sheet,
    )

    return employee_tx


@transaction.atomic
def add_advance_payment(
    employee,
    amount,
    comment,
    created_by=None,
):
    employee_tx = (
        create_employee_wallet_transaction(
            employee=employee,
            transaction_type=(
                "advance_payment"
            ),
            direction="debit",
            amount=amount,
            comment=comment,
            created_by=created_by,
        )
    )

    create_company_wallet_transaction(
        transaction_type=(
            "advance_cash_payment"
        ),
        direction="out",
        amount=amount,
        comment=comment,
        created_by=created_by,
        employee=employee,
        employee_wallet_transaction=(
            employee_tx
        ),
    )

    return employee_tx


@transaction.atomic
def add_manual_employee_credit(
    employee,
    amount,
    comment,
    created_by=None,
):
    return (
        create_employee_wallet_transaction(
            employee=employee,
            transaction_type=(
                "manual_credit"
            ),
            direction="credit",
            amount=amount,
            comment=comment,
            created_by=created_by,
        )
    )


@transaction.atomic
def add_manual_employee_debit(
    employee,
    amount,
    comment,
    created_by=None,
):
    return (
        create_employee_wallet_transaction(
            employee=employee,
            transaction_type=(
                "manual_debit"
            ),
            direction="debit",
            amount=amount,
            comment=comment,
            created_by=created_by,
        )
    )



# ============================================================
# SALARY WALLET REFERENCE
# ============================================================

def make_salary_wallet_reference(
    sheet,
    credit_number=1,
):
    """
    Stable salary credit reference.

    The first approval keeps the original deterministic reference.

    If an approved salary is later unlocked, its wallet credit is
    reversed. A later re-approval must create a NEW credit instead of
    incorrectly reusing the already-reversed first credit. Re-approval
    cycles therefore use a deterministic numbered suffix.
    """
    base_reference = (
        f"SALARY-"
        f"{sheet.year:04d}-"
        f"{sheet.month:02d}-"
        f"EMPLOYEE-"
        f"{sheet.employee_id}-"
        f"SHEET-"
        f"{sheet.id}"
    )

    try:
        credit_number = int(
            credit_number
            or 1
        )
    except (
        TypeError,
        ValueError,
    ):
        credit_number = 1

    if credit_number <= 1:
        return base_reference

    return (
        f"{base_reference}-"
        f"CREDIT-{credit_number}"
    )


def make_salary_wallet_reversal_reference(
    sheet,
    credit_transaction,
):
    """
    One deterministic reversal reference per salary-credit transaction.
    """
    return (
        f"SALARY-REVERSAL-"
        f"{sheet.id}-"
        f"{credit_transaction.id}"
    )


def get_salary_credit_transactions(
    sheet,
):
    """
    Return all salary-credit transactions for one salary sheet.
    """
    return list(
        EmployeeWalletTransaction.objects
        .filter(
            salary_sheet=sheet,
            transaction_type="salary_credit",
            direction="credit",
        )
        .order_by(
            "-id"
        )
    )


def get_salary_reversal_reference_set(
    sheet,
):
    """
    Return reversal references already recorded for this salary sheet.
    """
    return set(
        EmployeeWalletTransaction.objects
        .filter(
            salary_sheet=sheet,
            transaction_type="salary_reversal",
            direction="debit",
        )
        .values_list(
            "reference",
            flat=True,
        )
    )


def get_active_salary_credit_transaction(
    sheet,
):
    """
    Return the newest salary credit that has not been reversed.

    This is the authoritative wallet-credit state. It prevents a salary
    from being marked Credited merely because an old, already-reversed
    salary_credit row still exists.
    """
    credits = (
        get_salary_credit_transactions(
            sheet
        )
    )

    if not credits:
        return None

    reversal_references = (
        get_salary_reversal_reference_set(
            sheet
        )
    )

    for credit in credits:
        expected_reversal = (
            make_salary_wallet_reversal_reference(
                sheet,
                credit,
            )
        )

        if (
            expected_reversal
            not in reversal_references
        ):
            return credit

    return None


# ============================================================
# CREDIT APPROVED SALARY
# ============================================================

@transaction.atomic
def credit_salary_to_employee_wallet(
    sheet,
    created_by=None,
):
    """
    Credit an approved salary to the employee wallet.

    Final salary approval calls this automatically.

    Important safety rules:

    - salary must be Approved;
    - a closed payroll cannot receive a missing/new credit;
    - one active salary credit can exist at a time;
    - a previous credit that was reversed does NOT block a later
      re-approval credit;
    - every re-approval credit gets a new deterministic reference;
    - retrying the same approval remains idempotent because the salary
      sheet is locked and an existing active credit is reused;
    - the active wallet credit amount must match the approved salary.
    """
    sheet = (
        MonthlySalarySheet.objects
        .select_for_update()
        .select_related(
            "batch"
        )
        .get(
            id=sheet.id
        )
    )

    if sheet.status != "approved":
        raise ValueError(
            (
                "Salary must be approved "
                "before wallet credit."
            )
        )

    amount = money(
        (
            sheet.approved_final_salary
            if (
                sheet.approved_final_salary
                is not None
            )
            else sheet.final_salary
        )
    )

    if amount < 0:
        raise ValueError(
            "Approved salary cannot be negative."
        )

    active_credit = (
        get_active_salary_credit_transaction(
            sheet
        )
    )

    # --------------------------------------------------------
    # EXISTING ACTIVE CREDIT
    #
    # Reconcile the salary flags instead of crediting twice.
    # --------------------------------------------------------

    if active_credit:
        if (
            money(
                active_credit.amount
            )
            != amount
        ):
            raise ValueError(
                (
                    "Existing active salary wallet credit "
                    "does not match the approved final salary. "
                    "Unlock/reverse the salary before changing "
                    "the approved amount."
                )
            )

        sheet.is_wallet_credited = True
        sheet.wallet_status = "credited"
        sheet.wallet_reference = (
            active_credit.reference
        )

        if not sheet.wallet_credited_at:
            sheet.wallet_credited_at = (
                active_credit.created_at
            )

        sheet.wallet_reversed_at = None

        sheet.save(
            update_fields=[
                "is_wallet_credited",
                "wallet_status",
                "wallet_reference",
                "wallet_credited_at",
                "wallet_reversed_at",
                "updated_at",
            ]
        )

        return active_credit

    # --------------------------------------------------------
    # CLOSED MONTH SAFETY
    #
    # Existing active credit reconciliation above is harmless,
    # but a closed month must not receive a new/missing credit.
    # --------------------------------------------------------

    if (
        sheet.batch
        and sheet.batch.status == "closed"
    ):
        raise ValueError(
            (
                "Payroll month is closed. "
                "Reopen the payroll before creating "
                "a missing salary wallet credit."
            )
        )

    # --------------------------------------------------------
    # ZERO SALARY
    #
    # No useless transaction row is created. Unlock/reversal
    # understands this zero-credit state and can reverse the
    # posting state without looking for a wallet transaction.
    # --------------------------------------------------------

    if amount == 0:
        sheet.is_wallet_credited = True
        sheet.wallet_status = "credited"
        sheet.wallet_reference = (
            make_salary_wallet_reference(
                sheet,
                1,
            )
        )
        sheet.wallet_credited_at = (
            timezone.now()
        )
        sheet.wallet_reversed_at = None

        sheet.save(
            update_fields=[
                "is_wallet_credited",
                "wallet_status",
                "wallet_reference",
                "wallet_credited_at",
                "wallet_reversed_at",
                "updated_at",
            ]
        )

        create_salary_audit_log(
            action="wallet_credited",
            created_by=created_by,
            payroll_batch=sheet.batch,
            salary_sheet=sheet,
            new_values={
                "amount": (
                    Decimal("0.00")
                ),
                "reference": (
                    sheet.wallet_reference
                ),
                "zero_amount": True,
            },
        )

        return None

    # --------------------------------------------------------
    # NEW CREDIT CYCLE
    #
    # If all earlier credits were reversed, create the next
    # deterministic credit reference rather than reusing an old
    # reversed credit.
    # --------------------------------------------------------

    previous_credit_count = (
        EmployeeWalletTransaction.objects
        .filter(
            salary_sheet=sheet,
            transaction_type="salary_credit",
            direction="credit",
        )
        .count()
    )

    credit_number = (
        previous_credit_count
        + 1
    )

    reference = (
        make_salary_wallet_reference(
            sheet,
            credit_number,
        )
    )

    transaction_obj = (
        create_employee_wallet_transaction(
            employee=sheet.employee,
            transaction_type="salary_credit",
            direction="credit",
            amount=amount,
            comment=(
                f"Approved salary credited "
                f"for {sheet.month}/{sheet.year}."
            ),
            created_by=created_by,
            salary_sheet=sheet,
            reference=reference,
        )
    )

    # create_employee_wallet_transaction() has global reference
    # idempotency. If it returned an old transaction unexpectedly,
    # its amount must still agree with the immutable approval amount.
    if (
        transaction_obj
        and money(
            transaction_obj.amount
        )
        != amount
    ):
        raise ValueError(
            (
                "Salary wallet reference already exists "
                "with a different amount."
            )
        )

    sheet.is_wallet_credited = True
    sheet.wallet_status = "credited"
    sheet.wallet_reference = reference
    sheet.wallet_credited_at = (
        timezone.now()
    )
    sheet.wallet_reversed_at = None

    sheet.save(
        update_fields=[
            "is_wallet_credited",
            "wallet_status",
            "wallet_reference",
            "wallet_credited_at",
            "wallet_reversed_at",
            "updated_at",
        ]
    )

    create_salary_audit_log(
        action="wallet_credited",
        created_by=created_by,
        payroll_batch=sheet.batch,
        salary_sheet=sheet,
        new_values={
            "amount": amount,
            "reference": reference,
            "credit_number": (
                credit_number
            ),
        },
    )

    return transaction_obj


# ============================================================
# REVERSE SALARY CREDIT
# ============================================================

@transaction.atomic
def reverse_salary_from_employee_wallet(
    sheet,
    created_by=None,
    comment=None,
):
    """
    Reverse the currently ACTIVE salary wallet credit.

    The reversal always uses the exact original credit transaction
    amount. It never uses a recalculated/current salary amount.

    This function is cycle-safe:

        approve -> credit #1
        unlock  -> reverse credit #1
        approve -> credit #2
        unlock  -> reverse credit #2

    A zero-value salary has no wallet transaction, so its credited
    posting state is reversed without creating a zero debit row.
    """
    sheet = (
        MonthlySalarySheet.objects
        .select_for_update()
        .select_related(
            "batch"
        )
        .get(
            id=sheet.id
        )
    )

    if (
        not sheet.is_wallet_credited
        and sheet.wallet_status != "credited"
    ):
        return None

    approved_amount = money(
        (
            sheet.approved_final_salary
            if (
                sheet.approved_final_salary
                is not None
            )
            else sheet.final_salary
        )
    )

    active_credit = (
        get_active_salary_credit_transaction(
            sheet
        )
    )

    # --------------------------------------------------------
    # ZERO-SALARY POSTING
    # --------------------------------------------------------

    if (
        active_credit is None
        and approved_amount == 0
    ):
        reversed_at = (
            timezone.now()
        )

        sheet.is_wallet_credited = False
        sheet.wallet_status = "reversed"
        sheet.wallet_reversed_at = (
            reversed_at
        )

        sheet.save(
            update_fields=[
                "is_wallet_credited",
                "wallet_status",
                "wallet_reversed_at",
                "updated_at",
            ]
        )

        create_salary_audit_log(
            action="wallet_reversed",
            created_by=created_by,
            payroll_batch=sheet.batch,
            salary_sheet=sheet,
            old_values={
                "credited_amount": (
                    Decimal("0.00")
                ),
            },
            new_values={
                "wallet_status": (
                    "reversed"
                ),
                "zero_amount": True,
            },
            reason=(
                comment
                or (
                    f"Zero salary posting reversed "
                    f"for {sheet.month}/{sheet.year}."
                )
            ),
        )

        return None

    # --------------------------------------------------------
    # STATE RECONCILIATION
    #
    # If every credit is already reversed but the sheet flags
    # still say Credited, repair the flags from the latest
    # deterministic reversal instead of creating a duplicate.
    # --------------------------------------------------------

    if active_credit is None:
        credits = (
            get_salary_credit_transactions(
                sheet
            )
        )

        if credits:
            latest_credit = credits[
                0
            ]

            reversal_reference = (
                make_salary_wallet_reversal_reference(
                    sheet,
                    latest_credit,
                )
            )

            existing_reversal = (
                EmployeeWalletTransaction.objects
                .filter(
                    salary_sheet=sheet,
                    transaction_type="salary_reversal",
                    direction="debit",
                    reference=(
                        reversal_reference
                    ),
                )
                .first()
            )

            if existing_reversal:
                sheet.is_wallet_credited = False
                sheet.wallet_status = "reversed"
                sheet.wallet_reference = (
                    latest_credit.reference
                )
                sheet.wallet_reversed_at = (
                    existing_reversal.created_at
                )

                sheet.save(
                    update_fields=[
                        "is_wallet_credited",
                        "wallet_status",
                        "wallet_reference",
                        "wallet_reversed_at",
                        "updated_at",
                    ]
                )

                return existing_reversal

        raise ValueError(
            (
                "Salary is marked wallet credited "
                "but no active salary credit transaction "
                "was found."
            )
        )

    reversal_reference = (
        make_salary_wallet_reversal_reference(
            sheet,
            active_credit,
        )
    )

    existing_reversal = (
        EmployeeWalletTransaction.objects
        .filter(
            salary_sheet=sheet,
            transaction_type="salary_reversal",
            direction="debit",
            reference=(
                reversal_reference
            ),
        )
        .first()
    )

    if existing_reversal:
        sheet.is_wallet_credited = False
        sheet.wallet_status = "reversed"
        sheet.wallet_reference = (
            active_credit.reference
        )
        sheet.wallet_reversed_at = (
            existing_reversal.created_at
        )

        sheet.save(
            update_fields=[
                "is_wallet_credited",
                "wallet_status",
                "wallet_reference",
                "wallet_reversed_at",
                "updated_at",
            ]
        )

        return existing_reversal

    amount = money(
        active_credit.amount
    )

    if not comment:
        comment = (
            f"Salary credit reversed "
            f"for {sheet.month}/{sheet.year}."
        )

    transaction_obj = (
        create_employee_wallet_transaction(
            employee=sheet.employee,
            transaction_type="salary_reversal",
            direction="debit",
            amount=amount,
            comment=comment,
            created_by=created_by,
            salary_sheet=sheet,
            reference=reversal_reference,
        )
    )

    sheet.is_wallet_credited = False
    sheet.wallet_status = "reversed"
    sheet.wallet_reference = (
        active_credit.reference
    )
    sheet.wallet_reversed_at = (
        timezone.now()
    )

    sheet.save(
        update_fields=[
            "is_wallet_credited",
            "wallet_status",
            "wallet_reference",
            "wallet_reversed_at",
            "updated_at",
        ]
    )

    create_salary_audit_log(
        action="wallet_reversed",
        created_by=created_by,
        payroll_batch=sheet.batch,
        salary_sheet=sheet,
        old_values={
            "credited_amount": amount,
            "credit_reference": (
                active_credit.reference
            ),
        },
        new_values={
            "wallet_status": "reversed",
            "reversal_reference": (
                reversal_reference
            ),
        },
        reason=comment,
    )

    return transaction_obj

# ============================================================
# POST WHOLE PAYROLL TO WALLETS
# ============================================================

@transaction.atomic
def post_payroll_batch_to_wallets(
    batch,
    posted_by,
):
    """
    Backward-compatible/catch-up wallet posting service.

    New workflow:
        final salary approval automatically credits the employee
        wallet, so this function is normally not required.

    Old workflow compatibility:
        a payroll batch that was approved before automatic wallet
        credit can still use this function to safely credit any
        missing employee wallets.

    Entire catch-up operation is atomic. Duplicate salary credits
    are prevented by credit_salary_to_employee_wallet().
    """
    batch = (
        PayrollBatch.objects
        .select_for_update()
        .get(
            id=batch.id
        )
    )

    if batch.status == "closed":
        raise ValueError(
            (
                "Closed payroll cannot receive new wallet "
                "credits. Reopen the payroll first."
            )
        )

    if batch.status == "wallet_posted":
        reconciliation = (
            reconcile_payroll_batch(
                batch
            )
        )

        if not reconciliation[
            "matches"
        ]:
            raise ValueError(
                (
                    "Payroll is already marked wallet posted, "
                    "but wallet reconciliation does not match."
                )
            )

        already_posted_count = (
            MonthlySalarySheet.objects
            .filter(
                batch=batch,
                status="approved",
                is_wallet_credited=True,
                wallet_status="credited",
            )
            .count()
        )

        return {
            "batch": batch,
            "posted": 0,
            "already_posted": (
                already_posted_count
            ),
            "reconciliation": (
                reconciliation
            ),
        }

    if batch.status != "approved":
        raise ValueError(
            (
                "Payroll must be finally approved "
                "before wallet catch-up posting."
            )
        )

    sheets = list(
        MonthlySalarySheet.objects
        .select_for_update()
        .filter(
            batch=batch,
            status="approved",
        )
        .order_by(
            "id"
        )
    )

    if (
        batch.approved_employee_count
        and len(
            sheets
        ) != batch.approved_employee_count
    ):
        raise ValueError(
            (
                "Approved salary count does not "
                "match payroll batch snapshot."
            )
        )

    posted_count = 0
    already_posted_count = 0

    for sheet in sheets:
        if (
            sheet.is_wallet_credited
            and sheet.wallet_status == "credited"
        ):
            already_posted_count += 1
            continue

        credit_salary_to_employee_wallet(
            sheet=sheet,
            created_by=posted_by,
        )

        posted_count += 1

    reconciliation = (
        reconcile_payroll_batch(
            batch
        )
    )

    if not reconciliation[
        "matches"
    ]:
        raise ValueError(
            (
                "Wallet reconciliation failed. "
                "Payroll wallet catch-up has been "
                "rolled back."
            )
        )

    batch.status = (
        "wallet_posted"
    )

    batch.wallet_posted_by = (
        posted_by
    )

    batch.wallet_posted_at = (
        timezone.now()
    )

    batch.version += 1

    batch.save(
        update_fields=[
            "status",
            "wallet_posted_by",
            "wallet_posted_at",
            "version",
            "updated_at",
        ]
    )

    return {
        "batch": batch,
        "posted": posted_count,
        "already_posted": (
            already_posted_count
        ),
        "reconciliation": (
            reconciliation
        ),
    }


# ============================================================
# PAYROLL RECONCILIATION
# ============================================================

def reconcile_payroll_batch(
    batch,
):
    """
    Check:

        Approved payroll total
            ==
        Net employee salary wallet credit

    Reversal transactions are subtracted.
    """
    sheets = (
        MonthlySalarySheet.objects
        .filter(
            batch=batch,
            status="approved",
        )
    )

    expected = sum(
        (
            money(
                (
                    sheet.approved_final_salary
                    if (
                        sheet.approved_final_salary
                        is not None
                    )
                    else sheet.final_salary
                )
            )
            for sheet in sheets
        ),
        Decimal("0.00"),
    )

    salary_credits = (
        EmployeeWalletTransaction.objects
        .filter(
            salary_sheet__batch=batch,
            transaction_type="salary_credit",
            direction="credit",
        )
    )

    salary_reversals = (
        EmployeeWalletTransaction.objects
        .filter(
            salary_sheet__batch=batch,
            transaction_type="salary_reversal",
            direction="debit",
        )
    )

    credit_total = sum(
        (
            money(
                item.amount
            )
            for item
            in salary_credits
        ),
        Decimal("0.00"),
    )

    reversal_total = sum(
        (
            money(
                item.amount
            )
            for item
            in salary_reversals
        ),
        Decimal("0.00"),
    )

    net_wallet_credit = money(
        credit_total
        - reversal_total
    )

    expected = money(
        expected
    )

    difference = money(
        expected
        - net_wallet_credit
    )

    return {
        "expected_payroll_total": (
            expected
        ),

        "wallet_credit_total": (
            money(
                credit_total
            )
        ),

        "wallet_reversal_total": (
            money(
                reversal_total
            )
        ),

        "net_wallet_credit": (
            net_wallet_credit
        ),

        "difference": (
            difference
        ),

        "matches": (
            difference
            == Decimal("0.00")
        ),
    }



# ============================================================
# UNLOCK APPROVED SALARY
# ============================================================

@transaction.atomic
def unlock_salary_sheet(
    sheet,
    unlocked_by,
    reason,
):
    """
    Safely unlock one approved salary.

    Workflow:

        approved salary
            ->
        reverse the currently active salary wallet credit
            ->
        salary becomes Draft
            ->
        calculation becomes Recalculation Required
            ->
        monthly payroll batch is moved back to Salary Review when
        it had already reached a final/posting state

    Closed payroll must be reopened first.

    Lock order is intentionally:

        payroll batch
            ->
        salary sheet
            ->
        employee wallet

    so bulk unlock remains safe with payroll approval/posting work.
    """
    reason = (
        reason
        or ""
    ).strip()

    if not reason:
        raise ValueError(
            "Unlock reason is required."
        )

    # Read only IDs first so the lock order can start with batch.
    sheet_reference = (
        MonthlySalarySheet.objects
        .only(
            "id",
            "batch_id",
        )
        .get(
            id=sheet.id
        )
    )

    locked_batch = None
    old_batch_status = None

    if sheet_reference.batch_id:
        locked_batch = (
            PayrollBatch.objects
            .select_for_update()
            .get(
                id=sheet_reference.batch_id
            )
        )

        old_batch_status = (
            locked_batch.status
        )

        if locked_batch.status == "closed":
            raise ValueError(
                (
                    "Payroll month is closed. "
                    "Reopen the payroll batch first."
                )
            )

    sheet = (
        MonthlySalarySheet.objects
        .select_for_update()
        .get(
            id=sheet_reference.id
        )
    )

    if sheet.status != "approved":
        raise ValueError(
            (
                "Only approved salary "
                "can be unlocked."
            )
        )

    old_values = {
        "status": (
            sheet.status
        ),

        "final_salary": (
            sheet.approved_final_salary
        ),

        "wallet_status": (
            sheet.wallet_status
        ),

        "batch_status": (
            old_batch_status
        ),
    }

    # --------------------------------------------------------
    # WALLET REVERSAL
    # --------------------------------------------------------

    if (
        sheet.is_wallet_credited
        or sheet.wallet_status == "credited"
    ):
        reverse_salary_from_employee_wallet(
            sheet=sheet,
            created_by=unlocked_by,
            comment=(
                f"Salary unlocked: {reason}"
            ),
        )

        sheet.refresh_from_db()

    # --------------------------------------------------------
    # SALARY RETURNS TO CORRECTION / REVIEW
    # --------------------------------------------------------

    sheet.status = (
        "draft"
    )

    sheet.unlocked_by = (
        unlocked_by
    )

    sheet.unlocked_at = (
        timezone.now()
    )

    sheet.unlock_reason = (
        reason
    )

    sheet.approved_by = None
    sheet.approved_at = None

    sheet.approved_base_salary = None
    sheet.approved_total_deduction = None
    sheet.approved_bonus_amount = None
    sheet.approved_final_salary = None

    sheet.calculation_review_status = (
        "recalculation_required"
    )

    sheet.calculation_reviewed_by = None
    sheet.calculation_reviewed_at = None

    sheet.is_recalculation_required = (
        True
    )

    sheet.recalculation_reason = (
        (
            "Salary was unlocked. "
            "Recalculate and review again."
        )
    )

    sheet.version += 1

    sheet.save(
        update_fields=[
            "status",
            "unlocked_by",
            "unlocked_at",
            "unlock_reason",

            "approved_by",
            "approved_at",

            "approved_base_salary",
            "approved_total_deduction",
            "approved_bonus_amount",
            "approved_final_salary",

            "calculation_review_status",
            "calculation_reviewed_by",
            "calculation_reviewed_at",
            "is_recalculation_required",
            "recalculation_reason",

            "version",
            "updated_at",
        ]
    )

    # --------------------------------------------------------
    # MONTHLY BATCH ROLLBACK
    #
    # Once any approved salary is unlocked, a previously final
    # batch snapshot is no longer valid. Move the month back to
    # Salary Review and clear the frozen final/posting metadata.
    # --------------------------------------------------------

    if (
        locked_batch
        and locked_batch.status in [
            "ready_for_approval",
            "approved",
            "wallet_posted",
        ]
    ):
        locked_batch.status = (
            "salary_review"
        )

        locked_batch.final_approved_by = None
        locked_batch.final_approved_at = None

        locked_batch.wallet_posted_by = None
        locked_batch.wallet_posted_at = None

        locked_batch.approved_employee_count = 0

        locked_batch.approved_total_base_salary = (
            Decimal("0.00")
        )

        locked_batch.approved_total_deduction = (
            Decimal("0.00")
        )

        locked_batch.approved_total_bonus = (
            Decimal("0.00")
        )

        locked_batch.approved_total_final_salary = (
            Decimal("0.00")
        )

        locked_batch.version += 1

        locked_batch.save(
            update_fields=[
                "status",
                "final_approved_by",
                "final_approved_at",
                "wallet_posted_by",
                "wallet_posted_at",
                "approved_employee_count",
                "approved_total_base_salary",
                "approved_total_deduction",
                "approved_total_bonus",
                "approved_total_final_salary",
                "version",
                "updated_at",
            ]
        )

    create_salary_audit_log(
        action="salary_unlocked",
        created_by=unlocked_by,
        payroll_batch=(
            locked_batch
            or sheet.batch
        ),
        salary_sheet=sheet,
        old_values=old_values,
        new_values={
            "status": (
                sheet.status
            ),

            "calculation_review_status": (
                sheet.calculation_review_status
            ),

            "wallet_status": (
                sheet.wallet_status
            ),

            "batch_status": (
                (
                    locked_batch.status
                    if locked_batch
                    else old_batch_status
                )
            ),
        },
        reason=reason,
    )

    return sheet

# ============================================================
# CLOSE PAYROLL MONTH
# ============================================================

@transaction.atomic
def close_payroll_batch(
    batch,
    closed_by,
    note=None,
):
    """
    Final lock of monthly payroll.
    """
    batch = (
        PayrollBatch.objects
        .select_for_update()
        .get(
            id=batch.id
        )
    )

    if batch.status == "closed":
        raise ValueError(
            "Payroll is already closed."
        )

    if batch.status != "wallet_posted":
        raise ValueError(
            (
                "Wallet posting must be completed "
                "before closing payroll."
            )
        )

    reconciliation = (
        reconcile_payroll_batch(
            batch
        )
    )

    if not reconciliation[
        "matches"
    ]:
        raise ValueError(
            (
                "Payroll cannot be closed because "
                "wallet reconciliation does not match."
            )
        )

    # Every salary must remain approved + credited.
    unresolved = (
        MonthlySalarySheet.objects
        .filter(
            batch=batch
        )
        .exclude(
            status="approved"
        )
        .exists()
    )

    if unresolved:
        raise ValueError(
            (
                "Payroll cannot be closed because "
                "draft salary records still exist."
            )
        )

    uncredited = (
        MonthlySalarySheet.objects
        .filter(
            batch=batch,
            status="approved",
        )
        .exclude(
            wallet_status="credited"
        )
        .exists()
    )

    if uncredited:
        raise ValueError(
            (
                "Payroll cannot be closed because "
                "some salaries are not wallet credited."
            )
        )

    batch.status = (
        "closed"
    )

    batch.closed_by = (
        closed_by
    )

    batch.closed_at = (
        timezone.now()
    )

    batch.version += 1

    batch.save(
        update_fields=[
            "status",
            "closed_by",
            "closed_at",
            "version",
            "updated_at",
        ]
    )

    create_salary_audit_log(
        action="payroll_closed",
        created_by=closed_by,
        payroll_batch=batch,
        new_values={
            "status": (
                batch.status
            ),

            "reconciliation": (
                reconciliation
            ),
        },
        reason=(
            note
            or ""
        ),
    )

    return batch


# ============================================================
# REOPEN PAYROLL MONTH
# ============================================================

@transaction.atomic
def reopen_payroll_batch(
    batch,
    reopened_by,
    reason,
):
    """
    Super Admin workflow.

    Reopening does not automatically reverse every employee salary.

    It allows an affected salary to be unlocked and corrected.
    """
    reason = (
        reason
        or ""
    ).strip()

    if not reason:
        raise ValueError(
            "Reopen reason is required."
        )

    batch = (
        PayrollBatch.objects
        .select_for_update()
        .get(
            id=batch.id
        )
    )

    if batch.status != "closed":
        raise ValueError(
            (
                "Only a closed payroll "
                "can be reopened."
            )
        )

    old_status = (
        batch.status
    )

    batch.status = (
        "salary_review"
    )

    batch.reopened_by = (
        reopened_by
    )

    batch.reopened_at = (
        timezone.now()
    )

    batch.reopen_reason = (
        reason
    )

    batch.closed_by = None
    batch.closed_at = None

    batch.version += 1

    batch.save(
        update_fields=[
            "status",
            "reopened_by",
            "reopened_at",
            "reopen_reason",
            "closed_by",
            "closed_at",
            "version",
            "updated_at",
        ]
    )

    create_salary_audit_log(
        action="payroll_reopened",
        created_by=reopened_by,
        payroll_batch=batch,
        old_values={
            "status": (
                old_status
            ),
        },
        new_values={
            "status": (
                batch.status
            ),
        },
        reason=reason,
    )

    return batch


# ============================================================
# MONTHLY PAYROLL DASHBOARD SUMMARY
# ============================================================

def get_payroll_month_summary(
    year,
    month,
):
    """
    Convenient service for the salary list/dashboard.

    Avoids repeating complicated status queries in views.
    """
    batch = (
        PayrollBatch.objects
        .filter(
            year=year,
            month=month,
        )
        .first()
    )

    sheets = (
        MonthlySalarySheet.objects
        .filter(
            year=year,
            month=month,
        )
    )

    total = (
        sheets.count()
    )

    attendance_pending = (
        sheets.filter(
            attendance_review_status="pending"
        )
        .count()
    )

    attendance_ready = (
        sheets.filter(
            attendance_review_status="ready"
        )
        .count()
    )

    attendance_approved = (
        sheets.filter(
            attendance_review_status="approved"
        )
        .count()
    )

    calculation_pending = (
        sheets.filter(
            calculation_review_status="pending"
        )
        .count()
    )

    calculation_ready = (
        sheets.filter(
            calculation_review_status="ready"
        )
        .count()
    )

    calculation_exception = (
        sheets.filter(
            calculation_review_status="exception"
        )
        .count()
    )

    calculation_approved = (
        sheets.filter(
            calculation_review_status="approved"
        )
        .count()
    )

    recalculation_required = (
        sheets.filter(
            is_recalculation_required=True
        )
        .count()
    )

    salary_draft = (
        sheets.filter(
            status="draft"
        )
        .count()
    )

    salary_approved = (
        sheets.filter(
            status="approved"
        )
        .count()
    )

    wallet_pending = (
        sheets.exclude(
            wallet_status="credited"
        )
        .count()
    )

    wallet_credited = (
        sheets.filter(
            wallet_status="credited"
        )
        .count()
    )

    total_base = sum(
        (
            money(
                sheet.base_salary
            )
            for sheet
            in sheets
        ),
        Decimal("0.00"),
    )

    system_deduction = sum(
        (
            money(
                sheet.system_total_deduction
            )
            for sheet
            in sheets
        ),
        Decimal("0.00"),
    )

    effective_deduction = sum(
        (
            money(
                sheet.total_deduction
            )
            for sheet
            in sheets
        ),
        Decimal("0.00"),
    )

    total_bonus = sum(
        (
            money(
                sheet.bonus_amount
            )
            for sheet
            in sheets
        ),
        Decimal("0.00"),
    )

    total_final = sum(
        (
            money(
                sheet.final_salary
            )
            for sheet
            in sheets
        ),
        Decimal("0.00"),
    )

    return {
        "batch": batch,

        "total": total,

        "attendance_pending": (
            attendance_pending
        ),

        "attendance_ready": (
            attendance_ready
        ),

        "attendance_approved": (
            attendance_approved
        ),

        "calculation_pending": (
            calculation_pending
        ),

        "calculation_ready": (
            calculation_ready
        ),

        "calculation_exception": (
            calculation_exception
        ),

        "calculation_approved": (
            calculation_approved
        ),

        "recalculation_required": (
            recalculation_required
        ),

        "salary_draft": (
            salary_draft
        ),

        "salary_approved": (
            salary_approved
        ),

        "wallet_pending": (
            wallet_pending
        ),

        "wallet_credited": (
            wallet_credited
        ),

        "total_base_salary": (
            money(
                total_base
            )
        ),

        "system_total_deduction": (
            money(
                system_deduction
            )
        ),

        "effective_total_deduction": (
            money(
                effective_deduction
            )
        ),

        "total_bonus": (
            money(
                total_bonus
            )
        ),

        "total_final_salary": (
            money(
                total_final
            )
        ),
    }