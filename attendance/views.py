from datetime import datetime, timedelta, date
import calendar
from io import BytesIO

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import connection
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render, get_object_or_404
from django.utils import timezone

from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter

from accounts.models import AttendanceUserMap
from profiles.models import Profile, Factory
from shift_assignment.models import ShiftAssignment
from leave_management.models import LeaveApplicationDate

from .decorators import employee_required, admin_required
from .models import Attendance


UNKNOWN_DEVICE_ID = "UNKNOWN_DEVICE"
EMPLOYEE_KEY_SEPARATOR = "|||"


# =========================
# Common Helper Functions
# =========================

def normalize_device_id(device_id):
    if device_id is None:
        return UNKNOWN_DEVICE_ID

    device_id = str(device_id).strip()

    if not device_id:
        return UNKNOWN_DEVICE_ID

    return device_id


def make_employee_key(device_id, enrollid):
    return f"{normalize_device_id(device_id)}{EMPLOYEE_KEY_SEPARATOR}{enrollid}"


def split_employee_key(value):
    if not value:
        return "", None

    value = str(value).strip()

    if EMPLOYEE_KEY_SEPARATOR in value:
        device_id, enrollid = value.split(EMPLOYEE_KEY_SEPARATOR, 1)

        try:
            enrollid = int(enrollid)
        except (TypeError, ValueError):
            enrollid = None

        return normalize_device_id(device_id), enrollid

    try:
        return "", int(value)
    except (TypeError, ValueError):
        return "", None


def combine_dt(date_value, time_value):
    if not date_value or not time_value:
        return None

    return datetime.combine(date_value, time_value)


def format_duration_by_datetime(start_dt, end_dt):
    if not start_dt or not end_dt:
        return "-"

    diff = end_dt - start_dt
    total_seconds = int(diff.total_seconds())

    if total_seconds < 0:
        return "-"

    hours = total_seconds // 3600
    minutes = (total_seconds % 3600) // 60

    return f"{hours:02d}h {minutes:02d}m"


def format_duration(start_time, end_time):
    if not start_time or not end_time:
        return "-"

    start_dt = datetime.combine(datetime.today(), start_time)
    end_dt = datetime.combine(datetime.today(), end_time)

    return format_duration_by_datetime(start_dt, end_dt)


def format_minutes(total_minutes):
    if total_minutes is None or total_minutes <= 0:
        return "-"

    hours = total_minutes // 60
    minutes = total_minutes % 60

    if hours > 0:
        return f"{hours:02d}h {minutes:02d}m"

    return f"{minutes}m"


def parse_date_value(value):
    if not value:
        return None

    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def parse_int_value(value, default=None):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def get_date_list(start_date, end_date):
    if not start_date or not end_date:
        return []

    dates = []
    current_date = start_date

    while current_date <= end_date:
        dates.append(current_date)
        current_date += timedelta(days=1)

    return dates


def get_month_date_range(year, month):
    first_day = date(year, month, 1)
    last_day_number = calendar.monthrange(year, month)[1]
    last_day = date(year, month, last_day_number)

    return first_day, last_day


def get_attendance_table_name():
    return Attendance._meta.db_table


def get_date_range_label(start_date, end_date):
    today = timezone.localdate()

    if start_date == end_date:
        if start_date == today:
            return f"Today · {start_date.strftime('%d %b %Y')}"

        return start_date.strftime("%d %b %Y")

    if start_date.year == end_date.year and start_date.month == end_date.month:
        return start_date.strftime("%B %Y")

    return f"{start_date.strftime('%d %b %Y')} - {end_date.strftime('%d %b %Y')}"


def get_factory_obj(profile):
    if not profile:
        return None

    return getattr(profile, "factory", None)


def get_factory_display(profile):
    factory = get_factory_obj(profile)

    if factory:
        return str(factory)

    factory_category = getattr(profile, "factory_category", None)
    factory_no = getattr(profile, "factory_no", None)

    if not factory_category:
        return "-"

    try:
        factory_name = profile.get_factory_category_display()
    except Exception:
        factory_name = str(factory_category).replace("_", " ").title()

    if factory_no:
        return f"{factory_name} {factory_no}"

    return factory_name


def get_factory_name_display(profile):
    factory = get_factory_obj(profile)

    if factory:
        return factory.factory_name or "-"

    factory_category = getattr(profile, "factory_category", None)

    if not factory_category:
        return "-"

    try:
        return profile.get_factory_category_display()
    except Exception:
        return str(factory_category).replace("_", " ").title()


def get_factory_no_display(profile):
    factory = get_factory_obj(profile)

    if factory:
        return factory.factory_no or "-"

    factory_no = getattr(profile, "factory_no", None)

    return factory_no or "-"


def get_shift_category_display(profile):
    if not profile:
        return "-"

    shift_category = getattr(profile, "shift_category", None)

    if not shift_category:
        return "-"

    try:
        return profile.get_shift_category_display()
    except Exception:
        return str(shift_category).replace("_", " ").title()


