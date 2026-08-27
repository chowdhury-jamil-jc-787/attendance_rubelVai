from datetime import datetime, timedelta, date
import calendar
from io import BytesIO

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import connection, transaction
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render, get_object_or_404
from django.utils import timezone

from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.utils import get_column_letter

from accounts.models import AttendanceUserMap
from profiles.models import Profile, Factory
from shifts.models import Shift
from shift_assignment.models import ShiftAssignment
from leave_management.models import LeaveApplicationDate

from .decorators import permission_required_custom
from .models import Attendance


UNKNOWN_DEVICE_ID = "UNKNOWN_DEVICE"
EMPLOYEE_KEY_SEPARATOR = "|||"


def normalize_device_id(device_id):
    if device_id is None:
        return UNKNOWN_DEVICE_ID

    value = str(device_id).strip()

    return value or UNKNOWN_DEVICE_ID


def normalize_optional_device_id(device_id):
    """
    Normalize an optional device value coming from the browser.

    Missing / unknown device values are treated as UNKNOWN_DEVICE
    internally.

    The physical attendance table will use SQL NULL when a real
    Device ID is not available.
    """
    value = str(
        device_id
        if device_id is not None
        else ""
    ).strip()

    if not value:
        return UNKNOWN_DEVICE_ID

    if value.lower() in {
        "unknown_device",
        "unknown",
        "null",
        "none",
        "-",
    }:
        return UNKNOWN_DEVICE_ID

    return value


def get_database_device_id(device_id):
    """
    Return the value that should be written to attendance.deviceid.

    A real mapped Device ID is preserved.

    UNKNOWN_DEVICE / missing device is written as SQL NULL instead
    of the literal UNKNOWN_DEVICE string.
    """
    normalized_device_id = normalize_optional_device_id(
        device_id
    )

    if normalized_device_id == UNKNOWN_DEVICE_ID:
        return None

    return normalized_device_id


def get_unknown_device_query():
    return (
        Q(device_id__isnull=True)
        | Q(device_id="")
        | Q(device_id=UNKNOWN_DEVICE_ID)
    )


def apply_device_filter(queryset, device_id):
    normalized_device_id = normalize_device_id(device_id)

    if normalized_device_id == UNKNOWN_DEVICE_ID:
        return queryset.filter(get_unknown_device_query())

    return queryset.filter(device_id=normalized_device_id)


def make_employee_key(device_id, enrollid):
    return (
        f"{normalize_device_id(device_id)}"
        f"{EMPLOYEE_KEY_SEPARATOR}"
        f"{enrollid}"
    )


def split_employee_key(value):
    if not value:
        return "", None

    value = str(value).strip()

    if EMPLOYEE_KEY_SEPARATOR in value:
        device_id, enrollid = value.split(
            EMPLOYEE_KEY_SEPARATOR,
            1,
        )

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

    total_seconds = int(
        (end_dt - start_dt).total_seconds()
    )

    if total_seconds < 0:
        return "-"

    hours = total_seconds // 3600
    minutes = (total_seconds % 3600) // 60

    return f"{hours:02d}h {minutes:02d}m"


def format_duration(start_time, end_time):
    if not start_time or not end_time:
        return "-"

    start_dt = datetime.combine(
        datetime.today(),
        start_time,
    )

    end_dt = datetime.combine(
        datetime.today(),
        end_time,
    )

    return format_duration_by_datetime(
        start_dt,
        end_dt,
    )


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

    last_day = date(
        year,
        month,
        calendar.monthrange(year, month)[1],
    )

    return first_day, last_day


def get_attendance_table_name():
    return Attendance._meta.db_table


def get_date_range_label(start_date, end_date):
    today = timezone.localdate()

    if start_date == end_date:
        if start_date == today:
            return (
                f"Today · "
                f"{start_date.strftime('%d %b %Y')}"
            )

        return start_date.strftime("%d %b %Y")

    if (
        start_date.year == end_date.year
        and start_date.month == end_date.month
    ):
        return start_date.strftime("%B %Y")

    return (
        f"{start_date.strftime('%d %b %Y')}"
        f" - "
        f"{end_date.strftime('%d %b %Y')}"
    )


def get_factory_obj(profile):
    if not profile:
        return None

    return getattr(profile, "factory", None)


def get_factory_display(profile):
    factory = get_factory_obj(profile)

    if factory:
        return str(factory)

    if not profile:
        return "-"

    factory_category = getattr(
        profile,
        "factory_category",
        None,
    )

    factory_no = getattr(
        profile,
        "factory_no",
        None,
    )

    if not factory_category:
        return "-"

    try:
        factory_name = (
            profile.get_factory_category_display()
        )
    except Exception:
        factory_name = (
            str(factory_category)
            .replace("_", " ")
            .title()
        )

    if factory_no:
        return f"{factory_name} {factory_no}"

    return factory_name


def get_factory_name_display(profile):
    factory = get_factory_obj(profile)

    if factory:
        return factory.factory_name or "-"

    if not profile:
        return "-"

    factory_category = getattr(
        profile,
        "factory_category",
        None,
    )

    if not factory_category:
        return "-"

    try:
        return profile.get_factory_category_display()
    except Exception:
        return (
            str(factory_category)
            .replace("_", " ")
            .title()
        )


def get_factory_no_display(profile):
    factory = get_factory_obj(profile)

    if factory:
        return factory.factory_no or "-"

    if not profile:
        return "-"

    return getattr(profile, "factory_no", None) or "-"


def get_shift_category_value(profile):
    if not profile:
        return ""

    return getattr(profile, "shift_category", "") or ""


def get_shift_category_display(profile):
    if not profile:
        return "-"

    shift_category = get_shift_category_value(profile)

    if not shift_category:
        return "-"

    try:
        return profile.get_shift_category_display()
    except Exception:
        return (
            str(shift_category)
            .replace("_", " ")
            .title()
        )


def calculate_late_early(
    row_date,
    login_time,
    logout_date,
    logout_time,
    shift,
):
    late = "-"
    early_out = "-"

    if not shift:
        return late, early_out

    if login_time and getattr(
        shift,
        "login_end",
        None,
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
            and login_dt > allowed_login_dt
        ):
            difference = login_dt - allowed_login_dt

            late = format_minutes(
                int(
                    difference.total_seconds()
                    // 60
                )
            )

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

        expected_logout_date = row_date

        if getattr(
            shift,
            "crosses_midnight",
            False,
        ):
            expected_logout_date = (
                row_date
                + timedelta(days=1)
            )

        allowed_logout_dt = combine_dt(
            expected_logout_date,
            shift.logout_start,
        )

        if (
            logout_dt
            and allowed_logout_dt
            and logout_dt < allowed_logout_dt
        ):
            difference = (
                allowed_logout_dt
                - logout_dt
            )

            early_out = format_minutes(
                int(
                    difference.total_seconds()
                    // 60
                )
            )

    return late, early_out


def get_auth_employee_maps():
    return (
        AttendanceUserMap.objects
        .select_related(
            "user",
            "user__profile",
            "user__profile__factory",
            "user__profile__shift",
        )
        .filter(user__isnull=False)
        .order_by(
            "device_id",
            "enrollid",
            "machine_name",
        )
    )


def get_employee_options():
    options = []

    for employee_map in get_auth_employee_maps():
        user = employee_map.user

        profile = getattr(
            user,
            "profile",
            None,
        )

        display_name = (
            employee_map.machine_name
            or user.get_full_name()
            or user.first_name
            or user.username
        )

        device_id = normalize_device_id(
            getattr(
                employee_map,
                "device_id",
                UNKNOWN_DEVICE_ID,
            )
        )

        options.append({
            "value": make_employee_key(
                device_id,
                employee_map.enrollid,
            ),
            "enrollid": employee_map.enrollid,
            "device_id": device_id,
            "name": display_name,
            "machine_name": (
                employee_map.machine_name
                or display_name
            ),
            "factory_name": (
                get_factory_display(profile)
            ),
            "shift_name": (
                profile.shift.name
                if (
                    profile
                    and getattr(profile, "shift", None)
                )
                else get_shift_category_display(profile)
            ),
            "enroll_device_text": (
                f"{employee_map.enrollid}"
                f" / "
                f"{device_id}"
            ),
        })

    return options


