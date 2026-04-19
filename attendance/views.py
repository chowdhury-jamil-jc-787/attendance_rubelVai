from datetime import datetime, timedelta
import csv

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q, Min, Max, Count
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone

from openpyxl import Workbook

from accounts.models import AttendanceUserMap
from shift_assignment.models import ShiftAssignment
from .models import Attendance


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


def get_shift_window_text(shift):
    if not shift:
        return "No Shift Assigned"

    login_text = f"{shift.login_start.strftime('%I:%M %p')} - {shift.login_end.strftime('%I:%M %p')}"
    logout_text = f"{shift.logout_start.strftime('%I:%M %p')} - {shift.logout_end.strftime('%I:%M %p')}"
    suffix = " (Next Day Logout)" if shift.crosses_midnight else ""
    return f"IN: {login_text} | OUT: {logout_text}{suffix}"


def apply_filters(queryset, request):
    search = request.GET.get('search', '').strip()
    single_date = request.GET.get('date', '').strip()
    start_date = request.GET.get('start_date', '').strip()
    end_date = request.GET.get('end_date', '').strip()
    quick = request.GET.get('quick', '').strip()

    today = timezone.localdate()

    if quick == 'today':
        queryset = queryset.filter(date=today)
    elif quick == 'this_month':
        queryset = queryset.filter(date__year=today.year, date__month=today.month)

    if search:
        query = Q(name__icontains=search)
        if search.isdigit():
            query |= Q(enrollid=search)
        queryset = queryset.filter(query)

    if single_date:
        queryset = queryset.filter(date=single_date)
    else:
        if start_date:
            queryset = queryset.filter(date__gte=start_date)
        if end_date:
            queryset = queryset.filter(date__lte=end_date)

    return queryset, search, single_date, start_date, end_date, quick


def build_grouped_rows(queryset):
    raw_grouped = list(
        queryset
        .values('enrollid', 'name', 'date')
        .annotate(
            login_time=Min('time'),
            logout_time=Max('time'),
            total_punches=Count('id')
        )
        .order_by('date', 'name', 'enrollid')
    )

    if not raw_grouped:
        return []

    grouped = []
    for row in raw_grouped:
        try:
            row['enrollid'] = int(row['enrollid'])
        except (TypeError, ValueError):
            continue
        grouped.append(row)

    if not grouped:
        return []

    enrollids = {row['enrollid'] for row in grouped}
    work_dates = {row['date'] for row in grouped}

    attendance_maps = AttendanceUserMap.objects.filter(
        enrollid__in=enrollids
    ).select_related('user')
    enrollid_to_map = {obj.enrollid: obj for obj in attendance_maps}

    assignments = ShiftAssignment.objects.select_related('employee', 'shift').filter(
        employee__enrollid__in=enrollids,
        shift_date__in=work_dates,
        is_active=True
    )

    assignment_by_key = {
        (obj.employee.enrollid, obj.shift_date): obj
        for obj in assignments
    }

    grouped_by_key = {
        (row['enrollid'], row['date']): row
        for row in grouped
    }

    rows = []
    skip_keys = set()

    for row in grouped:
        enrollid = row['enrollid']
        row_date = row['date']
        row_key = (enrollid, row_date)

        if row_key in skip_keys:
            continue

        login_time = row['login_time']
        same_day_last_punch = row['logout_time']
        total_punches = row['total_punches']

        employee_map = enrollid_to_map.get(enrollid)
        assignment = assignment_by_key.get((enrollid, row_date))
        shift = assignment.shift if assignment else None

        shift_name = shift.name if shift else "Not Assigned"
        shift_window = get_shift_window_text(shift)

        actual_logout_time = None
        actual_logout_date = None
        duration = "-"
        is_late = False
        is_early = False

        if not shift:
            status = "No Shift Assigned"

            if total_punches > 1:
                actual_logout_time = same_day_last_punch
                actual_logout_date = row_date
                duration = format_duration(login_time, same_day_last_punch)
            else:
                actual_logout_time = None
                actual_logout_date = None
                duration = "-"

        else:
            login_dt = combine_dt(row_date, login_time)
            is_late = bool(login_time and login_time > shift.login_end)

            if shift.crosses_midnight:
                next_day = row_date + timedelta(days=1)
                next_day_row = grouped_by_key.get((enrollid, next_day))

                if next_day_row:
                    candidate_logout_time = next_day_row['logout_time']
                    candidate_logout_dt = combine_dt(next_day, candidate_logout_time)

                    shift_logout_start_dt = combine_dt(next_day, shift.logout_start)
                    shift_logout_end_dt = combine_dt(next_day, shift.logout_end)

                    if candidate_logout_dt and shift_logout_start_dt <= candidate_logout_dt <= shift_logout_end_dt:
                        actual_logout_time = candidate_logout_time
                        actual_logout_date = next_day
                        duration = format_duration_by_datetime(login_dt, candidate_logout_dt)
                        status = "Complete"
                        is_early = bool(candidate_logout_time < shift.logout_start)

                        skip_keys.add((enrollid, next_day))
                    else:
                        status = "Missing / Wrong Logout"
                        actual_logout_time = None
                        actual_logout_date = None
                        duration = "-"
                        is_early = False
                else:
                    status = "Missing Logout"
                    actual_logout_time = None
                    actual_logout_date = None
                    duration = "-"
                    is_early = False

            else:
                if total_punches > 1 and same_day_last_punch:
                    actual_logout_time = same_day_last_punch
                    actual_logout_date = row_date
                    duration = format_duration(login_time, same_day_last_punch)
                    status = "Complete"
                    is_early = bool(same_day_last_punch < shift.logout_start)
                else:
                    actual_logout_time = None
                    actual_logout_date = None
                    duration = "-"
                    status = "Single Punch"
                    is_early = False

        row['employee_map'] = employee_map
        row['shift_name'] = shift_name
        row['shift_window'] = shift_window
        row['status'] = status
        row['duration'] = duration
        row['is_late'] = is_late
        row['is_early'] = is_early
        row['logout_time'] = actual_logout_time
        row['logout_date'] = actual_logout_date

        rows.append(row)

    rows.sort(key=lambda x: (x['date'], x['name']), reverse=True)
    return rows