def calculate_late_early(row_date, login_time, logout_date, logout_time, shift):
    late = "-"
    early_out = "-"

    if not shift:
        return late, early_out

    if login_time and getattr(shift, "login_end", None):
        login_dt = combine_dt(row_date, login_time)
        allowed_login_dt = combine_dt(row_date, shift.login_end)

        if login_dt and allowed_login_dt and login_dt > allowed_login_dt:
            diff_minutes = int((login_dt - allowed_login_dt).total_seconds() // 60)
            late = format_minutes(diff_minutes)

    if logout_time and logout_date and getattr(shift, "logout_start", None):
        logout_dt = combine_dt(logout_date, logout_time)

        expected_logout_date = row_date

        if getattr(shift, "crosses_midnight", False):
            expected_logout_date = row_date + timedelta(days=1)

        allowed_logout_dt = combine_dt(expected_logout_date, shift.logout_start)

        if logout_dt and allowed_logout_dt and logout_dt < allowed_logout_dt:
            diff_minutes = int((allowed_logout_dt - logout_dt).total_seconds() // 60)
            early_out = format_minutes(diff_minutes)

    return late, early_out


# =========================
# Employee / Auth User Helpers
# =========================

def get_auth_employee_maps():
    """
    Only employees who have auth user account.
    Attendance without auth user mapping will not show.
    """
    return (
        AttendanceUserMap.objects
        .select_related(
            "user",
            "user__profile",
            "user__profile__factory",
        )
        .filter(user__isnull=False)
        .order_by("device_id", "enrollid", "machine_name")
    )


def get_employee_options():
    options = []

    for employee_map in get_auth_employee_maps():
        user = employee_map.user
        profile = getattr(user, "profile", None)

        display_name = (
            employee_map.machine_name
            or user.get_full_name()
            or user.first_name
            or user.username
        )

        device_id = normalize_device_id(getattr(employee_map, "device_id", UNKNOWN_DEVICE_ID))
        employee_key = make_employee_key(device_id, employee_map.enrollid)

        options.append({
            "value": employee_key,
            "enrollid": employee_map.enrollid,
            "device_id": device_id,
            "name": display_name,
            "machine_name": employee_map.machine_name or "",
            "factory_name": get_factory_display(profile),
            "shift_category": get_shift_category_display(profile),
            "enroll_device_text": f"{employee_map.enrollid} / {device_id}",
        })

    return options


# =========================
# Filter Logic
# =========================

def get_request_filters(request):
    today = timezone.localdate()

    search = request.GET.get("search", "").strip()
    employee = request.GET.get("employee", "").strip()
    quick = request.GET.get("quick", "").strip()

    single_date_text = request.GET.get("date", "").strip()
    start_date_text = request.GET.get("start_date", "").strip()
    end_date_text = request.GET.get("end_date", "").strip()

    month_text = request.GET.get("month", "").strip()
    year_text = request.GET.get("year", "").strip()

    shift_category = request.GET.get("shift_category", "").strip()
    factory_id = request.GET.get("factory", "").strip()

    factory_category = request.GET.get("factory_category", "").strip()
    factory_no = request.GET.get("factory_no", "").strip()

    selected_month = parse_int_value(month_text, None)
    selected_year = parse_int_value(year_text, None)

    single_date = parse_date_value(single_date_text)
    start_date = parse_date_value(start_date_text)
    end_date = parse_date_value(end_date_text)

    if quick == "today":
        start_date = today
        end_date = today
        single_date = today
        selected_year = today.year
        selected_month = today.month

    elif quick == "this_month":
        start_date, end_date = get_month_date_range(today.year, today.month)
        single_date = None
        selected_year = today.year
        selected_month = today.month

    elif quick == "this_year":
        start_date = date(today.year, 1, 1)
        end_date = date(today.year, 12, 31)
        single_date = None
        selected_year = today.year
        selected_month = None

    elif selected_year and selected_month:
        if selected_month < 1 or selected_month > 12:
            selected_month = today.month

        start_date, end_date = get_month_date_range(selected_year, selected_month)
        single_date = None
        quick = ""

    elif selected_year and not selected_month:
        start_date = date(selected_year, 1, 1)
        end_date = date(selected_year, 12, 31)
        single_date = None
        quick = ""

    elif single_date:
        start_date = single_date
        end_date = single_date
        selected_year = single_date.year
        selected_month = single_date.month

    elif start_date and end_date:
        quick = ""
        selected_year = start_date.year
        selected_month = start_date.month if start_date.year == end_date.year and start_date.month == end_date.month else None

    elif start_date and not end_date:
        end_date = start_date
        selected_year = start_date.year
        selected_month = start_date.month

    elif end_date and not start_date:
        start_date = end_date
        selected_year = end_date.year
        selected_month = end_date.month

    else:
        start_date = today
        end_date = today
        single_date = today
        quick = "today"
        selected_year = today.year
        selected_month = today.month

    if start_date > end_date:
        start_date, end_date = end_date, start_date

    return {
        "search": search,
        "employee": employee,
        "single_date": single_date,
        "start_date": start_date,
        "end_date": end_date,
        "quick": quick,
        "month": selected_month,
        "year": selected_year,
        "shift_category": shift_category,
        "factory": factory_id,
        "factory_category": factory_category,
        "factory_no": factory_no,
        "date_range_label": get_date_range_label(start_date, end_date),
    }


def filter_employee_maps(filters):
    employee_maps = get_auth_employee_maps()

    search = filters.get("search", "")
    employee = filters.get("employee", "")
    shift_category = filters.get("shift_category", "")
    factory_id = filters.get("factory", "")
    factory_category = filters.get("factory_category", "")
    factory_no = filters.get("factory_no", "")

    if employee:
        selected_device_id, selected_enrollid = split_employee_key(employee)

        if selected_enrollid:
            employee_maps = employee_maps.filter(enrollid=selected_enrollid)

            if selected_device_id:
                employee_maps = employee_maps.filter(device_id=selected_device_id)

    if search:
        employee_maps = employee_maps.filter(
            Q(user__username__icontains=search) |
            Q(user__first_name__icontains=search) |
            Q(user__last_name__icontains=search) |
            Q(user__email__icontains=search) |
            Q(user__profile__mobile_no__icontains=search) |
            Q(machine_name__icontains=search) |
            Q(device_id__icontains=search) |
            Q(enrollid__icontains=search)
        )

    if shift_category:
        employee_maps = employee_maps.filter(user__profile__shift_category=shift_category)

    if factory_id:
        if str(factory_id).isdigit():
            employee_maps = employee_maps.filter(user__profile__factory_id=int(factory_id))
        else:
            employee_maps = employee_maps.filter(user__profile__factory__factory_name__icontains=factory_id)

    if factory_category:
        employee_maps = employee_maps.filter(
            Q(user__profile__factory__factory_name__icontains=factory_category) |
            Q(user__profile__factory_category=factory_category)
        )

    if factory_no:
        employee_maps = employee_maps.filter(
            Q(user__profile__factory__factory_no=factory_no) |
            Q(user__profile__factory_no=factory_no)
        )

    return employee_maps.distinct()


# =========================
# Raw Attendance Grouping
# =========================

def fetch_raw_attendance_groups(start_date, end_date):
    """
    Attendance model has no deviceid field.
    So deviceid must be read by raw SQL.

    Daily attendance key:
        device_id + enrollid + date
    """
    table_name = get_attendance_table_name()
    raw_end_date = end_date + timedelta(days=1)

    with connection.cursor() as cursor:
        cursor.execute(f"""
            SELECT
                COALESCE(NULLIF(TRIM(CAST(deviceid AS CHAR)), ''), %s) AS normalized_device_id,
                enrollid,
                `date`,
                MIN(`time`) AS login_time,
                MAX(`time`) AS logout_time,
                COUNT(id) AS total_punches,
                MIN(name) AS machine_name
            FROM `{table_name}`
            WHERE enrollid IS NOT NULL
              AND `date` >= %s
              AND `date` <= %s
            GROUP BY
                COALESCE(NULLIF(TRIM(CAST(deviceid AS CHAR)), ''), %s),
                enrollid,
                `date`
            ORDER BY `date`, normalized_device_id, enrollid
        """, [
            UNKNOWN_DEVICE_ID,
            start_date,
            raw_end_date,
            UNKNOWN_DEVICE_ID,
        ])

        rows = cursor.fetchall()

    grouped = {}

    for item in rows:
        device_id = normalize_device_id(item[0])

        try:
            enrollid = int(item[1])
        except (TypeError, ValueError):
            continue

        row_date = item[2]

        grouped[(device_id, enrollid, row_date)] = {
            "device_id": device_id,
            "enrollid": enrollid,
            "date": row_date,
            "login_time": item[3],
            "raw_logout_time": item[4],
            "total_punches": item[5] or 0,
            "raw_machine_name": item[6] or "",
        }

    return grouped


# =========================
# Attendance Row Builder
# =========================

def get_assignment_map(employee_maps, date_list):
    """
    Special shift assignment should match AttendanceUserMap object first.

    This fixes issue:
        shift already assigned special but table shows Not Assigned.
    """
    if not employee_maps or not date_list:
        return {}

    assignments = (
        ShiftAssignment.objects
        .select_related("employee", "shift")
        .filter(
            employee__in=employee_maps,
            shift_date__in=date_list,
            is_active=True
        )
    )

    assignment_by_key = {}

    for assignment in assignments:
        employee_map = assignment.employee
        device_id = normalize_device_id(getattr(employee_map, "device_id", UNKNOWN_DEVICE_ID))

        exact_key = (device_id, employee_map.enrollid, assignment.shift_date)
        fallback_key = (employee_map.enrollid, assignment.shift_date)

        assignment_by_key[exact_key] = assignment
        assignment_by_key[fallback_key] = assignment

    return assignment_by_key


def get_leave_date_map(employee_maps, start_date, end_date):
    if not employee_maps:
        return {}

    user_ids = [
        employee_map.user_id
        for employee_map in employee_maps
        if employee_map.user_id
    ]

    leave_rows = (
        LeaveApplicationDate.objects
        .filter(
            leave_application__employee_id__in=user_ids,
            leave_date__gte=start_date,
            leave_date__lte=end_date,
        )
        .values_list("leave_application__employee_id", "leave_date")
    )

    leave_map = {}

    for user_id, leave_date in leave_rows:
        leave_map[(user_id, leave_date)] = True

    return leave_map


def build_status(login_time, logout_time, late, early_out, is_leave=False, is_future=False):
    if is_leave:
        return "Leave"

    if is_future:
        return "Upcoming"

    if not login_time:
        return "Absent"

    if login_time and not logout_time:
        return "Pending"

    if late != "-" and early_out != "-":
        return "Late / Early"

    if late != "-":
        return "Late"

    if early_out != "-":
        return "Early"

    return "Present"


def build_grouped_rows(filters):
    start_date = filters["start_date"]
    end_date = filters["end_date"]

    date_list = get_date_list(start_date, end_date)

    if not date_list:
        return []

    employee_maps_queryset = filter_employee_maps(filters)
    employee_maps = list(employee_maps_queryset)

    if not employee_maps:
        return []

    employee_map_by_key = {}

    for employee_map in employee_maps:
        device_id = normalize_device_id(getattr(employee_map, "device_id", UNKNOWN_DEVICE_ID))
        employee_map_by_key[(device_id, employee_map.enrollid)] = employee_map

    raw_attendance_by_key = fetch_raw_attendance_groups(start_date, end_date)
    assignment_by_key = get_assignment_map(employee_maps, date_list)
    leave_map = get_leave_date_map(employee_maps, start_date, end_date)

    today = timezone.localdate()
    rows = []
    skip_keys = set()

    for row_date in date_list:
        for employee_key, employee_map in employee_map_by_key.items():
            device_id, enrollid = employee_key
            row_key = (device_id, enrollid, row_date)

            if row_key in skip_keys:
                continue

            user = employee_map.user
            profile = getattr(user, "profile", None)

            attendance_row = raw_attendance_by_key.get(row_key)

            assignment = (
                assignment_by_key.get(row_key) or
                assignment_by_key.get((enrollid, row_date))
            )

            shift = assignment.shift if assignment else None
            shift_name = shift.name if shift else "Not Assigned"

            login_time = None
            actual_logout_time = None
            actual_logout_date = None
            duration = "-"
            total_punches = 0
            raw_machine_name = ""

            if attendance_row:
                login_time = attendance_row["login_time"]
                same_day_last_punch = attendance_row["raw_logout_time"]
                total_punches = attendance_row["total_punches"]
                raw_machine_name = attendance_row["raw_machine_name"]

                if shift and getattr(shift, "crosses_midnight", False):
                    next_day = row_date + timedelta(days=1)
                    next_day_key = (device_id, enrollid, next_day)
                    next_day_row = raw_attendance_by_key.get(next_day_key)

                    login_dt = combine_dt(row_date, login_time)

                    if next_day_row:
                        candidate_logout_time = next_day_row["raw_logout_time"]
                        candidate_logout_dt = combine_dt(next_day, candidate_logout_time)

                        shift_logout_start_dt = combine_dt(next_day, shift.logout_start)
                        shift_logout_end_dt = combine_dt(next_day, shift.logout_end)

                        if (
                            candidate_logout_dt
                            and shift_logout_start_dt
                            and shift_logout_end_dt
                            and shift_logout_start_dt <= candidate_logout_dt <= shift_logout_end_dt
                        ):
                            actual_logout_time = candidate_logout_time
                            actual_logout_date = next_day
                            duration = format_duration_by_datetime(login_dt, candidate_logout_dt)
                            skip_keys.add(next_day_key)

                else:
                    if total_punches > 1 and same_day_last_punch and same_day_last_punch != login_time:
                        actual_logout_time = same_day_last_punch
                        actual_logout_date = row_date
                        duration = format_duration(login_time, same_day_last_punch)

            late, early_out = calculate_late_early(
                row_date=row_date,
                login_time=login_time,
                logout_date=actual_logout_date,
                logout_time=actual_logout_time,
                shift=shift
            )

            is_leave = bool(leave_map.get((user.id, row_date)))
            is_future = row_date > today

            status = build_status(
                login_time=login_time,
                logout_time=actual_logout_time,
                late=late,
                early_out=early_out,
                is_leave=is_leave,
                is_future=is_future,
            )

            machine_name = (
                employee_map.machine_name
                or raw_machine_name
                or user.get_full_name()
                or user.first_name
                or user.username
            )

            row = {
                "device_id": device_id,
                "enrollid": enrollid,
                "enroll_device_text": f"{enrollid} / {device_id}",
                "date": row_date,

                "employee_map": employee_map,
                "user": user,
                "profile": profile,

                "machine_name": machine_name,
                "factory_name": get_factory_name_display(profile),
                "factory_no": get_factory_no_display(profile),
                "factory_display": get_factory_display(profile),
                "shift_category_display": get_shift_category_display(profile),
                "shift_name": shift_name,

                "login_time": login_time,
                "logout_time": actual_logout_time,
                "duration": duration,
                "late": late,
                "early_out": early_out,
                "status": status,

                "is_present_day": status in ["Present", "Late", "Early", "Late / Early"],
                "is_pending_day": status == "Pending",
                "is_leave_day": status == "Leave",
                "is_absent_day": status == "Absent",
                "is_future_day": status == "Upcoming",
            }

            rows.append(row)

    rows.sort(
        key=lambda item: (
            item["date"],
            item["machine_name"] or "",
            item["device_id"],
            item["enrollid"],
        ),
        reverse=True
    )

    return rows


def serialize_attendance_row(row):
    return {
        "date": row["date"].strftime("%Y-%m-%d"),
        "date_display": row["date"].strftime("%d %b %Y"),

        "enrollid": row["enrollid"],
        "device_id": row["device_id"],
        "enroll_device_text": row["enroll_device_text"],

        "machine_name": row.get("machine_name", ""),
        "factory_name": row.get("factory_name", "-"),
        "factory_no": row.get("factory_no", "-"),
        "factory_display": row.get("factory_display", "-"),
        "shift_name": row.get("shift_name", "-"),

        "login_time": row["login_time"].strftime("%I:%M %p") if row.get("login_time") else "-",
        "logout_time": row["logout_time"].strftime("%I:%M %p") if row.get("logout_time") else "-",
        "duration": row.get("duration", "-"),
        "late": row.get("late", "-"),
        "early_out": row.get("early_out", "-"),
        "status": row.get("status", "-"),
    }


def calculate_summary_cards(filtered_rows, filters):
    employee_maps = list(filter_employee_maps(filters))
    date_list = get_date_list(filters["start_date"], filters["end_date"])

    total_employee = len(employee_maps)

    total_present = len([
        row for row in filtered_rows
        if row.get("is_present_day")
    ])

    total_pending = len([
        row for row in filtered_rows
        if row.get("is_pending_day")
    ])

    total_absent = len([
        row for row in filtered_rows
        if row.get("is_absent_day")
    ])

    return {
        "total_records": len(filtered_rows),
        "total_employee": total_employee,
        "total_employees": total_employee,
        "total_present": total_present,
        "total_absent": total_absent,
        "total_pending": total_pending,
        "pending_logout": total_pending,
        "selected_days": len(date_list),
    }


# =========================
# Attendance List
# =========================

@login_required
@employee_required
def attendance_list(request):
    per_page = request.GET.get("per_page", "20")

    filters = get_request_filters(request)
    rows = build_grouped_rows(filters)

    try:
        per_page = int(per_page)
    except ValueError:
        per_page = 20

    if per_page not in [10, 20, 50, 100]:
        per_page = 20

    paginator = Paginator(rows, per_page)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    summary = calculate_summary_cards(rows, filters)

    today = timezone.localdate()
    year_options = list(range(today.year - 5, today.year + 2))

    month_options = [
        {
            "value": index,
            "label": calendar.month_name[index],
        }
        for index in range(1, 13)
    ]

    factory_choices = Factory.objects.filter(factory_status="active").order_by("factory_name", "factory_no")

    context = {
        "page_obj": page_obj,
        "per_page": per_page,

        "search": filters["search"],
        "employee": filters["employee"],

        "single_date": filters["single_date"].isoformat() if filters["single_date"] else "",
        "start_date": filters["start_date"].isoformat() if filters["start_date"] else "",
        "end_date": filters["end_date"].isoformat() if filters["end_date"] else "",

        "quick": filters["quick"],
        "month": filters["month"],
        "year": filters["year"],
        "date_range_label": filters["date_range_label"],

        "shift_category": filters["shift_category"],
        "factory": filters["factory"],

        "factory_category": filters["factory_category"],
        "factory_no": filters["factory_no"],

        "employee_options": get_employee_options(),
        "shift_category_choices": Profile.SHIFT_CATEGORY_CHOICES,

        "factory_choices": factory_choices,
        "factory_category_choices": [(factory.id, str(factory)) for factory in factory_choices],
        "factory_no_choices": [(factory.factory_no, factory.factory_no) for factory in factory_choices],

        "year_options": year_options,
        "month_options": month_options,

        **summary,
    }

    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        serialized_rows = [
            serialize_attendance_row(row)
            for row in page_obj
        ]

        return JsonResponse({
            "success": True,
            "rows": serialized_rows,

            "date_range_label": filters["date_range_label"],

            "total_records": summary["total_records"],
            "total_employee": summary["total_employee"],
            "total_employees": summary["total_employees"],
            "total_present": summary["total_present"],
            "total_absent": summary["total_absent"],
            "total_pending": summary["total_pending"],
            "pending_logout": summary["pending_logout"],
            "selected_days": summary["selected_days"],

            "current_page": page_obj.number,
            "total_pages": paginator.num_pages,
            "has_previous": page_obj.has_previous(),
            "has_next": page_obj.has_next(),
            "previous_page_number": page_obj.previous_page_number() if page_obj.has_previous() else None,
            "next_page_number": page_obj.next_page_number() if page_obj.has_next() else None,
            "showing": len(page_obj),
        })

    return render(request, "backend/attendance_list.html", context)


# =========================
# Export
# =========================

def get_export_filename(filters, extension):
    start_date = filters["start_date"].strftime("%Y-%m-%d")
    end_date = filters["end_date"].strftime("%Y-%m-%d")

    if start_date == end_date:
        return f"attendance_report_{start_date}.{extension}"

    return f"attendance_report_{start_date}_to_{end_date}.{extension}"


@login_required
@admin_required
def attendance_export_excel(request):
    filters = get_request_filters(request)
    rows = build_grouped_rows(filters)

    wb = Workbook()
    ws = wb.active
    ws.title = "Attendance"

    headers = [
        "Date",
        "Enroll ID / Device ID",
        "Machine Name",
        "Factory",
        "Shift",
        "Login Time",
        "Logout Time",
        "Duration",
        "Late",
        "Early Out",
        "Status",
    ]

    ws.append(headers)

    header_fill = PatternFill("solid", fgColor="1F2937")
    header_font = Font(color="FFFFFF", bold=True)

    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for row in rows:
        ws.append([
            row["date"].strftime("%Y-%m-%d"),
            row.get("enroll_device_text", ""),
            row.get("machine_name", ""),
            row.get("factory_display", "-"),
            row.get("shift_name", "-"),
            row["login_time"].strftime("%I:%M %p") if row.get("login_time") else "-",
            row["logout_time"].strftime("%I:%M %p") if row.get("logout_time") else "-",
            row.get("duration", "-"),
            row.get("late", "-"),
            row.get("early_out", "-"),
            row.get("status", "-"),
        ])

    for row_cells in ws.iter_rows():
        for cell in row_cells:
            cell.alignment = Alignment(vertical="center", wrap_text=True)

    for column_cells in ws.columns:
        max_length = 0
        column_letter = get_column_letter(column_cells[0].column)

        for cell in column_cells:
            value = str(cell.value) if cell.value is not None else ""
            max_length = max(max_length, len(value))

        ws.column_dimensions[column_letter].width = min(max_length + 3, 30)

    filename = get_export_filename(filters, "xlsx")

    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'

    wb.save(response)

    return response


@login_required
@admin_required
def attendance_export_pdf(request):
    filters = get_request_filters(request)
    rows = build_grouped_rows(filters)

    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib.units import inch
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    except Exception:
        return HttpResponse(
            "PDF export requires reportlab. Install it using: pip install reportlab",
            status=500
        )

    filename = get_export_filename(filters, "pdf")
    buffer = BytesIO()

    document = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        rightMargin=0.25 * inch,
        leftMargin=0.25 * inch,
        topMargin=0.35 * inch,
        bottomMargin=0.35 * inch,
    )

    styles = getSampleStyleSheet()

    title = Paragraph("Attendance Report", styles["Title"])
    subtitle = Paragraph(filters["date_range_label"], styles["Normal"])

    table_data = [[
        "Date",
        "Enroll / Device",
        "Machine",
        "Factory",
        "Shift",
        "Login",
        "Logout",
        "Duration",
        "Late",
        "Early",
        "Status",
    ]]

    for row in rows:
        table_data.append([
            row["date"].strftime("%Y-%m-%d"),
            row.get("enroll_device_text", ""),
            row.get("machine_name", ""),
            row.get("factory_display", "-"),
            row.get("shift_name", "-"),
            row["login_time"].strftime("%I:%M %p") if row.get("login_time") else "-",
            row["logout_time"].strftime("%I:%M %p") if row.get("logout_time") else "-",
            row.get("duration", "-"),
            row.get("late", "-"),
            row.get("early_out", "-"),
            row.get("status", "-"),
        ])

    table = Table(
        table_data,
        repeatRows=1,
        colWidths=[
            0.75 * inch,
            1.15 * inch,
            1.35 * inch,
            1.2 * inch,
            1.1 * inch,
            0.75 * inch,
            0.75 * inch,
            0.75 * inch,
            0.65 * inch,
            0.65 * inch,
            0.75 * inch,
        ]
    )

    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F2937")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, 0), 7),
        ("FONTSIZE", (0, 1), (-1, -1), 6),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#D1D5DB")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F9FAFB")]),
    ]))

    elements = [
        title,
        Spacer(1, 0.1 * inch),
        subtitle,
        Spacer(1, 0.18 * inch),
        table,
    ]

    document.build(elements)

    pdf = buffer.getvalue()
    buffer.close()

    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response.write(pdf)

    return response