def get_request_filters(request):
    today = timezone.localdate()

    search = request.GET.get(
        "search",
        "",
    ).strip()

    employee = request.GET.get(
        "employee",
        "",
    ).strip()

    quick = request.GET.get(
        "quick",
        "",
    ).strip()

    single_date_text = request.GET.get(
        "date",
        "",
    ).strip()

    start_date_text = request.GET.get(
        "start_date",
        "",
    ).strip()

    end_date_text = request.GET.get(
        "end_date",
        "",
    ).strip()

    month_text = request.GET.get(
        "month",
        "",
    ).strip()

    year_text = request.GET.get(
        "year",
        "",
    ).strip()

    shift_id = request.GET.get(
        "shift",
        request.GET.get(
            "shift_category",
            "",
        ),
    ).strip()

    factory_id = request.GET.get(
        "factory",
        "",
    ).strip()

    factory_category = request.GET.get(
        "factory_category",
        "",
    ).strip()

    factory_no = request.GET.get(
        "factory_no",
        "",
    ).strip()

    selected_month = parse_int_value(
        month_text,
        None,
    )

    selected_year = parse_int_value(
        year_text,
        None,
    )

    single_date = parse_date_value(
        single_date_text
    )

    start_date = parse_date_value(
        start_date_text
    )

    end_date = parse_date_value(
        end_date_text
    )

    if quick == "today":
        start_date = today
        end_date = today
        single_date = today
        selected_year = today.year
        selected_month = today.month

    elif quick == "this_month":
        start_date, end_date = (
            get_month_date_range(
                today.year,
                today.month,
            )
        )

        single_date = None
        selected_year = today.year
        selected_month = today.month

    elif quick == "this_year":
        start_date = date(
            today.year,
            1,
            1,
        )

        end_date = date(
            today.year,
            12,
            31,
        )

        single_date = None
        selected_year = today.year
        selected_month = None

    elif selected_year and selected_month:
        if (
            selected_month < 1
            or selected_month > 12
        ):
            selected_month = today.month

        start_date, end_date = (
            get_month_date_range(
                selected_year,
                selected_month,
            )
        )

        single_date = None
        quick = ""

    elif selected_year and not selected_month:
        start_date = date(
            selected_year,
            1,
            1,
        )

        end_date = date(
            selected_year,
            12,
            31,
        )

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

        if (
            start_date.year == end_date.year
            and start_date.month == end_date.month
        ):
            selected_month = start_date.month
        else:
            selected_month = None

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
        start_date, end_date = (
            end_date,
            start_date,
        )

    return {
        "search": search,
        "employee": employee,
        "single_date": single_date,
        "start_date": start_date,
        "end_date": end_date,
        "quick": quick,
        "month": selected_month,
        "year": selected_year,
        "shift": shift_id,
        "factory": factory_id,
        "factory_category": factory_category,
        "factory_no": factory_no,
        "date_range_label": (
            get_date_range_label(
                start_date,
                end_date,
            )
        ),
    }


def filter_employee_maps(filters):
    employee_maps = get_auth_employee_maps()

    search = filters.get(
        "search",
        "",
    )

    employee = filters.get(
        "employee",
        "",
    )

    shift_id = filters.get(
        "shift",
        "",
    )

    factory_id = filters.get(
        "factory",
        "",
    )

    factory_category = filters.get(
        "factory_category",
        "",
    )

    factory_no = filters.get(
        "factory_no",
        "",
    )

    if employee:
        (
            selected_device_id,
            selected_enrollid,
        ) = split_employee_key(employee)

        if selected_enrollid:
            employee_maps = employee_maps.filter(
                enrollid=selected_enrollid
            )

            if (
                selected_device_id
                and selected_device_id
                != UNKNOWN_DEVICE_ID
            ):
                employee_maps = apply_device_filter(
                    employee_maps,
                    selected_device_id,
                )

    if search:
        employee_maps = employee_maps.filter(
            Q(
                user__username__icontains=search
            )
            | Q(
                user__first_name__icontains=search
            )
            | Q(
                user__last_name__icontains=search
            )
            | Q(
                user__email__icontains=search
            )
            | Q(
                user__profile__mobile_no__icontains=search
            )
            | Q(
                machine_name__icontains=search
            )
            | Q(
                device_id__icontains=search
            )
            | Q(
                enrollid__icontains=search
            )
        )

    if factory_id:
        if str(factory_id).isdigit():
            employee_maps = employee_maps.filter(
                user__profile__factory_id=(
                    int(factory_id)
                )
            )
        else:
            employee_maps = employee_maps.filter(
                user__profile__factory__factory_name__icontains=(
                    factory_id
                )
            )

    if factory_category:
        employee_maps = employee_maps.filter(
            Q(
                user__profile__factory__factory_name__icontains=(
                    factory_category
                )
            )
            | Q(
                user__profile__factory_category=(
                    factory_category
                )
            )
        )

    if factory_no:
        employee_maps = employee_maps.filter(
            Q(
                user__profile__factory__factory_no=(
                    factory_no
                )
            )
            | Q(
                user__profile__factory_no=(
                    factory_no
                )
            )
        )

    return employee_maps.distinct()


def fetch_raw_attendance_groups(
    start_date,
    end_date,
):
    table_name = get_attendance_table_name()

    raw_end_date = (
        end_date
        + timedelta(days=1)
    )

    with connection.cursor() as cursor:
        cursor.execute(
            f"""
                SELECT
                    COALESCE(
                        NULLIF(
                            TRIM(
                                CAST(deviceid AS CHAR)
                            ),
                            ''
                        ),
                        %s
                    ) AS normalized_device_id,
                    enrollid,
                    `date`,
                    MIN(`time`) AS login_time,
                    MAX(`time`) AS logout_time,
                    COUNT(id) AS total_punches,
                    MIN(
                        NULLIF(
                            TRIM(name),
                            ''
                        )
                    ) AS machine_name
                FROM `{table_name}`
                WHERE enrollid IS NOT NULL
                  AND `date` >= %s
                  AND `date` <= %s
                GROUP BY
                    COALESCE(
                        NULLIF(
                            TRIM(
                                CAST(deviceid AS CHAR)
                            ),
                            ''
                        ),
                        %s
                    ),
                    enrollid,
                    `date`
                ORDER BY
                    `date`,
                    normalized_device_id,
                    enrollid
            """,
            [
                UNKNOWN_DEVICE_ID,
                start_date,
                raw_end_date,
                UNKNOWN_DEVICE_ID,
            ],
        )

        raw_rows = cursor.fetchall()

    grouped = {}

    for item in raw_rows:
        device_id = normalize_device_id(
            item[0]
        )

        try:
            enrollid = int(item[1])
        except (TypeError, ValueError):
            continue

        row_date = item[2]

        grouped[
            (
                device_id,
                enrollid,
                row_date,
            )
        ] = {
            "device_id": device_id,
            "enrollid": enrollid,
            "date": row_date,
            "login_time": item[3],
            "raw_logout_time": item[4],
            "total_punches": item[5] or 0,
            "raw_machine_name": item[6] or "",
        }

    return grouped


def build_raw_attendance_fallback_map(
    raw_attendance_by_key,
):
    fallback_map = {}

    for (
        _device_id,
        enrollid,
        row_date,
    ), attendance_row in (
        raw_attendance_by_key.items()
    ):
        fallback_key = (
            enrollid,
            row_date,
        )

        fallback_map.setdefault(
            fallback_key,
            [],
        ).append(attendance_row)

    return fallback_map


def resolve_raw_attendance_row(
    raw_attendance_by_key,
    raw_attendance_fallback_map,
    device_id,
    enrollid,
    row_date,
):
    exact_row = raw_attendance_by_key.get(
        (
            device_id,
            enrollid,
            row_date,
        )
    )

    if exact_row:
        return exact_row

    fallback_rows = list(
        raw_attendance_fallback_map.get(
            (
                enrollid,
                row_date,
            ),
            [],
        )
    )

    if not fallback_rows:
        return None

    if len(fallback_rows) == 1:
        return fallback_rows[0]

    normalized_device_id = normalize_device_id(
        device_id
    )

    if normalized_device_id != UNKNOWN_DEVICE_ID:
        for fallback_row in fallback_rows:
            if (
                normalize_device_id(
                    fallback_row.get("device_id")
                )
                == normalized_device_id
            ):
                return fallback_row

    named_rows = [
        row
        for row in fallback_rows
        if str(
            row.get(
                "raw_machine_name",
                "",
            )
        ).strip()
    ]

    if len(named_rows) == 1:
        return named_rows[0]

    non_unknown_rows = [
        row
        for row in fallback_rows
        if normalize_device_id(
            row.get("device_id")
        ) != UNKNOWN_DEVICE_ID
    ]

    if len(non_unknown_rows) == 1:
        return non_unknown_rows[0]

    fallback_rows.sort(
        key=lambda row: (
            normalize_device_id(
                row.get("device_id")
            )
            == UNKNOWN_DEVICE_ID,
            normalize_device_id(
                row.get("device_id")
            ),
        )
    )

    return fallback_rows[0]


def get_assignment_map(
    employee_maps,
    date_list,
):
    if not employee_maps or not date_list:
        return {}

    assignments = (
        ShiftAssignment.objects
        .select_related(
            "employee",
            "shift",
        )
        .filter(
            employee__in=employee_maps,
            shift_date__in=date_list,
            is_active=True,
        )
    )

    assignment_by_key = {}

    for assignment in assignments:
        employee_map = assignment.employee

        device_id = normalize_device_id(
            getattr(
                employee_map,
                "device_id",
                UNKNOWN_DEVICE_ID,
            )
        )

        exact_key = (
            device_id,
            employee_map.enrollid,
            assignment.shift_date,
        )

        fallback_key = (
            employee_map.enrollid,
            assignment.shift_date,
        )

        assignment_by_key[
            exact_key
        ] = assignment

        assignment_by_key[
            fallback_key
        ] = assignment

    return assignment_by_key


def get_leave_date_map(
    employee_maps,
    start_date,
    end_date,
):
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
            leave_application__employee_id__in=(
                user_ids
            ),
            leave_date__gte=start_date,
            leave_date__lte=end_date,
        )
        .values_list(
            "leave_application__employee_id",
            "leave_date",
        )
    )

    return {
        (
            user_id,
            leave_date,
        ): True
        for user_id, leave_date in leave_rows
    }


def build_status(
    login_time,
    logout_time,
    late,
    early_out,
    is_leave=False,
    is_future=False,
):
    if is_leave:
        return "Leave"

    if is_future:
        return "Upcoming"

    if not login_time:
        return "Absent"

    if login_time and not logout_time:
        return "Pending"

    return "Present"


