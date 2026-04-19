from datetime import datetime, time
import csv

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q, Min, Max, Count
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone

from openpyxl import Workbook

from .models import Attendance


LATE_AFTER = time(9, 30)      # 09:30 AM
EARLY_BEFORE = time(18, 0)    # 06:00 PM


def format_duration(start_time, end_time):
    if not start_time or not end_time:
        return "-"

    start_dt = datetime.combine(datetime.today(), start_time)
    end_dt = datetime.combine(datetime.today(), end_time)
    diff = end_dt - start_dt
    total_seconds = int(diff.total_seconds())

    if total_seconds < 0:
        return "-"

    hours = total_seconds // 3600
    minutes = (total_seconds % 3600) // 60
    return f"{hours:02d}h {minutes:02d}m"


def apply_filters(queryset, request):
    search = request.GET.get('search', '').strip()
    single_date = request.GET.get('date', '').strip()
    start_date = request.GET.get('start_date', '').strip()
    end_date = request.GET.get('end_date', '').strip()
    quick = request.GET.get('quick', '').strip()

    today = timezone.localdate()

    # quick filters
    if quick == 'today':
        queryset = queryset.filter(date=today)
    elif quick == 'this_month':
        queryset = queryset.filter(date__year=today.year, date__month=today.month)

    # search
    if search:
        query = Q(name__icontains=search)
        if search.isdigit():
            query |= Q(enrollid=int(search))
        queryset = queryset.filter(query)

    # single date vs range
    if single_date:
        queryset = queryset.filter(date=single_date)
    else:
        if start_date:
            queryset = queryset.filter(date__gte=start_date)
        if end_date:
            queryset = queryset.filter(date__lte=end_date)

    return queryset, search, single_date, start_date, end_date, quick


def build_grouped_rows(queryset):
    grouped = (
        queryset
        .values('enrollid', 'name', 'date')
        .annotate(
            login_time=Min('time'),
            logout_time=Max('time'),
            total_punches=Count('id')
        )
        .order_by('-date', 'name')
    )

    rows = []
    for row in grouped:
        login_time = row['login_time']
        logout_time = row['logout_time']
        total_punches = row['total_punches']

        status = "Complete" if total_punches > 1 else "Single Punch"
        duration = format_duration(login_time, logout_time) if total_punches > 1 else "-"

        is_late = bool(login_time and login_time > LATE_AFTER)
        is_early = bool(total_punches > 1 and logout_time and logout_time < EARLY_BEFORE)

        row['status'] = status
        row['duration'] = duration
        row['is_late'] = is_late
        row['is_early'] = is_early
        rows.append(row)

    return rows


@login_required
def attendance_list(request):
    per_page = request.GET.get('per_page', '20')
    queryset = Attendance.objects.all()

    queryset, search, single_date, start_date, end_date, quick = apply_filters(queryset, request)
    rows = build_grouped_rows(queryset)

    # summary
    total_records = len(rows)

    today = timezone.localdate()
    today_qs = Attendance.objects.filter(date=today)
    today_rows = build_grouped_rows(today_qs)

    today_total = len(today_rows)
    today_unique_employees = today_qs.values('enrollid').distinct().count()
    single_punch_count = sum(1 for row in today_rows if row['status'] == 'Single Punch')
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
        'Enroll ID', 'Name', 'Date', 'Login Time', 'Logout Time',
        'Duration', 'Total Punches', 'Status', 'Late', 'Early Logout'
    ])

    for row in rows:
        writer.writerow([
            row['enrollid'],
            row['name'],
            row['date'],
            row['login_time'],
            row['logout_time'] if row['status'] == 'Complete' else '',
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
        'Enroll ID', 'Name', 'Date', 'Login Time', 'Logout Time',
        'Duration', 'Total Punches', 'Status', 'Late', 'Early Logout'
    ]
    ws.append(headers)

    for row in rows:
        ws.append([
            row['enrollid'],
            row['name'],
            str(row['date']),
            str(row['login_time']) if row['login_time'] else '',
            str(row['logout_time']) if row['status'] == 'Complete' else '',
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
    queryset = Attendance.objects.filter(enrollid=enrollid)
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