# =========================
# Employee Detail Dashboard Helpers
# =========================

def build_employee_calendar_rows(employee_map, start_date, end_date, attendance_rows):
    user = employee_map.user
    profile = getattr(user, "profile", None)
    today = timezone.localdate()

    device_id = normalize_device_id(getattr(employee_map, "device_id", UNKNOWN_DEVICE_ID))

    attendance_by_date = {
        row["date"]: row
        for row in attendance_rows
        if row["enrollid"] == employee_map.enrollid and row["device_id"] == device_id
    }

    leave_dates = set(
        LeaveApplicationDate.objects
        .filter(
            leave_application__employee=user,
            leave_date__gte=start_date,
            leave_date__lte=end_date
        )
        .values_list("leave_date", flat=True)
    )

    assignments = (
        ShiftAssignment.objects
        .select_related("shift")
        .filter(
            employee=employee_map,
            shift_date__gte=start_date,
            shift_date__lte=end_date,
            is_active=True
        )
    )

    assignment_by_date = {
        item.shift_date: item
        for item in assignments
    }

    rows = []
    current_day = start_date

    while current_day <= end_date:
        attendance_row = attendance_by_date.get(current_day)
        assignment = assignment_by_date.get(current_day)
        shift = assignment.shift if assignment else None

        is_leave = current_day in leave_dates
        is_future = current_day > today

        if attendance_row:
            row = attendance_row.copy()

            if shift and row.get("shift_name") == "Not Assigned":
                row["shift_name"] = shift.name

        else:
            status = build_status(
                login_time=None,
                logout_time=None,
                late="-",
                early_out="-",
                is_leave=is_leave,
                is_future=is_future,
            )

            row = {
                "device_id": device_id,
                "enrollid": employee_map.enrollid,
                "enroll_device_text": f"{employee_map.enrollid} / {device_id}",
                "date": current_day,
                "machine_name": employee_map.machine_name or user.get_full_name() or user.first_name or user.username,
                "login_time": None,
                "logout_time": None,
                "duration": "-",
                "late": "-",
                "early_out": "-",
                "shift_name": shift.name if shift else "Not Assigned",
                "factory_name": get_factory_name_display(profile),
                "factory_no": get_factory_no_display(profile),
                "factory_display": get_factory_display(profile),
                "shift_category_display": get_shift_category_display(profile),
                "status": status,
                "is_present_day": False,
                "is_pending_day": False,
                "is_leave_day": status == "Leave",
                "is_absent_day": status == "Absent",
                "is_future_day": status == "Upcoming",
            }

        row["day_name"] = current_day.strftime("%A")
        row["dashboard_status"] = row.get("status", "-")

        rows.append(row)

        current_day += timedelta(days=1)

    return rows