def sync_employee_map_from_attendance(
    employee_map,
    attendance_row,
):
    if not employee_map or not attendance_row:
        return

    update_fields = []

    current_device_id = normalize_device_id(
        getattr(
            employee_map,
            "device_id",
            UNKNOWN_DEVICE_ID,
        )
    )

    attendance_device_id = normalize_device_id(
        attendance_row.get(
            "device_id",
            UNKNOWN_DEVICE_ID,
        )
    )

    if (
        current_device_id == UNKNOWN_DEVICE_ID
        and attendance_device_id
        != UNKNOWN_DEVICE_ID
    ):
        employee_map.device_id = attendance_device_id
        update_fields.append("device_id")

    current_machine_name = str(
        getattr(
            employee_map,
            "machine_name",
            "",
        )
        or ""
    ).strip()

    attendance_machine_name = str(
        attendance_row.get(
            "raw_machine_name",
            "",
        )
        or ""
    ).strip()

    if (
        not current_machine_name
        and attendance_machine_name
    ):
        employee_map.machine_name = (
            attendance_machine_name
        )

        update_fields.append(
            "machine_name"
        )

    if update_fields:
        try:
            employee_map.save(
                update_fields=update_fields
            )
        except Exception:
            pass


def build_grouped_rows(filters):
    start_date = filters["start_date"]
    end_date = filters["end_date"]

    date_list = get_date_list(
        start_date,
        end_date,
    )

    if not date_list:
        return []

    employee_maps = list(
        filter_employee_maps(filters)
    )

    if not employee_maps:
        return []

    raw_attendance_by_key = (
        fetch_raw_attendance_groups(
            start_date,
            end_date,
        )
    )

    raw_attendance_fallback_map = (
        build_raw_attendance_fallback_map(
            raw_attendance_by_key
        )
    )

    assignment_by_key = get_assignment_map(
        employee_maps,
        date_list,
    )

    leave_map = get_leave_date_map(
        employee_maps,
        start_date,
        end_date,
    )

    today = timezone.localdate()
    rows = []
    skip_keys = set()

    for row_date in date_list:
        for employee_map in employee_maps:
            mapped_device_id = normalize_device_id(
                getattr(
                    employee_map,
                    "device_id",
                    UNKNOWN_DEVICE_ID,
                )
            )

            enrollid = employee_map.enrollid

            mapped_row_key = (
                mapped_device_id,
                enrollid,
                row_date,
            )

            if mapped_row_key in skip_keys:
                continue

            user = employee_map.user

            profile = getattr(
                user,
                "profile",
                None,
            )

            attendance_row = (
                resolve_raw_attendance_row(
                    raw_attendance_by_key=(
                        raw_attendance_by_key
                    ),
                    raw_attendance_fallback_map=(
                        raw_attendance_fallback_map
                    ),
                    device_id=mapped_device_id,
                    enrollid=enrollid,
                    row_date=row_date,
                )
            )

            if not attendance_row:
                continue

            sync_employee_map_from_attendance(
                employee_map,
                attendance_row,
            )

            resolved_device_id = (
                normalize_device_id(
                    attendance_row.get(
                        "device_id",
                        mapped_device_id,
                    )
                )
            )

            resolved_row_key = (
                resolved_device_id,
                enrollid,
                row_date,
            )

            assignment = (
                assignment_by_key.get(
                    mapped_row_key
                )
                or assignment_by_key.get(
                    resolved_row_key
                )
                or assignment_by_key.get(
                    (
                        enrollid,
                        row_date,
                    )
                )
            )

            default_shift = (
                getattr(
                    profile,
                    "shift",
                    None,
                )
                if profile
                else None
            )

            shift = (
                assignment.shift
                if assignment
                else default_shift
            )

            if (
                shift
                and not getattr(
                    shift,
                    "is_active",
                    True,
                )
                and not assignment
            ):
                shift = None

            selected_shift_id = parse_int_value(
                filters.get(
                    "shift",
                    "",
                ),
                None,
            )

            if (
                selected_shift_id
                and (
                    not shift
                    or shift.id != selected_shift_id
                )
            ):
                continue

            shift_name = (
                shift.name
                if shift
                else "Not Assigned"
            )

            login_time = attendance_row[
                "login_time"
            ]

            same_day_last_punch = (
                attendance_row[
                    "raw_logout_time"
                ]
            )

            total_punches = (
                attendance_row[
                    "total_punches"
                ]
            )

            raw_machine_name = str(
                attendance_row[
                    "raw_machine_name"
                ]
                or ""
            ).strip()

            actual_logout_time = None
            actual_logout_date = None
            duration = "-"

            if (
                shift
                and getattr(
                    shift,
                    "crosses_midnight",
                    False,
                )
            ):
                next_day = (
                    row_date
                    + timedelta(days=1)
                )

                next_day_row = (
                    resolve_raw_attendance_row(
                        raw_attendance_by_key=(
                            raw_attendance_by_key
                        ),
                        raw_attendance_fallback_map=(
                            raw_attendance_fallback_map
                        ),
                        device_id=resolved_device_id,
                        enrollid=enrollid,
                        row_date=next_day,
                    )
                )

                login_dt = combine_dt(
                    row_date,
                    login_time,
                )

                if next_day_row:
                    candidate_logout_time = (
                        next_day_row[
                            "raw_logout_time"
                        ]
                    )

                    candidate_logout_dt = combine_dt(
                        next_day,
                        candidate_logout_time,
                    )

                    shift_logout_start_dt = combine_dt(
                        next_day,
                        shift.logout_start,
                    )

                    shift_logout_end_dt = combine_dt(
                        next_day,
                        shift.logout_end,
                    )

                    if (
                        candidate_logout_dt
                        and shift_logout_start_dt
                        and shift_logout_end_dt
                        and (
                            shift_logout_start_dt
                            <= candidate_logout_dt
                            <= shift_logout_end_dt
                        )
                    ):
                        actual_logout_time = (
                            candidate_logout_time
                        )

                        actual_logout_date = next_day

                        duration = (
                            format_duration_by_datetime(
                                login_dt,
                                candidate_logout_dt,
                            )
                        )

                        skip_keys.add(
                            (
                                resolved_device_id,
                                enrollid,
                                next_day,
                            )
                        )

                        skip_keys.add(
                            (
                                mapped_device_id,
                                enrollid,
                                next_day,
                            )
                        )

            elif (
                total_punches > 1
                and same_day_last_punch
                and same_day_last_punch
                != login_time
            ):
                actual_logout_time = (
                    same_day_last_punch
                )

                actual_logout_date = row_date

                duration = format_duration(
                    login_time,
                    same_day_last_punch,
                )

            late, early_out = calculate_late_early(
                row_date=row_date,
                login_time=login_time,
                logout_date=actual_logout_date,
                logout_time=actual_logout_time,
                shift=shift,
            )

            is_leave = bool(
                leave_map.get(
                    (
                        user.id,
                        row_date,
                    )
                )
            )

            is_future = row_date > today

            status = build_status(
                login_time=login_time,
                logout_time=actual_logout_time,
                late=late,
                early_out=early_out,
                is_leave=is_leave,
                is_future=is_future,
            )

            if status not in [
                "Present",
                "Pending",
            ]:
                continue

            machine_name = (
                raw_machine_name
                or str(
                    getattr(
                        employee_map,
                        "machine_name",
                        "",
                    )
                    or ""
                ).strip()
                or user.get_full_name()
                or user.first_name
                or user.username
            )

            shift_category = (
                get_shift_category_value(profile)
            )

            shift_category_display = (
                get_shift_category_display(profile)
            )

            rows.append({
                "device_id": resolved_device_id,
                "enrollid": enrollid,
                "enroll_device_text": (
                    f"{enrollid} / "
                    f"{resolved_device_id}"
                ),
                "date": row_date,
                "employee_map": employee_map,
                "user": user,
                "profile": profile,
                "machine_name": machine_name,
                "factory_name": (
                    get_factory_name_display(
                        profile
                    )
                ),
                "factory_no": (
                    get_factory_no_display(
                        profile
                    )
                ),
                "factory_display": (
                    get_factory_display(
                        profile
                    )
                ),
                "shift_category": (
                    shift_category
                ),
                "shift_category_display": (
                    shift_category_display
                ),
                "shift_id": (
                    shift.id
                    if shift
                    else None
                ),
                "shift_name": shift_name,
                "effective_shift_name": shift_name,
                "login_time": login_time,
                "logout_time": (
                    actual_logout_time
                ),
                "logout_date": (
                    actual_logout_date
                ),
                "duration": duration,
                "late": late,
                "early_out": early_out,
                "status": status,
                "is_present_day": (
                    status == "Present"
                ),
                "is_pending_day": (
                    status == "Pending"
                ),
                "is_leave_day": False,
                "is_absent_day": False,
                "is_future_day": False,
            })

    rows.sort(
        key=lambda item: (
            item["date"],
            item["machine_name"] or "",
            item["device_id"],
            item["enrollid"],
        ),
        reverse=True,
    )

    return rows