@login_required
def attendance_list(request):
    per_page = request.GET.get('per_page', '20')
    queryset = Attendance.objects.all()

    queryset, search, single_date, start_date, end_date, quick = apply_filters(queryset, request)
    rows = build_grouped_rows(queryset)

    total_records = len(rows)

    today = timezone.localdate()
    if quick == 'today' and not single_date and not start_date and not end_date:
        today_rows = rows
        today_qs = queryset
    else:
        today_qs = Attendance.objects.filter(date=today)
        today_rows = build_grouped_rows(today_qs)

    today_total = len(today_rows)
    today_unique_employees = today_qs.values('enrollid').distinct().count()
    single_punch_count = sum(
        1 for row in today_rows
        if row['status'] in ['Single Punch', 'Missing Logout', 'Missing / Wrong Logout']
    )
    late_count = sum(1 for row in today_rows if row['is_late'])
    early_count = sum(1 for row in today_rows if row['is_early'])

    try:
        per_page = int(per_page)
    except ValueError:
        per_page = 20

    if per_page not in [10, 20, 50, 100]:
        per_page = 20

    paginator = Paginator(rows, per_page)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    context = {
        'page_obj': page_obj,
        'search': search,
        'single_date': single_date,
        'start_date': start_date,
        'end_date': end_date,
        'quick': quick,
        'per_page': per_page,
        'total_records': total_records,
        'today_total': today_total,
        'today_unique_employees': today_unique_employees,
        'single_punch_count': single_punch_count,
        'late_count': late_count,
        'early_count': early_count,
    }
    return render(request, 'backend/attendance_list.html', context)


@login_required
def attendance_export_csv(request):
    queryset = Attendance.objects.all()
    queryset, *_ = apply_filters(queryset, request)
    rows = build_grouped_rows(queryset)

    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="attendance_report.csv"'

    writer = csv.writer(response)
    writer.writerow([
        'Enroll ID', 'Name', 'Shift', 'Shift Window', 'Date',
        'Login Time', 'Logout Date', 'Logout Time',
        'Duration', 'Total Punches', 'Status', 'Late', 'Early Logout'
    ])

    for row in rows:
        writer.writerow([
            row['enrollid'],
            row['name'],
            row.get('shift_name', ''),
            row.get('shift_window', ''),
            row['date'],
            row['login_time'],
            row.get('logout_date', '') if row.get('logout_time') else '',
            row.get('logout_time', '') if row.get('logout_time') else '',
            row['duration'],
            row['total_punches'],
            row['status'],
            'Yes' if row['is_late'] else 'No',
            'Yes' if row['is_early'] else 'No',
        ])

    return response


@login_required
def attendance_export_excel(request):
    queryset = Attendance.objects.all()
    queryset, *_ = apply_filters(queryset, request)
    rows = build_grouped_rows(queryset)

    wb = Workbook()
    ws = wb.active
    ws.title = "Attendance"

    headers = [
        'Enroll ID', 'Name', 'Shift', 'Shift Window', 'Date',
        'Login Time', 'Logout Date', 'Logout Time',
        'Duration', 'Total Punches', 'Status', 'Late', 'Early Logout'
    ]
    ws.append(headers)

    for row in rows:
        ws.append([
            row['enrollid'],
            row['name'],
            row.get('shift_name', ''),
            row.get('shift_window', ''),
            str(row['date']),
            str(row['login_time']) if row['login_time'] else '',
            str(row.get('logout_date')) if row.get('logout_date') else '',
            str(row.get('logout_time')) if row.get('logout_time') else '',
            row['duration'],
            row['total_punches'],
            row['status'],
            'Yes' if row['is_late'] else 'No',
            'Yes' if row['is_early'] else 'No',
        ])

    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = 'attachment; filename="attendance_report.xlsx"'
    wb.save(response)
    return response


@login_required
def employee_attendance_detail(request, enrollid):
    queryset = Attendance.objects.filter(enrollid=str(enrollid))
    queryset, search, single_date, start_date, end_date, quick = apply_filters(queryset, request)
    rows = build_grouped_rows(queryset)

    employee_name = rows[0]['name'] if rows else 'Unknown'

    monthly_summary = (
        queryset
        .values('date__year', 'date__month')
        .annotate(
            days=Count('date', distinct=True),
            first_login=Min('time'),
            last_logout=Max('time')
        )
        .order_by('-date__year', '-date__month')
    )

    paginator = Paginator(rows, 20)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    context = {
        'page_obj': page_obj,
        'employee_name': employee_name,
        'enrollid': enrollid,
        'monthly_summary': monthly_summary,
        'search': search,
        'single_date': single_date,
        'start_date': start_date,
        'end_date': end_date,
        'quick': quick,
    }
    return render(request, 'backend/employee_attendance_detail.html', context)