def calculate_employee_detail_summary(calendar_rows):
    present_rows = [row for row in calendar_rows if row.get("is_present_day")]
    pending_rows = [row for row in calendar_rows if row.get("is_pending_day")]
    late_rows = [row for row in calendar_rows if row.get("late") and row.get("late") != "-"]
    early_rows = [row for row in calendar_rows if row.get("early_out") and row.get("early_out") != "-"]
    leave_rows = [row for row in calendar_rows if row.get("is_leave_day")]
    absent_rows = [row for row in calendar_rows if row.get("is_absent_day")]
    working_rows = [row for row in calendar_rows if not row.get("is_future_day")]

    total_duration_minutes = 0

    for row in present_rows:
        duration = row.get("duration", "-")

        if duration and duration != "-":
            try:
                hours_part = 0
                minutes_part = 0

                if "h" in duration:
                    hours_part = int(duration.split("h")[0].strip())

                if "m" in duration:
                    minute_text = duration.split("h")[-1].replace("m", "").strip()
                    minutes_part = int(minute_text)

                total_duration_minutes += (hours_part * 60) + minutes_part
            except Exception:
                pass

    return {
        "total_days": len(working_rows),
        "come_days": len(present_rows) + len(pending_rows),
        "present_days": len(present_rows),
        "pending_days": len(pending_rows),
        "late_days": len(late_rows),
        "early_out_days": len(early_rows),
        "leave_days": len(leave_rows),
        "absent_days": len(absent_rows),
        "total_duration": format_minutes(total_duration_minutes),
    }