def serialize_attendance_row(row):
    return {
        "date": row["date"].strftime(
            "%Y-%m-%d"
        ),
        "date_display": row["date"].strftime(
            "%d %b %Y"
        ),
        "enrollid": row["enrollid"],
        "device_id": row["device_id"],
        "enroll_device_text": row[
            "enroll_device_text"
        ],
        "machine_name": row.get(
            "machine_name",
            "",
        ),
        "factory_name": row.get(
            "factory_name",
            "-",
        ),
        "factory_no": row.get(
            "factory_no",
            "-",
        ),
        "factory_display": row.get(
            "factory_display",
            "-",
        ),
        "shift_category": row.get(
            "shift_category",
            "",
        ),
        "shift_category_display": row.get(
            "shift_category_display",
            "-",
        ),
        "shift_id": row.get(
            "shift_id",
        ),
        "shift_name": row.get(
            "shift_name",
            "-",
        ),
        "effective_shift_name": row.get(
            "shift_name",
            "-",
        ),
        "login_time": (
            row["login_time"].strftime(
                "%I:%M %p"
            )
            if row.get("login_time")
            else "-"
        ),
        "logout_time": (
            row["logout_time"].strftime(
                "%I:%M %p"
            )
            if row.get("logout_time")
            else "-"
        ),
        "logout_date": (
            row["logout_date"].strftime(
                "%d %b %Y"
            )
            if row.get("logout_date")
            else ""
        ),
        "duration": row.get(
            "duration",
            "-",
        ),
        "late": row.get(
            "late",
            "-",
        ),
        "early_out": row.get(
            "early_out",
            "-",
        ),
        "status": row.get(
            "status",
            "-",
        ),
    }


def calculate_summary_cards(
    filtered_rows,
    filters,
):
    employee_maps = list(
        filter_employee_maps(filters)
    )

    date_list = get_date_list(
        filters["start_date"],
        filters["end_date"],
    )

    total_employee = len({
        (
            row.get("device_id"),
            row.get("enrollid"),
        )
        for row in filtered_rows
    })

    total_present = len([
        row
        for row in filtered_rows
        if row.get("status") == "Present"
    ])

    total_pending = len([
        row
        for row in filtered_rows
        if row.get("status") == "Pending"
    ])

    return {
        "total_records": len(filtered_rows),
        "total_employee": total_employee,
        "total_employees": total_employee,
        "total_mapped_employees": len(
            employee_maps
        ),
        "total_present": total_present,
        "total_absent": 0,
        "total_pending": total_pending,
        "pending_logout": total_pending,
        "selected_days": len(date_list),
    }


@login_required
@permission_required_custom(
    "attendance.view_attendance_management"
)
def attendance_list(request):
    per_page = request.GET.get(
        "per_page",
        "20",
    )

    filters = get_request_filters(request)
    rows = build_grouped_rows(filters)

    try:
        per_page = int(per_page)
    except (TypeError, ValueError):
        per_page = 20

    if per_page not in [
        10,
        20,
        50,
        100,
    ]:
        per_page = 20

    paginator = Paginator(
        rows,
        per_page,
    )

    page_obj = paginator.get_page(
        request.GET.get("page")
    )

    summary = calculate_summary_cards(
        rows,
        filters,
    )

    today = timezone.localdate()

    year_options = list(
        range(
            today.year - 5,
            today.year + 2,
        )
    )

    month_options = [
        {
            "value": index,
            "label": (
                calendar.month_name[index]
            ),
        }
        for index in range(1, 13)
    ]

    factory_choices = (
        Factory.objects
        .filter(factory_status="active")
        .order_by(
            "factory_name",
            "factory_no",
        )
    )

    context = {
        "page_obj": page_obj,
        "per_page": per_page,
        "search": filters["search"],
        "employee": filters["employee"],
        "single_date": (
            filters["single_date"].isoformat()
            if filters["single_date"]
            else ""
        ),
        "start_date": (
            filters["start_date"].isoformat()
            if filters["start_date"]
            else ""
        ),
        "end_date": (
            filters["end_date"].isoformat()
            if filters["end_date"]
            else ""
        ),
        "quick": filters["quick"],
        "month": filters["month"],
        "year": filters["year"],
        "date_range_label": (
            filters["date_range_label"]
        ),
        "shift": filters["shift"],
        "factory": filters["factory"],
        "factory_category": (
            filters["factory_category"]
        ),
        "factory_no": filters["factory_no"],
        "employee_options": (
            get_employee_options()
        ),
        "shift_choices": (
            Shift.objects
            .filter(is_active=True)
            .order_by(
                "name",
                "category",
            )
        ),
        "factory_choices": factory_choices,
        "factory_category_choices": [
            (
                factory.id,
                str(factory),
            )
            for factory in factory_choices
        ],
        "factory_no_choices": [
            (
                factory.factory_no,
                factory.factory_no,
            )
            for factory in factory_choices
        ],
        "year_options": year_options,
        "month_options": month_options,
        **summary,
    }

    if (
        request.headers.get(
            "x-requested-with"
        )
        == "XMLHttpRequest"
    ):
        serialized_rows = [
            serialize_attendance_row(row)
            for row in page_obj
        ]

        return JsonResponse({
            "success": True,
            "rows": serialized_rows,
            "date_range_label": (
                filters["date_range_label"]
            ),
            "total_records": (
                summary["total_records"]
            ),
            "total_employee": (
                summary["total_employee"]
            ),
            "total_employees": (
                summary["total_employees"]
            ),
            "total_mapped_employees": (
                summary[
                    "total_mapped_employees"
                ]
            ),
            "total_present": (
                summary["total_present"]
            ),
            "total_absent": 0,
            "total_pending": (
                summary["total_pending"]
            ),
            "pending_logout": (
                summary["pending_logout"]
            ),
            "selected_days": (
                summary["selected_days"]
            ),
            "current_page": page_obj.number,
            "total_pages": paginator.num_pages,
            "has_previous": (
                page_obj.has_previous()
            ),
            "has_next": (
                page_obj.has_next()
            ),
            "previous_page_number": (
                page_obj.previous_page_number()
                if page_obj.has_previous()
                else None
            ),
            "next_page_number": (
                page_obj.next_page_number()
                if page_obj.has_next()
                else None
            ),
            "showing": len(page_obj),
        })

    return render(
        request,
        "backend/attendance_list.html",
        context,
    )


def get_export_filename(
    filters,
    extension,
):
    start_date = filters[
        "start_date"
    ].strftime("%Y-%m-%d")

    end_date = filters[
        "end_date"
    ].strftime("%Y-%m-%d")

    if start_date == end_date:
        return (
            f"attendance_report_"
            f"{start_date}."
            f"{extension}"
        )

    return (
        f"attendance_report_"
        f"{start_date}_to_"
        f"{end_date}."
        f"{extension}"
    )


def get_export_shift_display(row):
    if row.get("status") not in [
        "Present",
        "Pending",
    ]:
        return "-"

    return (
        row.get(
            "shift_name",
            "",
        )
        or row.get(
            "effective_shift_name",
            "",
        )
        or row.get(
            "shift_category_display",
            "",
        )
        or row.get(
            "shift_category",
            "",
        )
        or "-"
    )


