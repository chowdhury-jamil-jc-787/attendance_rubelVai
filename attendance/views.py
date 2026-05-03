from datetime import datetime, timedelta, date
import calendar
import csv

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q, Min, Max, Count
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render, get_object_or_404
from django.utils import timezone

from openpyxl import Workbook

from accounts.models import AttendanceUserMap
from profiles.models import Profile
from shift_assignment.models import ShiftAssignment
from leave_management.models import LeaveApplicationDate

from .decorators import employee_required, admin_required
from .models import Attendance


# =========================
# Common Helper Functions
# =========================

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


def calculate_late_early(row_date, login_time, logout_date, logout_time, shift):
    late = "-"
    early_out = "-"

    if not shift:
        return late, early_out

    # Late:
    # If login time is after shift.login_end, employee is late.
    if login_time and getattr(shift, "login_end", None):
        login_dt = combine_dt(row_date, login_time)
        allowed_login_dt = combine_dt(row_date, shift.login_end)

        if login_dt and allowed_login_dt and login_dt > allowed_login_dt:
            diff_minutes = int((login_dt - allowed_login_dt).total_seconds() // 60)
            late = format_minutes(diff_minutes)

    # Early Out:
    # If logout time is before shift.logout_start, employee left early.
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


def get_factory_display(profile):
    if not profile:
        return "-"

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


def get_factory_category_display(profile):
    if not profile:
        return "-"

    factory_category = getattr(profile, "factory_category", None)

    if not factory_category:
        return "-"

    try:
        return profile.get_factory_category_display()
    except Exception:
        return str(factory_category).replace("_", " ").title()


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


def get_profile_factory_no_choices():
    if hasattr(Profile, "FACTORY_NO_CHOICES"):
        return Profile.FACTORY_NO_CHOICES

    return [
        ("1", "1"),
        ("2", "2"),
        ("3", "3"),
        ("4", "4"),
        ("5", "5"),
    ]


def get_month_date_range(year, month):
    first_day = date(year, month, 1)
    last_day_number = calendar.monthrange(year, month)[1]
    last_day = date(year, month, last_day_number)

    return first_day, last_day


# =========================
# Employee / Auth User Helpers
# =========================

def get_auth_employee_maps():
    """
    Only employees who have auth user account.
    Attendance without auth user will not show.
    """
    return (
        AttendanceUserMap.objects
        .select_related("user", "user__profile")
        .filter(user__isnull=False)
        .order_by("machine_name", "enrollid")
    )


def get_auth_employee_enrollids():
    return list(
        get_auth_employee_maps().values_list("enrollid", flat=True)
    )


def get_base_attendance_queryset():
    auth_enrollids = get_auth_employee_enrollids()
    return Attendance.objects.filter(enrollid__in=auth_enrollids)


def get_employee_options():
    options = []

    for employee_map in get_auth_employee_maps():
        user = employee_map.user
        profile = getattr(user, "profile", None)

        display_name = (
            user.get_full_name()
            or user.first_name
            or employee_map.machine_name
            or user.username
        )

        options.append({
            "enrollid": employee_map.enrollid,
            "name": display_name,
            "username": user.username,
            "machine_name": employee_map.machine_name or "",
            "factory_name": get_factory_display(profile),
            "shift_category": get_shift_category_display(profile),
        })

    return options


# =========================
# Attendance List Filter Logic
# =========================

def apply_filters(queryset, request):
    search = request.GET.get("search", "").strip()
    employee = request.GET.get("employee", "").strip()
    single_date = request.GET.get("date", "").strip()
    start_date = request.GET.get("start_date", "").strip()
    end_date = request.GET.get("end_date", "").strip()
    quick = request.GET.get("quick", "").strip()

    shift_category = request.GET.get("shift_category", "").strip()
    factory_category = request.GET.get("factory_category", "").strip()
    factory_no = request.GET.get("factory_no", "").strip()

    today = timezone.localdate()

    # Only attendance users who have auth user account.
    auth_enrollids = get_auth_employee_enrollids()
    queryset = queryset.filter(enrollid__in=auth_enrollids)

    if quick == "today":
        queryset = queryset.filter(date=today)

    elif quick == "this_month":
        queryset = queryset.filter(
            date__year=today.year,
            date__month=today.month
        )

    elif quick == "this_year":
        queryset = queryset.filter(date__year=today.year)

    if employee:
        queryset = queryset.filter(enrollid=employee)

    if search:
        search_query = Q(name__icontains=search)

        if search.isdigit():
            search_query |= Q(enrollid=int(search))

        matched_enrollids = (
            get_auth_employee_maps()
            .filter(
                Q(user__username__icontains=search) |
                Q(user__first_name__icontains=search) |
                Q(user__last_name__icontains=search) |
                Q(user__email__icontains=search) |
                Q(machine_name__icontains=search) |
                Q(enrollid__icontains=search) |
                Q(user__profile__mobile_no__icontains=search)
            )
            .values_list("enrollid", flat=True)
        )

        search_query |= Q(enrollid__in=matched_enrollids)
        queryset = queryset.filter(search_query)

    if shift_category:
        matched_enrollids = (
            get_auth_employee_maps()
            .filter(user__profile__shift_category=shift_category)
            .values_list("enrollid", flat=True)
        )
        queryset = queryset.filter(enrollid__in=matched_enrollids)

    if factory_category:
        matched_enrollids = (
            get_auth_employee_maps()
            .filter(user__profile__factory_category=factory_category)
            .values_list("enrollid", flat=True)
        )
        queryset = queryset.filter(enrollid__in=matched_enrollids)

    if factory_no:
        matched_enrollids = (
            get_auth_employee_maps()
            .filter(user__profile__factory_no=factory_no)
            .values_list("enrollid", flat=True)
        )
        queryset = queryset.filter(enrollid__in=matched_enrollids)

    if single_date:
        queryset = queryset.filter(date=single_date)
    else:
        if start_date:
            queryset = queryset.filter(date__gte=start_date)

        if end_date:
            queryset = queryset.filter(date__lte=end_date)

    filters = {
        "search": search,
        "employee": employee,
        "single_date": single_date,
        "start_date": start_date,
        "end_date": end_date,
        "quick": quick,
        "shift_category": shift_category,
        "factory_category": factory_category,
        "factory_no": factory_no,
    }

    return queryset, filters


# =========================
# Attendance Row Builder
# =========================

def build_grouped_rows(queryset):
    raw_grouped = list(
        queryset
        .values("enrollid", "name", "date")
        .annotate(
            login_time=Min("time"),
            logout_time=Max("time"),
            total_punches=Count("id")
        )
        .order_by("date", "name", "enrollid")
    )

    if not raw_grouped:
        return []

    grouped = []

    for row in raw_grouped:
        try:
            row["enrollid"] = int(row["enrollid"])
        except (TypeError, ValueError):
            continue

        grouped.append(row)

    if not grouped:
        return []

    enrollids = {row["enrollid"] for row in grouped}
    work_dates = {row["date"] for row in grouped}

    attendance_maps = (
        AttendanceUserMap.objects
        .filter(
            enrollid__in=enrollids,
            user__isnull=False,
        )
        .select_related("user", "user__profile")
    )

    enrollid_to_map = {
        obj.enrollid: obj
        for obj in attendance_maps
    }

    assignments = (
        ShiftAssignment.objects
        .select_related("employee", "shift")
        .filter(
            employee__enrollid__in=enrollids,
            shift_date__in=work_dates,
            is_active=True
        )
    )

    assignment_by_key = {
        (obj.employee.enrollid, obj.shift_date): obj
        for obj in assignments
    }

    grouped_by_key = {
        (row["enrollid"], row["date"]): row
        for row in grouped
    }

    rows = []
    skip_keys = set()

    for row in grouped:
        enrollid = row["enrollid"]
        row_date = row["date"]
        row_key = (enrollid, row_date)

        if row_key in skip_keys:
            continue

        employee_map = enrollid_to_map.get(enrollid)

        # Do not show attendance if auth user does not exist.
        if not employee_map:
            continue

        user = employee_map.user
        profile = getattr(user, "profile", None)

        login_time = row["login_time"]
        same_day_last_punch = row["logout_time"]
        total_punches = row["total_punches"]

        assignment = assignment_by_key.get((enrollid, row_date))
        shift = assignment.shift if assignment else None

        shift_name = shift.name if shift else "Not Assigned"

        actual_logout_time = None
        actual_logout_date = None
        duration = "-"

        if not shift:
            if total_punches > 1 and same_day_last_punch:
                actual_logout_time = same_day_last_punch
                actual_logout_date = row_date
                duration = format_duration(login_time, same_day_last_punch)

        else:
            login_dt = combine_dt(row_date, login_time)

            if shift.crosses_midnight:
                next_day = row_date + timedelta(days=1)
                next_day_row = grouped_by_key.get((enrollid, next_day))

                if next_day_row:
                    candidate_logout_time = next_day_row["logout_time"]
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
                        skip_keys.add((enrollid, next_day))

            else:
                if total_punches > 1 and same_day_last_punch:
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

        row["employee_map"] = employee_map
        row["user"] = user
        row["profile"] = profile

        row["display_name"] = (
            user.get_full_name()
            or user.first_name
            or employee_map.machine_name
            or row["name"]
        )

        row["username"] = user.username
        row["machine_name"] = employee_map.machine_name or row["name"]

        row["shift_name"] = shift_name

        row["shift_category"] = ""
        row["shift_category_display"] = "-"
        row["factory_category"] = ""
        row["factory_category_display"] = "-"
        row["factory_no"] = "-"
        row["factory_display"] = "-"

        if profile:
            row["shift_category"] = profile.shift_category or ""
            row["shift_category_display"] = get_shift_category_display(profile)

            row["factory_category"] = profile.factory_category or ""
            row["factory_category_display"] = get_factory_category_display(profile)

            row["factory_no"] = profile.factory_no or "-"
            row["factory_display"] = get_factory_display(profile)

        row["duration"] = duration
        row["logout_time"] = actual_logout_time
        row["logout_date"] = actual_logout_date
        row["late"] = late
        row["early_out"] = early_out

        rows.append(row)

    rows.sort(key=lambda x: (x["date"], x["display_name"]), reverse=True)

    return rows


def serialize_attendance_row(row):
    return {
        "enrollid": row["enrollid"],
        "name": row.get("display_name", row.get("name", "")),
        "username": row.get("username", ""),
        "machine_name": row.get("machine_name", ""),
        "date": row["date"].strftime("%Y-%m-%d"),
        "date_display": row["date"].strftime("%d %b %Y"),
        "shift_name": row.get("shift_name", "-"),
        "shift_category": row.get("shift_category_display", "-"),
        "factory_name": row.get("factory_category_display", "-"),
        "factory_no": row.get("factory_no", "-"),
        "factory_display": row.get("factory_display", "-"),
        "login_time": row["login_time"].strftime("%I:%M %p") if row.get("login_time") else "-",
        "logout_time": row["logout_time"].strftime("%I:%M %p") if row.get("logout_time") else "-",
        "logout_date": row["logout_date"].strftime("%d %b %Y") if row.get("logout_date") else "",
        "duration": row.get("duration", "-"),
        "late": row.get("late", "-"),
        "early_out": row.get("early_out", "-"),
    }


def calculate_summary_cards(filtered_rows):
    today = timezone.localdate()

    today_queryset = get_base_attendance_queryset().filter(date=today)

    this_month_queryset = get_base_attendance_queryset().filter(
        date__year=today.year,
        date__month=today.month
    )

    this_year_queryset = get_base_attendance_queryset().filter(
        date__year=today.year
    )

    today_rows = build_grouped_rows(today_queryset)
    month_rows = build_grouped_rows(this_month_queryset)
    year_rows = build_grouped_rows(this_year_queryset)

    return {
        "total_records": len(filtered_rows),
        "total_employees": len({row["enrollid"] for row in filtered_rows}),
        "today_total": len(today_rows),
        "month_total": len(month_rows),
        "year_total": len(year_rows),
        "auth_employee_total": get_auth_employee_maps().count(),
    }


# =========================
# Attendance List
# =========================

@login_required
@employee_required
def attendance_list(request):
    per_page = request.GET.get("per_page", "20")

    queryset = Attendance.objects.all()
    queryset, filters = apply_filters(queryset, request)
    rows = build_grouped_rows(queryset)

    try:
        per_page = int(per_page)
    except ValueError:
        per_page = 20

    if per_page not in [10, 20, 50, 100]:
        per_page = 20

    paginator = Paginator(rows, per_page)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    summary = calculate_summary_cards(rows)

    context = {
        "page_obj": page_obj,
        "per_page": per_page,

        "search": filters["search"],
        "employee": filters["employee"],
        "single_date": filters["single_date"],
        "start_date": filters["start_date"],
        "end_date": filters["end_date"],
        "quick": filters["quick"],
        "shift_category": filters["shift_category"],
        "factory_category": filters["factory_category"],
        "factory_no": filters["factory_no"],

        "employee_options": get_employee_options(),
        "shift_category_choices": Profile.SHIFT_CATEGORY_CHOICES,
        "factory_category_choices": Profile.FACTORY_CATEGORY_CHOICES,
        "factory_no_choices": get_profile_factory_no_choices(),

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

            "total_records": summary["total_records"],
            "total_employees": summary["total_employees"],
            "today_total": summary["today_total"],
            "month_total": summary["month_total"],
            "year_total": summary["year_total"],
            "auth_employee_total": summary["auth_employee_total"],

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

def get_export_rows(request):
    queryset = Attendance.objects.all()
    queryset, _ = apply_filters(queryset, request)
    return build_grouped_rows(queryset)


@login_required
@admin_required
def attendance_export_csv(request):
    rows = get_export_rows(request)

    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="attendance_report.csv"'

    writer = csv.writer(response)

    writer.writerow([
        "Enroll ID",
        "Name",
        "Username",
        "Machine Name",
        "Date",
        "Shift",
        "Shift Category",
        "Factory Name",
        "Factory No",
        "Login Time",
        "Logout Date",
        "Logout Time",
        "Duration",
        "Late",
        "Early Out",
    ])

    for row in rows:
        writer.writerow([
            row["enrollid"],
            row.get("display_name", ""),
            row.get("username", ""),
            row.get("machine_name", ""),
            row["date"],
            row.get("shift_name", ""),
            row.get("shift_category_display", ""),
            row.get("factory_category_display", ""),
            row.get("factory_no", ""),
            row["login_time"],
            row.get("logout_date", "") if row.get("logout_time") else "",
            row.get("logout_time", "") if row.get("logout_time") else "",
            row.get("duration", "-"),
            row.get("late", "-"),
            row.get("early_out", "-"),
        ])

    return response


@login_required
@admin_required
def attendance_export_excel(request):
    rows = get_export_rows(request)

    wb = Workbook()
    ws = wb.active
    ws.title = "Attendance"

    headers = [
        "Enroll ID",
        "Name",
        "Username",
        "Machine Name",
        "Date",
        "Shift",
        "Shift Category",
        "Factory Name",
        "Factory No",
        "Login Time",
        "Logout Date",
        "Logout Time",
        "Duration",
        "Late",
        "Early Out",
    ]

    ws.append(headers)

    for row in rows:
        ws.append([
            row["enrollid"],
            row.get("display_name", ""),
            row.get("username", ""),
            row.get("machine_name", ""),
            str(row["date"]),
            row.get("shift_name", ""),
            row.get("shift_category_display", ""),
            row.get("factory_category_display", ""),
            row.get("factory_no", ""),
            str(row["login_time"]) if row.get("login_time") else "",
            str(row.get("logout_date")) if row.get("logout_date") else "",
            str(row.get("logout_time")) if row.get("logout_time") else "",
            row.get("duration", "-"),
            row.get("late", "-"),
            row.get("early_out", "-"),
        ])

    for column_cells in ws.columns:
        max_length = 0
        column_letter = column_cells[0].column_letter

        for cell in column_cells:
            value = str(cell.value) if cell.value is not None else ""
            max_length = max(max_length, len(value))

        ws.column_dimensions[column_letter].width = min(max_length + 3, 35)

    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    response["Content-Disposition"] = 'attachment; filename="attendance_report.xlsx"'

    wb.save(response)

    return response


# =========================
# Employee Detail Dashboard Helpers
# =========================

def build_employee_calendar_rows(employee_map, start_date, end_date, attendance_rows):
    user = employee_map.user
    today = timezone.localdate()

    attendance_by_date = {
        row["date"]: row
        for row in attendance_rows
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

        is_present = attendance_row is not None
        is_leave = current_day in leave_dates
        is_future = current_day > today

        if is_present:
            row_status = "Present"
        elif is_leave:
            row_status = "Leave"
        elif is_future:
            row_status = "Upcoming"
        else:
            row_status = "Absent"

        if attendance_row:
            row = attendance_row.copy()

            if shift and not row.get("shift_name"):
                row["shift_name"] = shift.name

        else:
            profile = getattr(user, "profile", None)

            row = {
                "enrollid": employee_map.enrollid,
                "date": current_day,
                "display_name": (
                    user.get_full_name()
                    or user.first_name
                    or employee_map.machine_name
                    or user.username
                ),
                "username": user.username,
                "machine_name": employee_map.machine_name or "",
                "login_time": None,
                "logout_time": None,
                "logout_date": None,
                "duration": "-",
                "late": "-",
                "early_out": "-",
                "shift_name": shift.name if shift else "Not Assigned",
                "shift_category_display": get_shift_category_display(profile),
                "factory_category_display": get_factory_category_display(profile),
                "factory_no": profile.factory_no if profile and profile.factory_no else "-",
                "factory_display": get_factory_display(profile),
            }

        row["day_name"] = current_day.strftime("%A")
        row["dashboard_status"] = row_status
        row["is_present_day"] = is_present
        row["is_leave_day"] = is_leave
        row["is_absent_day"] = row_status == "Absent"
        row["is_future_day"] = is_future

        rows.append(row)

        current_day += timedelta(days=1)

    return rows


def calculate_employee_detail_summary(calendar_rows):
    present_rows = [
        row for row in calendar_rows
        if row.get("is_present_day")
    ]

    late_rows = [
        row for row in calendar_rows
        if row.get("late") and row.get("late") != "-"
    ]

    early_rows = [
        row for row in calendar_rows
        if row.get("early_out") and row.get("early_out") != "-"
    ]

    leave_rows = [
        row for row in calendar_rows
        if row.get("is_leave_day")
    ]

    absent_rows = [
        row for row in calendar_rows
        if row.get("is_absent_day")
    ]

    working_rows = [
        row for row in calendar_rows
        if not row.get("is_future_day")
    ]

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
        "come_days": len(present_rows),
        "present_days": len(present_rows),
        "late_days": len(late_rows),
        "early_out_days": len(early_rows),
        "leave_days": len(leave_rows),
        "absent_days": len(absent_rows),
        "total_duration": format_minutes(total_duration_minutes),
    }


def serialize_employee_detail_row(row):
    return {
        "enrollid": row["enrollid"],
        "date": row["date"].strftime("%Y-%m-%d"),
        "date_display": row["date"].strftime("%d %b %Y"),
        "day_name": row.get("day_name", ""),
        "shift_name": row.get("shift_name", "-"),
        "shift_category": row.get("shift_category_display", "-"),
        "factory_name": row.get("factory_category_display", "-"),
        "factory_no": row.get("factory_no", "-"),
        "login_time": row["login_time"].strftime("%I:%M %p") if row.get("login_time") else "-",
        "logout_time": row["logout_time"].strftime("%I:%M %p") if row.get("logout_time") else "-",
        "logout_date": row["logout_date"].strftime("%d %b %Y") if row.get("logout_date") else "",
        "duration": row.get("duration", "-"),
        "late": row.get("late", "-"),
        "early_out": row.get("early_out", "-"),
        "dashboard_status": row.get("dashboard_status", "-"),
        "is_present_day": row.get("is_present_day", False),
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
    employee_map = get_object_or_404(
        AttendanceUserMap.objects.select_related("user", "user__profile"),
        enrollid=enrollid,
        user__isnull=False
    )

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

    attendance_queryset = Attendance.objects.filter(
        enrollid=employee_map.enrollid,
        date__gte=range_start,
        date__lte=range_end
    )

    attendance_rows = build_grouped_rows(attendance_queryset)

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
        user.get_full_name()
        or user.first_name
        or employee_map.machine_name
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

        "factory_name": get_factory_category_display(profile),
        "factory_no": profile.factory_no if profile and profile.factory_no else "-",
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