def serialize_employee_detail_row(row):
    return {
        "device_id": row["device_id"],
        "enrollid": row["enrollid"],
        "enroll_device_text": row.get("enroll_device_text", f"{row['enrollid']} / {row['device_id']}"),
        "date": row["date"].strftime("%Y-%m-%d"),
        "date_display": row["date"].strftime("%d %b %Y"),
        "day_name": row.get("day_name", ""),
        "shift_name": row.get("shift_name", "-"),
        "factory_name": row.get("factory_name", "-"),
        "factory_no": row.get("factory_no", "-"),
        "factory_display": row.get("factory_display", "-"),
        "login_time": row["login_time"].strftime("%I:%M %p") if row.get("login_time") else "-",
        "logout_time": row["logout_time"].strftime("%I:%M %p") if row.get("logout_time") else "-",
        "duration": row.get("duration", "-"),
        "late": row.get("late", "-"),
        "early_out": row.get("early_out", "-"),
        "dashboard_status": row.get("dashboard_status", "-"),
        "status": row.get("status", "-"),
        "is_present_day": row.get("is_present_day", False),
        "is_pending_day": row.get("is_pending_day", False),
        "is_leave_day": row.get("is_leave_day", False),
        "is_absent_day": row.get("is_absent_day", False),
        "is_future_day": row.get("is_future_day", False),
    }