@login_required
@permission_required_custom(
    "attendance.export_attendance_excel"
)
def attendance_export_excel(request):
    filters = get_request_filters(request)
    rows = build_grouped_rows(filters)

    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "Attendance"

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

    worksheet.append(headers)

    header_fill = PatternFill(
        "solid",
        fgColor="1F2937",
    )

    header_font = Font(
        color="FFFFFF",
        bold=True,
    )

    for cell in worksheet[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(
            horizontal="center",
            vertical="center",
        )

    for row in rows:
        worksheet.append([
            row["date"].strftime(
                "%Y-%m-%d"
            ),
            row.get(
                "enroll_device_text",
                "",
            ),
            row.get(
                "machine_name",
                "",
            ),
            row.get(
                "factory_display",
                "-",
            ),
            get_export_shift_display(row),
            (
                row["login_time"].strftime(
                    "%I:%M %p"
                )
                if row.get("login_time")
                else "-"
            ),
            (
                row["logout_time"].strftime(
                    "%I:%M %p"
                )
                if row.get("logout_time")
                else "-"
            ),
            row.get(
                "duration",
                "-",
            ),
            row.get(
                "late",
                "-",
            ),
            row.get(
                "early_out",
                "-",
            ),
            row.get(
                "status",
                "-",
            ),
        ])

    for row_cells in worksheet.iter_rows():
        for cell in row_cells:
            cell.alignment = Alignment(
                vertical="center",
                wrap_text=True,
            )

    for column_cells in worksheet.columns:
        maximum_length = 0

        column_letter = get_column_letter(
            column_cells[0].column
        )

        for cell in column_cells:
            value = (
                str(cell.value)
                if cell.value is not None
                else ""
            )

            maximum_length = max(
                maximum_length,
                len(value),
            )

        worksheet.column_dimensions[
            column_letter
        ].width = min(
            maximum_length + 3,
            30,
        )

    filename = get_export_filename(
        filters,
        "xlsx",
    )

    response = HttpResponse(
        content_type=(
            "application/vnd.openxmlformats-"
            "officedocument.spreadsheetml.sheet"
        )
    )

    response[
        "Content-Disposition"
    ] = (
        f'attachment; '
        f'filename="{filename}"'
    )

    workbook.save(response)

    return response


@login_required
@permission_required_custom(
    "attendance.export_attendance_pdf"
)
def attendance_export_pdf(request):
    filters = get_request_filters(request)
    rows = build_grouped_rows(filters)

    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import (
            A4,
            landscape,
        )
        from reportlab.lib.styles import (
            getSampleStyleSheet,
        )
        from reportlab.lib.units import inch
        from reportlab.platypus import (
            SimpleDocTemplate,
            Table,
            TableStyle,
            Paragraph,
            Spacer,
        )
    except Exception:
        return HttpResponse(
            (
                "PDF export requires reportlab. "
                "Install it using: "
                "pip install reportlab"
            ),
            status=500,
        )

    filename = get_export_filename(
        filters,
        "pdf",
    )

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

    title = Paragraph(
        "Attendance Report",
        styles["Title"],
    )

    subtitle = Paragraph(
        filters["date_range_label"],
        styles["Normal"],
    )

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
            row["date"].strftime(
                "%Y-%m-%d"
            ),
            row.get(
                "enroll_device_text",
                "",
            ),
            row.get(
                "machine_name",
                "",
            ),
            row.get(
                "factory_display",
                "-",
            ),
            get_export_shift_display(row),
            (
                row["login_time"].strftime(
                    "%I:%M %p"
                )
                if row.get("login_time")
                else "-"
            ),
            (
                row["logout_time"].strftime(
                    "%I:%M %p"
                )
                if row.get("logout_time")
                else "-"
            ),
            row.get(
                "duration",
                "-",
            ),
            row.get(
                "late",
                "-",
            ),
            row.get(
                "early_out",
                "-",
            ),
            row.get(
                "status",
                "-",
            ),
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
        ],
    )

    table.setStyle(
        TableStyle([
            (
                "BACKGROUND",
                (0, 0),
                (-1, 0),
                colors.HexColor("#1F2937"),
            ),
            (
                "TEXTCOLOR",
                (0, 0),
                (-1, 0),
                colors.white,
            ),
            (
                "FONTNAME",
                (0, 0),
                (-1, 0),
                "Helvetica-Bold",
            ),
            (
                "FONTSIZE",
                (0, 0),
                (-1, 0),
                7,
            ),
            (
                "FONTSIZE",
                (0, 1),
                (-1, -1),
                6,
            ),
            (
                "ALIGN",
                (0, 0),
                (-1, -1),
                "CENTER",
            ),
            (
                "VALIGN",
                (0, 0),
                (-1, -1),
                "MIDDLE",
            ),
            (
                "GRID",
                (0, 0),
                (-1, -1),
                0.25,
                colors.HexColor("#D1D5DB"),
            ),
            (
                "ROWBACKGROUNDS",
                (0, 1),
                (-1, -1),
                [
                    colors.white,
                    colors.HexColor("#F9FAFB"),
                ],
            ),
        ])
    )

    document.build([
        title,
        Spacer(
            1,
            0.1 * inch,
        ),
        subtitle,
        Spacer(
            1,
            0.18 * inch,
        ),
        table,
    ])

    pdf = buffer.getvalue()
    buffer.close()

    response = HttpResponse(
        content_type="application/pdf"
    )

    response[
        "Content-Disposition"
    ] = (
        f'attachment; '
        f'filename="{filename}"'
    )

    response.write(pdf)

    return response


def build_employee_calendar_rows(
    employee_map,
    start_date,
    end_date,
    attendance_rows,
):
    user = employee_map.user

    profile = getattr(
        user,
        "profile",
        None,
    )

    today = timezone.localdate()

    device_id = normalize_device_id(
        getattr(
            employee_map,
            "device_id",
            UNKNOWN_DEVICE_ID,
        )
    )

    attendance_by_date = {
        row["date"]: row
        for row in attendance_rows
        if (
            row["enrollid"]
            == employee_map.enrollid
        )
    }

    leave_dates = set(
        LeaveApplicationDate.objects
        .filter(
            leave_application__employee=user,
            leave_date__gte=start_date,
            leave_date__lte=end_date,
        )
        .values_list(
            "leave_date",
            flat=True,
        )
    )

    assignments = (
        ShiftAssignment.objects
        .select_related("shift")
        .filter(
            employee=employee_map,
            shift_date__gte=start_date,
            shift_date__lte=end_date,
            is_active=True,
        )
    )

    assignment_by_date = {
        item.shift_date: item
        for item in assignments
    }

    shift_category = get_shift_category_value(
        profile
    )

    shift_category_display = (
        get_shift_category_display(profile)
    )

    rows = []
    current_day = start_date

    while current_day <= end_date:
        attendance_row = (
            attendance_by_date.get(
                current_day
            )
        )

        assignment = (
            assignment_by_date.get(
                current_day
            )
        )

        default_shift = (
            getattr(
                profile,
                "shift",
                None,
            )
            if profile
            else None
        )

        shift = (
            assignment.shift
            if assignment
            else default_shift
        )

        if (
            shift
            and not getattr(
                shift,
                "is_active",
                True,
            )
            and not assignment
        ):
            shift = None

        is_leave = current_day in leave_dates
        is_future = current_day > today

        if attendance_row:
            row = attendance_row.copy()

            row["shift_category"] = (
                shift_category
            )

            row["shift_category_display"] = (
                shift_category_display
            )

            if (
                shift
                and row.get("shift_name")
                == "Not Assigned"
            ):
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
                "enrollid": (
                    employee_map.enrollid
                ),
                "enroll_device_text": (
                    f"{employee_map.enrollid}"
                    f" / "
                    f"{device_id}"
                ),
                "date": current_day,
                "machine_name": (
                    employee_map.machine_name
                    or user.get_full_name()
                    or user.first_name
                    or user.username
                ),
                "login_time": None,
                "logout_time": None,
                "logout_date": None,
                "duration": "-",
                "late": "-",
                "early_out": "-",
                "shift_name": (
                    shift.name
                    if shift
                    else "Not Assigned"
                ),
                "shift_category": (
                    shift_category
                ),
                "shift_category_display": (
                    shift_category_display
                ),
                "factory_name": (
                    get_factory_name_display(
                        profile
                    )
                ),
                "factory_no": (
                    get_factory_no_display(
                        profile
                    )
                ),
                "factory_display": (
                    get_factory_display(
                        profile
                    )
                ),
                "status": status,
                "is_present_day": False,
                "is_pending_day": False,
                "is_leave_day": (
                    status == "Leave"
                ),
                "is_absent_day": (
                    status == "Absent"
                ),
                "is_future_day": (
                    status == "Upcoming"
                ),
            }

        row["day_name"] = (
            current_day.strftime("%A")
        )

        row["dashboard_status"] = row.get(
            "status",
            "-",
        )

        rows.append(row)

        current_day += timedelta(days=1)

    return rows


def calculate_employee_detail_summary(
    calendar_rows,
):
    present_rows = [
        row
        for row in calendar_rows
        if row.get("status") == "Present"
    ]

    pending_rows = [
        row
        for row in calendar_rows
        if row.get("status") == "Pending"
    ]

    late_rows = [
        row
        for row in calendar_rows
        if (
            row.get("late")
            and row.get("late") != "-"
        )
    ]

    early_rows = [
        row
        for row in calendar_rows
        if (
            row.get("early_out")
            and row.get("early_out") != "-"
        )
    ]

    leave_rows = [
        row
        for row in calendar_rows
        if row.get("is_leave_day")
    ]

    absent_rows = [
        row
        for row in calendar_rows
        if row.get("is_absent_day")
    ]

    working_rows = [
        row
        for row in calendar_rows
        if not row.get("is_future_day")
    ]

    total_duration_minutes = 0

    for row in present_rows:
        duration = row.get(
            "duration",
            "-",
        )

        if not duration or duration == "-":
            continue

        try:
            hours_part = 0
            minutes_part = 0

            if "h" in duration:
                hours_part = int(
                    duration
                    .split("h")[0]
                    .strip()
                )

            if "m" in duration:
                minute_text = (
                    duration
                    .split("h")[-1]
                    .replace("m", "")
                    .strip()
                )

                minutes_part = int(
                    minute_text
                )

            total_duration_minutes += (
                hours_part * 60
                + minutes_part
            )
        except Exception:
            pass

    return {
        "total_days": len(working_rows),
        "come_days": (
            len(present_rows)
            + len(pending_rows)
        ),
        "present_days": len(present_rows),
        "pending_days": len(pending_rows),
        "late_days": len(late_rows),
        "early_out_days": len(early_rows),
        "leave_days": len(leave_rows),
        "absent_days": len(absent_rows),
        "total_duration": (
            format_minutes(
                total_duration_minutes
            )
        ),
    }