# =========================
# Employee Detail Dashboard
# =========================

@login_required
@employee_required
def employee_attendance_detail(request, enrollid):
    device_id = request.GET.get("device_id", "").strip()

    employee_maps = (
        AttendanceUserMap.objects
        .select_related(
            "user",
            "user__profile",
            "user__profile__factory",
        )
        .filter(
            enrollid=enrollid,
            user__isnull=False
        )
    )

    if device_id:
        employee_maps = employee_maps.filter(device_id=normalize_device_id(device_id))

    employee_map = get_object_or_404(employee_maps)

    user = employee_map.user
    profile = getattr(user, "profile", None)

    today = timezone.localdate()

    selected_year = request.GET.get("year", "").strip()
    selected_month = request.GET.get("month", "").strip()
    selected_day = request.GET.get("day", "").strip()

    try:
        selected_year = int(selected_year) if selected_year else today.year
    except ValueError:
        selected_year = today.year

    try:
        selected_month = int(selected_month) if selected_month else today.month
    except ValueError:
        selected_month = today.month

    if selected_month < 1 or selected_month > 12:
        selected_month = today.month

    selected_date = None

    if selected_day:
        try:
            selected_date = date.fromisoformat(selected_day)
        except ValueError:
            selected_date = None

    if selected_date:
        range_start = selected_date
        range_end = selected_date
        selected_year = selected_date.year
        selected_month = selected_date.month
    else:
        range_start, range_end = get_month_date_range(selected_year, selected_month)

    filters = {
        "search": "",
        "employee": make_employee_key(
            normalize_device_id(getattr(employee_map, "device_id", UNKNOWN_DEVICE_ID)),
            employee_map.enrollid
        ),
        "single_date": None,
        "start_date": range_start,
        "end_date": range_end,
        "quick": "",
        "month": selected_month,
        "year": selected_year,
        "shift_category": "",
        "factory": "",
        "factory_category": "",
        "factory_no": "",
        "date_range_label": get_date_range_label(range_start, range_end),
    }

    attendance_rows = build_grouped_rows(filters)

    calendar_rows = build_employee_calendar_rows(
        employee_map=employee_map,
        start_date=range_start,
        end_date=range_end,
        attendance_rows=attendance_rows
    )

    summary = calculate_employee_detail_summary(calendar_rows)

    paginator = Paginator(calendar_rows, 31)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    employee_name = (
        employee_map.machine_name
        or user.get_full_name()
        or user.first_name
        or user.username
    )

    month_name = calendar.month_name[selected_month]

    year_options = list(range(today.year - 5, today.year + 2))

    month_options = [
        {
            "value": index,
            "label": calendar.month_name[index]
        }
        for index in range(1, 13)
    ]

    latest_leave_applications = (
        user.leave_applications
        .prefetch_related("leave_dates")
        .order_by("-created_at")[:5]
    )

    context = {
        "page_obj": page_obj,
        "employee": employee_map,
        "employee_name": employee_name,
        "enrollid": enrollid,
        "device_id": normalize_device_id(getattr(employee_map, "device_id", UNKNOWN_DEVICE_ID)),
        "user_obj": user,
        "profile": profile,

        "selected_year": selected_year,
        "selected_month": selected_month,
        "selected_day": selected_day,
        "month_name": month_name,
        "year_options": year_options,
        "month_options": month_options,
        "range_start": range_start,
        "range_end": range_end,

        "factory_name": get_factory_name_display(profile),
        "factory_no": get_factory_no_display(profile),
        "factory_display": get_factory_display(profile),
        "shift_category": get_shift_category_display(profile),

        "latest_leave_applications": latest_leave_applications,

        **summary,
    }

    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        serialized_rows = [
            serialize_employee_detail_row(row)
            for row in page_obj
        ]

        return JsonResponse({
            "success": True,
            "rows": serialized_rows,
            "total_days": summary["total_days"],
            "come_days": summary["come_days"],
            "present_days": summary["present_days"],
            "pending_days": summary["pending_days"],
            "late_days": summary["late_days"],
            "early_out_days": summary["early_out_days"],
            "leave_days": summary["leave_days"],
            "absent_days": summary["absent_days"],
            "total_duration": summary["total_duration"],
            "current_page": page_obj.number,
            "total_pages": paginator.num_pages,
            "has_previous": page_obj.has_previous(),
            "has_next": page_obj.has_next(),
            "previous_page_number": page_obj.previous_page_number() if page_obj.has_previous() else None,
            "next_page_number": page_obj.next_page_number() if page_obj.has_next() else None,
        })

    return render(request, "backend/employee_attendance_detail.html", context)