def serialize_employee_detail_row(row):
    return {
        "device_id": row["device_id"],
        "enrollid": row["enrollid"],
        "enroll_device_text": row.get(
            "enroll_device_text",
            (
                f"{row['enrollid']}"
                f" / "
                f"{row['device_id']}"
            ),
        ),
        "date": row["date"].strftime(
            "%Y-%m-%d"
        ),
        "date_display": row["date"].strftime(
            "%d %b %Y"
        ),
        "day_name": row.get(
            "day_name",
            "",
        ),
        "shift_name": row.get(
            "shift_name",
            "-",
        ),
        "shift_category": row.get(
            "shift_category",
            "",
        ),
        "shift_category_display": row.get(
            "shift_category_display",
            "-",
        ),
        "factory_name": row.get(
            "factory_name",
            "-",
        ),
        "factory_no": row.get(
            "factory_no",
            "-",
        ),
        "factory_display": row.get(
            "factory_display",
            "-",
        ),
        "login_time": (
            row["login_time"].strftime(
                "%I:%M %p"
            )
            if row.get("login_time")
            else "-"
        ),
        "logout_time": (
            row["logout_time"].strftime(
                "%I:%M %p"
            )
            if row.get("logout_time")
            else "-"
        ),
        "logout_date": (
            row["logout_date"].strftime(
                "%d %b %Y"
            )
            if row.get("logout_date")
            else ""
        ),
        "duration": row.get(
            "duration",
            "-",
        ),
        "late": row.get(
            "late",
            "-",
        ),
        "early_out": row.get(
            "early_out",
            "-",
        ),
        "dashboard_status": row.get(
            "dashboard_status",
            "-",
        ),
        "status": row.get(
            "status",
            "-",
        ),
        "is_present_day": row.get(
            "is_present_day",
            False,
        ),
        "is_pending_day": row.get(
            "is_pending_day",
            False,
        ),
        "is_leave_day": row.get(
            "is_leave_day",
            False,
        ),
        "is_absent_day": row.get(
            "is_absent_day",
            False,
        ),
        "is_future_day": row.get(
            "is_future_day",
            False,
        ),
    }


@login_required
@permission_required_custom(
    "attendance.view_employee_attendance_detail"
)
def employee_attendance_detail(
    request,
    enrollid,
):
    requested_device_id = request.GET.get(
        "device_id",
        "",
    ).strip()

    employee_maps = (
        AttendanceUserMap.objects
        .select_related(
            "user",
            "user__profile",
            "user__profile__factory",
            "user__profile__shift",
        )
        .filter(
            enrollid=enrollid,
            user__isnull=False,
        )
    )

    if (
        requested_device_id
        and normalize_device_id(
            requested_device_id
        ) != UNKNOWN_DEVICE_ID
    ):
        employee_maps = apply_device_filter(
            employee_maps,
            requested_device_id,
        )

    employee_map = get_object_or_404(
        employee_maps
    )

    user = employee_map.user

    profile = getattr(
        user,
        "profile",
        None,
    )

    today = timezone.localdate()

    selected_year_text = request.GET.get(
        "year",
        "",
    ).strip()

    selected_month_text = request.GET.get(
        "month",
        "",
    ).strip()

    selected_day = request.GET.get(
        "day",
        "",
    ).strip()

    try:
        selected_year = (
            int(selected_year_text)
            if selected_year_text
            else today.year
        )
    except (TypeError, ValueError):
        selected_year = today.year

    try:
        selected_month = (
            int(selected_month_text)
            if selected_month_text
            else today.month
        )
    except (TypeError, ValueError):
        selected_month = today.month

    if (
        selected_month < 1
        or selected_month > 12
    ):
        selected_month = today.month

    selected_date = None

    if selected_day:
        try:
            selected_date = date.fromisoformat(
                selected_day
            )
        except (TypeError, ValueError):
            selected_date = None

    if selected_date:
        range_start = selected_date
        range_end = selected_date
        selected_year = selected_date.year
        selected_month = selected_date.month
    else:
        range_start, range_end = (
            get_month_date_range(
                selected_year,
                selected_month,
            )
        )

    employee_device_id = normalize_device_id(
        getattr(
            employee_map,
            "device_id",
            UNKNOWN_DEVICE_ID,
        )
    )

    filters = {
        "search": "",
        "employee": make_employee_key(
            employee_device_id,
            employee_map.enrollid,
        ),
        "single_date": None,
        "start_date": range_start,
        "end_date": range_end,
        "quick": "",
        "month": selected_month,
        "year": selected_year,
        "shift": "",
        "factory": "",
        "factory_category": "",
        "factory_no": "",
        "date_range_label": (
            get_date_range_label(
                range_start,
                range_end,
            )
        ),
    }

    attendance_rows = build_grouped_rows(
        filters
    )

    if attendance_rows:
        first_device_id = normalize_device_id(
            attendance_rows[0].get(
                "device_id",
                employee_device_id,
            )
        )

        if (
            employee_device_id
            == UNKNOWN_DEVICE_ID
            and first_device_id
            != UNKNOWN_DEVICE_ID
        ):
            employee_device_id = first_device_id

    calendar_rows = (
        build_employee_calendar_rows(
            employee_map=employee_map,
            start_date=range_start,
            end_date=range_end,
            attendance_rows=attendance_rows,
        )
    )

    summary = (
        calculate_employee_detail_summary(
            calendar_rows
        )
    )

    paginator = Paginator(
        calendar_rows,
        31,
    )

    page_obj = paginator.get_page(
        request.GET.get("page")
    )

    employee_name = (
        employee_map.machine_name
        or user.get_full_name()
        or user.first_name
        or user.username
    )

    month_name = calendar.month_name[
        selected_month
    ]

    year_options = list(
        range(
            today.year - 5,
            today.year + 2,
        )
    )

    month_options = [
        {
            "value": index,
            "label": (
                calendar.month_name[index]
            ),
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
        "device_id": employee_device_id,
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
        "factory_name": (
            get_factory_name_display(profile)
        ),
        "factory_no": (
            get_factory_no_display(profile)
        ),
        "factory_display": (
            get_factory_display(profile)
        ),
        "shift_category": (
            get_shift_category_display(profile)
        ),
        "latest_leave_applications": (
            latest_leave_applications
        ),
        **summary,
    }

    if (
        request.headers.get(
            "x-requested-with"
        )
        == "XMLHttpRequest"
    ):
        serialized_rows = [
            serialize_employee_detail_row(row)
            for row in page_obj
        ]

        return JsonResponse({
            "success": True,
            "rows": serialized_rows,
            "total_days": (
                summary["total_days"]
            ),
            "come_days": (
                summary["come_days"]
            ),
            "present_days": (
                summary["present_days"]
            ),
            "pending_days": (
                summary["pending_days"]
            ),
            "late_days": (
                summary["late_days"]
            ),
            "early_out_days": (
                summary["early_out_days"]
            ),
            "leave_days": (
                summary["leave_days"]
            ),
            "absent_days": (
                summary["absent_days"]
            ),
            "total_duration": (
                summary["total_duration"]
            ),
            "current_page": page_obj.number,
            "total_pages": paginator.num_pages,
            "has_previous": (
                page_obj.has_previous()
            ),
            "has_next": (
                page_obj.has_next()
            ),
            "previous_page_number": (
                page_obj.previous_page_number()
                if page_obj.has_previous()
                else None
            ),
            "next_page_number": (
                page_obj.next_page_number()
                if page_obj.has_next()
                else None
            ),
        })

    return render(
        request,
        "backend/employee_attendance_detail.html",
        context,
    )


# ============================================================
# SALARY SHEETS ATTENDANCE CORRECTION
# ============================================================

def parse_time_value(value):
    """
    Parse an HTML time value (HH:MM or HH:MM:SS).

    Return a datetime.time instance or None.
    """
    value = str(value or "").strip()

    if not value:
        return None

    for time_format in (
        "%H:%M",
        "%H:%M:%S",
    ):
        try:
            return datetime.strptime(
                value,
                time_format,
            ).time()
        except (TypeError, ValueError):
            continue

    return None


def attendance_correction_error(
    message,
    *,
    status=400,
    errors=None,
    **extra,
):
    """
    Return a consistent JSON error for the Salary Sheets
    attendance-correction popup.
    """
    payload = {
        "ok": False,
        "success": False,
        "message": message,
        "errors": errors or [],
    }

    payload.update(extra)

    return JsonResponse(
        payload,
        status=status,
    )


def get_salary_correction_request_value(
    request,
    key,
    default="",
):
    """
    Read the same correction argument from GET or POST.
    """
    source = (
        request.POST
        if request.method == "POST"
        else request.GET
    )

    return source.get(
        key,
        default,
    )


def get_salary_correction_employee_map(
    request,
):
    """
    Resolve and verify the attendance mapping used by the
    Salary Sheets correction popup.

    Identity rule:

        Django user + enrollid

    must match the AttendanceUserMap.

    If a real Device ID is supplied, it must also match the map.

    If Device ID is missing, NULL, UNKNOWN_DEVICE, None or blank,
    the correction is still allowed. In that case a newly inserted
    raw attendance punch uses SQL NULL for attendance.deviceid.
    """
    employee_id = parse_int_value(
        get_salary_correction_request_value(
            request,
            "employee_id",
            None,
        ),
        None,
    )

    enrollid = parse_int_value(
        get_salary_correction_request_value(
            request,
            "enrollid",
            None,
        ),
        None,
    )

    requested_device_id = (
        normalize_optional_device_id(
            get_salary_correction_request_value(
                request,
                "device_id",
                "",
            )
        )
    )

    if not employee_id:
        return (
            None,
            attendance_correction_error(
                "Employee is required.",
            ),
        )

    if enrollid is None:
        return (
            None,
            attendance_correction_error(
                "Attendance Enroll ID is required.",
            ),
        )

    employee_map = (
        AttendanceUserMap.objects
        .select_related(
            "user",
            "user__profile",
            "user__profile__factory",
            "user__profile__shift",
        )
        .filter(
            user_id=employee_id,
            enrollid=enrollid,
            user__isnull=False,
        )
        .first()
    )

    if not employee_map:
        return (
            None,
            attendance_correction_error(
                (
                    "The employee attendance mapping "
                    "does not match the selected salary."
                ),
                status=404,
            ),
        )

    mapped_device_id = (
        normalize_optional_device_id(
            getattr(
                employee_map,
                "device_id",
                None,
            )
        )
    )

    if (
        requested_device_id != UNKNOWN_DEVICE_ID
        and mapped_device_id != UNKNOWN_DEVICE_ID
        and requested_device_id != mapped_device_id
    ):
        return (
            None,
            attendance_correction_error(
                (
                    "The supplied Device ID does not "
                    "match this employee's attendance "
                    "mapping."
                ),
                status=409,
            ),
        )

    return employee_map, None


def get_raw_attendance_punches(
    employee_map,
    start_date,
    end_date,
):
    """
    Read raw punches for one attendance-machine identity.

    Attendance.deviceid exists in the physical database table but
    is intentionally not exposed by the unmanaged Attendance
    Django model. Therefore this helper uses parameterized raw SQL.

    When the employee mapping does not have a real Device ID,
    NULL, blank and UNKNOWN_DEVICE raw rows are treated as the
    same unknown-device identity for correction purposes.
    """
    if (
        not employee_map
        or not start_date
        or not end_date
    ):
        return []

    table_name = connection.ops.quote_name(
        get_attendance_table_name()
    )

    id_column = connection.ops.quote_name(
        "id"
    )

    device_column = connection.ops.quote_name(
        "deviceid"
    )

    enroll_column = connection.ops.quote_name(
        "enrollid"
    )

    name_column = connection.ops.quote_name(
        "name"
    )

    date_column = connection.ops.quote_name(
        "date"
    )

    time_column = connection.ops.quote_name(
        "time"
    )

    normalized_device_id = (
        normalize_optional_device_id(
            getattr(
                employee_map,
                "device_id",
                None,
            )
        )
    )

    device_expression = (
        f"COALESCE("
        f"NULLIF("
        f"TRIM(CAST({device_column} AS CHAR)), "
        f"''"
        f"), "
        f"%s"
        f")"
    )

    sql = f"""
        SELECT
            {id_column},
            {device_expression}
                AS normalized_device_id,
            {enroll_column},
            {name_column},
            {date_column},
            {time_column}
        FROM {table_name}
        WHERE {enroll_column} = %s
          AND {date_column} >= %s
          AND {date_column} <= %s
    """

    params = [
        UNKNOWN_DEVICE_ID,
        employee_map.enrollid,
        start_date,
        end_date,
    ]

    if (
        normalized_device_id
        == UNKNOWN_DEVICE_ID
    ):
        sql += f"""
          AND (
                {device_column} IS NULL
                OR TRIM(
                    CAST(
                        {device_column}
                        AS CHAR
                    )
                ) = ''
                OR TRIM(
                    CAST(
                        {device_column}
                        AS CHAR
                    )
                ) = %s
          )
        """

        params.append(
            UNKNOWN_DEVICE_ID
        )

    else:
        sql += f"""
          AND TRIM(
                CAST(
                    {device_column}
                    AS CHAR
                )
              ) = %s
        """

        params.append(
            normalized_device_id
        )

    sql += f"""
        ORDER BY
            {date_column},
            {time_column},
            {id_column}
    """

    with connection.cursor() as cursor:
        cursor.execute(
            sql,
            params,
        )

        raw_rows = cursor.fetchall()

    punches = []

    for raw_row in raw_rows:
        punch_date = raw_row[4]
        punch_time = raw_row[5]

        if isinstance(
            punch_date,
            datetime,
        ):
            punch_date = punch_date.date()

        if isinstance(
            punch_date,
            str,
        ):
            punch_date = parse_date_value(
                punch_date
            )

        if isinstance(
            punch_time,
            str,
        ):
            punch_time = parse_time_value(
                punch_time
            )

        if (
            not punch_date
            or not punch_time
        ):
            continue

        normalized_punch_device_id = (
            normalize_optional_device_id(
                raw_row[1]
            )
        )

        punches.append({
            "id": raw_row[0],
            "device_id": (
                None
                if normalized_punch_device_id
                == UNKNOWN_DEVICE_ID
                else normalized_punch_device_id
            ),
            "enrollid": raw_row[2],
            "name": str(
                raw_row[3]
                or ""
            ).strip(),
            "date": punch_date,
            "time": punch_time,
        })

    return punches


def time_in_window(
    value,
    start_time,
    end_time,
):
    """
    Return True when value is inside a time-of-day window.

    Also supports a window that itself crosses midnight.
    """
    if (
        not value
        or not start_time
        or not end_time
    ):
        return False

    if start_time <= end_time:
        return (
            start_time
            <= value
            <= end_time
        )

    return (
        value >= start_time
        or value <= end_time
    )


def get_salary_correction_snapshot(
    employee_map,
    attendance_date,
):
    """
    Build the exact day snapshot consumed by salary_list.html.

    Normal shift:
        first punch on attendance_date = login
        last different punch same day = logout

    Cross-midnight shift:
        first punch on attendance_date = login
        a next-day punch inside the Shift logout window = logout

    If there is no real Device ID, the API returns device_id=null.
    """
    user = employee_map.user

    employee_name = (
        employee_map.machine_name
        or user.get_full_name()
        or user.first_name
        or user.username
    )

    normalized_device_id = (
        normalize_optional_device_id(
            getattr(
                employee_map,
                "device_id",
                None,
            )
        )
    )

    response_device_id = (
        None
        if normalized_device_id
        == UNKNOWN_DEVICE_ID
        else normalized_device_id
    )

    try:
        shift = employee_map.get_effective_shift(
            attendance_date
        )
    except Exception:
        profile = getattr(
            user,
            "profile",
            None,
        )

        shift = (
            getattr(
                profile,
                "shift",
                None,
            )
            if profile
            else None
        )

    if (
        shift
        and not getattr(
            shift,
            "is_active",
            True,
        )
    ):
        shift = None

    crosses_midnight = bool(
        shift
        and getattr(
            shift,
            "crosses_midnight",
            False,
        )
    )

    raw_end_date = (
        attendance_date
        + timedelta(days=1)
        if crosses_midnight
        else attendance_date
    )

    punches = get_raw_attendance_punches(
        employee_map=employee_map,
        start_date=attendance_date,
        end_date=raw_end_date,
    )

    same_day_punches = [
        punch
        for punch in punches
        if punch["date"] == attendance_date
    ]

    same_day_punches.sort(
        key=lambda punch: (
            punch["time"],
            punch["id"] or 0,
        )
    )

    next_day = (
        attendance_date
        + timedelta(days=1)
    )

    next_day_punches = [
        punch
        for punch in punches
        if punch["date"] == next_day
    ]

    next_day_punches.sort(
        key=lambda punch: (
            punch["time"],
            punch["id"] or 0,
        )
    )

    login_time = (
        same_day_punches[0]["time"]
        if same_day_punches
        else None
    )

    logout_time = None
    logout_date = None

    if crosses_midnight:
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

        valid_next_day_punches = []

        if (
            logout_start
            and logout_end
        ):
            valid_next_day_punches = [
                punch
                for punch in next_day_punches
                if time_in_window(
                    punch["time"],
                    logout_start,
                    logout_end,
                )
            ]

        if valid_next_day_punches:
            logout_time = (
                valid_next_day_punches[-1][
                    "time"
                ]
            )

            logout_date = next_day

    elif len(
        same_day_punches
    ) > 1:
        candidate_logout = (
            same_day_punches[-1][
                "time"
            ]
        )

        if (
            login_time
            and candidate_logout
            and candidate_logout
            != login_time
        ):
            logout_time = (
                candidate_logout
            )

            logout_date = (
                attendance_date
            )

    is_complete = bool(
        login_time
        and logout_time
    )

    can_add_login = (
        not login_time
    )

    can_add_logout = (
        not logout_time
    )

    if is_complete:
        status = "Complete"

    elif (
        not login_time
        and logout_time
    ):
        status = "Missing Login"

    elif login_time:
        status = "Missing Logout"

    else:
        status = "No Punch"

    serialized_punches = []

    for punch in punches:
        serialized_punches.append({
            "id": punch["id"],
            "device_id": (
                punch["device_id"]
            ),
            "enrollid": (
                punch["enrollid"]
            ),
            "name": (
                punch["name"]
            ),
            "date": (
                punch["date"]
                .isoformat()
            ),
            "time": (
                punch["time"]
                .strftime(
                    "%H:%M:%S"
                )
            ),
        })

    return {
        "employee_id": user.id,
        "employee_name": employee_name,
        "enrollid": employee_map.enrollid,
        "device_id": response_device_id,
        "attendance_date": (
            attendance_date.isoformat()
        ),
        "attendance_date_display": (
            attendance_date.strftime(
                "%d %b %Y"
            )
        ),
        "shift_id": (
            shift.id
            if shift
            else None
        ),
        "shift_name": (
            shift.name
            if shift
            else "Not Assigned"
        ),
        "crosses_midnight": (
            crosses_midnight
        ),
        "login_time": (
            login_time.strftime(
                "%H:%M"
            )
            if login_time
            else ""
        ),
        "logout_time": (
            logout_time.strftime(
                "%H:%M"
            )
            if logout_time
            else ""
        ),
        "logout_date": (
            logout_date.isoformat()
            if logout_date
            else ""
        ),
        "status": status,
        "is_complete": is_complete,
        "can_add_login": (
            can_add_login
        ),
        "can_add_logout": (
            can_add_logout
        ),
        "punches": serialized_punches,
    }


def raw_attendance_punch_exists(
    employee_map,
    punch_date,
    punch_time,
):
    """
    Check an exact duplicate raw punch.

    For employees with a real Device ID:
        deviceid + enrollid + date + time

    For employees without a real Device ID:
        NULL/blank/UNKNOWN device rows + enrollid + date + time
    """
    punches = get_raw_attendance_punches(
        employee_map=employee_map,
        start_date=punch_date,
        end_date=punch_date,
    )

    return any(
        (
            punch["date"]
            == punch_date
            and punch["time"]
            == punch_time
        )
        for punch in punches
    )


def insert_raw_attendance_punch(
    employee_map,
    punch_date,
    punch_time,
):
    """
    Insert one raw punch safely.

    This intentionally does not use a Django ORM create call for
    the raw attendance row because deviceid is not exposed on the
    Attendance model.

    If a real Device ID is mapped, that Device ID is written.

    If the employee does not have a Device ID or is mapped as
    UNKNOWN_DEVICE, the physical attendance.deviceid value is
    written as SQL NULL.

    Existing raw punches are never deleted or overwritten.
    """
    normalized_device_id = (
        normalize_optional_device_id(
            getattr(
                employee_map,
                "device_id",
                None,
            )
        )
    )

    database_device_id = (
        get_database_device_id(
            normalized_device_id
        )
    )

    if raw_attendance_punch_exists(
        employee_map=employee_map,
        punch_date=punch_date,
        punch_time=punch_time,
    ):
        raise ValueError(
            (
                "That exact attendance punch already exists "
                "for this employee."
            )
        )

    user = employee_map.user

    employee_name = (
        employee_map.machine_name
        or user.get_full_name()
        or user.first_name
        or user.username
    )

    table_name = connection.ops.quote_name(
        get_attendance_table_name()
    )

    device_column = connection.ops.quote_name(
        "deviceid"
    )

    enroll_column = connection.ops.quote_name(
        "enrollid"
    )

    name_column = connection.ops.quote_name(
        "name"
    )

    date_column = connection.ops.quote_name(
        "date"
    )

    time_column = connection.ops.quote_name(
        "time"
    )

    with connection.cursor() as cursor:
        cursor.execute(
            f"""
                INSERT INTO {table_name}
                    (
                        {device_column},
                        {enroll_column},
                        {name_column},
                        {date_column},
                        {time_column}
                    )
                VALUES
                    (%s, %s, %s, %s, %s)
            """,
            [
                database_device_id,
                employee_map.enrollid,
                employee_name,
                punch_date,
                punch_time,
            ],
        )


@login_required
@permission_required_custom(
    "attendance.correct_attendance_from_salary_sheets"
)
def attendance_salary_correction(
    request,
):
    """
    Salary Sheets attendance-correction API.

    GET
    ---
    Inspect one employee/day and return the raw attendance snapshot.

    POST action=complete_day
    ------------------------
    Add only missing raw punch(es).

    Safety rules:
    - Authentication and attendance-correction permission required.
    - employee_id + enrollid must match AttendanceUserMap.
    - If a real Device ID is supplied, it must match the employee map.
    - Missing / UNKNOWN Device ID does NOT block attendance correction.
    - Missing Device ID is written as SQL NULL in attendance.deviceid.
    - Existing raw punches are never deleted or overwritten.
    - Exact duplicate punches are rejected.
    - deviceid is written with parameterized raw SQL, never through
      the unmanaged Attendance ORM model.
    - Cross-midnight logout is written to the next calendar date.
    - The response tells Salary Sheets to recalculate salary after
      a successful correction.
    """
    if request.method not in [
        "GET",
        "POST",
    ]:
        return attendance_correction_error(
            "Method not allowed.",
            status=405,
        )

    employee_map, mapping_error = (
        get_salary_correction_employee_map(
            request
        )
    )

    if mapping_error:
        return mapping_error

    attendance_date = parse_date_value(
        get_salary_correction_request_value(
            request,
            "attendance_date",
            "",
        )
    )

    if not attendance_date:
        return attendance_correction_error(
            "A valid attendance date is required.",
        )

    if attendance_date > timezone.localdate():
        return attendance_correction_error(
            (
                "Future attendance cannot be corrected "
                "from Salary Sheets."
            ),
        )

    if request.method == "GET":
        snapshot = (
            get_salary_correction_snapshot(
                employee_map=employee_map,
                attendance_date=attendance_date,
            )
        )

        return JsonResponse({
            "ok": True,
            "success": True,
            "message": (
                "Attendance information loaded."
            ),
            "attendance": snapshot,
            "salary_recalculate_required": False,
        })

    action = str(
        request.POST.get(
            "action",
            "",
        )
        or ""
    ).strip()

    if action != "complete_day":
        return attendance_correction_error(
            "Unsupported attendance correction action.",
        )

    submitted_login_time = parse_time_value(
        request.POST.get(
            "login_time",
            "",
        )
    )

    submitted_logout_time = parse_time_value(
        request.POST.get(
            "logout_time",
            "",
        )
    )

    inserted_punches = []

    try:
        with transaction.atomic():
            fresh_snapshot = (
                get_salary_correction_snapshot(
                    employee_map=employee_map,
                    attendance_date=attendance_date,
                )
            )

            if fresh_snapshot[
                "is_complete"
            ]:
                return attendance_correction_error(
                    (
                        "Attendance is already complete. "
                        "No raw punch was added."
                    ),
                    status=409,
                    attendance=(
                        fresh_snapshot
                    ),
                )

            needs_login = bool(
                fresh_snapshot[
                    "can_add_login"
                ]
            )

            needs_logout = bool(
                fresh_snapshot[
                    "can_add_logout"
                ]
            )

            if (
                needs_login
                and not submitted_login_time
            ):
                return attendance_correction_error(
                    "Login Time is required.",
                )

            if (
                needs_logout
                and not submitted_logout_time
            ):
                return attendance_correction_error(
                    "Logout Time is required.",
                )

            crosses_midnight = bool(
                fresh_snapshot[
                    "crosses_midnight"
                ]
            )

            if (
                needs_login
                and needs_logout
                and not crosses_midnight
                and submitted_login_time
                and submitted_logout_time
                and submitted_logout_time
                <= submitted_login_time
            ):
                return attendance_correction_error(
                    (
                        "Logout Time must be later than "
                        "Login Time for a same-day shift."
                    ),
                )

            if (
                needs_logout
                and crosses_midnight
            ):
                try:
                    shift = (
                        employee_map
                        .get_effective_shift(
                            attendance_date
                        )
                    )
                except Exception:
                    shift = None

                if not shift:
                    return attendance_correction_error(
                        (
                            "The employee has no effective Shift "
                            "for this date. A cross-midnight logout "
                            "cannot be inserted safely."
                        ),
                        status=409,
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

                if (
                    not logout_start
                    or not logout_end
                ):
                    return attendance_correction_error(
                        (
                            "The employee's Shift does not have "
                            "a valid logout window."
                        ),
                        status=409,
                    )

                if not time_in_window(
                    submitted_logout_time,
                    logout_start,
                    logout_end,
                ):
                    return attendance_correction_error(
                        (
                            "Logout Time is outside the Shift "
                            "logout window. Enter a valid logout "
                            "time for this Shift."
                        ),
                    )

            if needs_login:
                insert_raw_attendance_punch(
                    employee_map=employee_map,
                    punch_date=attendance_date,
                    punch_time=(
                        submitted_login_time
                    ),
                )

                inserted_punches.append({
                    "type": "login",
                    "date": (
                        attendance_date
                        .isoformat()
                    ),
                    "time": (
                        submitted_login_time
                        .strftime(
                            "%H:%M:%S"
                        )
                    ),
                    "device_id": (
                        get_database_device_id(
                            getattr(
                                employee_map,
                                "device_id",
                                None,
                            )
                        )
                    ),
                })

            if needs_logout:
                logout_date = (
                    attendance_date
                    + timedelta(days=1)
                    if crosses_midnight
                    else attendance_date
                )

                insert_raw_attendance_punch(
                    employee_map=employee_map,
                    punch_date=logout_date,
                    punch_time=(
                        submitted_logout_time
                    ),
                )

                inserted_punches.append({
                    "type": "logout",
                    "date": (
                        logout_date
                        .isoformat()
                    ),
                    "time": (
                        submitted_logout_time
                        .strftime(
                            "%H:%M:%S"
                        )
                    ),
                    "device_id": (
                        get_database_device_id(
                            getattr(
                                employee_map,
                                "device_id",
                                None,
                            )
                        )
                    ),
                })

            updated_snapshot = (
                get_salary_correction_snapshot(
                    employee_map=employee_map,
                    attendance_date=attendance_date,
                )
            )

            if not updated_snapshot[
                "is_complete"
            ]:
                raise ValueError(
                    (
                        "The raw punch was written but the "
                        "attendance day is still incomplete. "
                        "The transaction was rolled back."
                    )
                )

    except ValueError as exc:
        return attendance_correction_error(
            str(exc),
            status=409,
        )

    except Exception as exc:
        return attendance_correction_error(
            (
                "Attendance correction could not be saved. "
                f"{exc}"
            ),
            status=500,
        )

    return JsonResponse({
        "ok": True,
        "success": True,
        "message": (
            "Attendance was corrected successfully. "
            "Salary must now be recalculated from the "
            "latest attendance data."
        ),
        "attendance": updated_snapshot,
        "inserted_punches": inserted_punches,
        "salary_recalculate_required": True,
    })