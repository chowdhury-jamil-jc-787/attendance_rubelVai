from datetime import datetime, timedelta

from django.db.models import Min, Max

from attendance.models import Attendance
from accounts.models import AttendanceUserMap
from shifts.models import Shift

from .models import ShiftAssignment, ShiftAssignmentSuggestion


def combine_dt(date_value, time_value):
    return datetime.combine(date_value, time_value)


def get_shift_windows(shift, shift_date):
    login_start_dt = combine_dt(shift_date, shift.login_start)
    login_end_dt = combine_dt(shift_date, shift.login_end)

    logout_date = shift_date + timedelta(days=1) if shift.crosses_midnight else shift_date
    logout_start_dt = combine_dt(logout_date, shift.logout_start)
    logout_end_dt = combine_dt(logout_date, shift.logout_end)

    return {
        'login_start': login_start_dt,
        'login_end': login_end_dt,
        'logout_start': logout_start_dt,
        'logout_end': logout_end_dt,
        'logout_date': logout_date,
    }


def get_confidence_from_score(score):
    if score >= 90:
        return 'high'

    if score >= 60:
        return 'medium'

    if score >= 40:
        return 'low'

    return None


def get_regular_active_shifts():
    """
    Only active regular shifts.

    Supports either:
    - Shift.category
    - Shift.shift_category

    If your Shift model field name is different, update this function.
    """
    shift_fields = {field.name for field in Shift._meta.get_fields()}

    shifts = Shift.objects.filter(is_active=True)

    if 'category' in shift_fields:
        shifts = shifts.filter(category='regular')
    elif 'shift_category' in shift_fields:
        shifts = shifts.filter(shift_category='regular')

    return list(shifts.order_by('login_start', 'name'))


def get_regular_employees_without_any_shift():
    """
    Only employees who:
    1. have auth_user account
    2. have profile.shift_category = regular
    3. do not have any final shift assignment
    """
    assigned_employee_ids = (
        ShiftAssignment.objects
        .values_list('employee_id', flat=True)
        .distinct()
    )

    employees = (
        AttendanceUserMap.objects
        .select_related('user', 'user__profile')
        .filter(user__isnull=False)
        .filter(user__profile__shift_category='regular')
        .exclude(id__in=assigned_employee_ids)
        .order_by('enrollid')
    )

    return list(employees)


def evaluate_shift_match(
    shift,
    shift_date,
    first_punch_time,
    last_punch_time,
    attendance_day_map
):
    """
    Match one attendance day with one shift.
    No database query here, so it is fast.
    """
    windows = get_shift_windows(shift, shift_date)

    first_punch_dt = combine_dt(shift_date, first_punch_time)

    score = 0
    notes = []

    login_match = windows['login_start'] <= first_punch_dt <= windows['login_end']

    if login_match:
        score += 50
        notes.append('Login matched.')
    else:
        notes.append('Login did not match.')

    detected_last_punch_date = shift_date
    detected_last_punch_time = last_punch_time

    if not shift.crosses_midnight:
        last_punch_dt = combine_dt(shift_date, last_punch_time)

        if windows['logout_start'] <= last_punch_dt <= windows['logout_end']:
            score += 50
            notes.append('Logout matched.')
        else:
            notes.append('Logout did not match.')

        if first_punch_time == last_punch_time:
            score -= 15
            notes.append('Only one same-day punch detected.')

    else:
        next_day = shift_date + timedelta(days=1)
        next_day_summary = attendance_day_map.get(next_day)

        if next_day_summary:
            next_day_last_time = next_day_summary['last_time']
            next_day_last_dt = combine_dt(next_day, next_day_last_time)

            if windows['logout_start'] <= next_day_last_dt <= windows['logout_end']:
                detected_last_punch_date = next_day
                detected_last_punch_time = next_day_last_time
                score += 70
                notes.append('Cross-midnight logout matched.')
            else:
                notes.append('Next-day logout found but outside logout window.')
        else:
            score -= 10
            notes.append('No next-day logout punch found.')

    confidence = get_confidence_from_score(score)

    return {
        'score': score,
        'confidence': confidence,
        'note': ' | '.join(notes),
        'last_punch_date': detected_last_punch_date,
        'last_punch_time': detected_last_punch_time,
    }


def get_best_shift_match(
    regular_shifts,
    shift_date,
    first_punch_time,
    last_punch_time,
    attendance_day_map
):
    best_shift = None
    best_result = None

    for shift in regular_shifts:
        result = evaluate_shift_match(
            shift=shift,
            shift_date=shift_date,
            first_punch_time=first_punch_time,
            last_punch_time=last_punch_time,
            attendance_day_map=attendance_day_map
        )

        if result['confidence'] is None:
            continue

        if best_result is None or result['score'] > best_result['score']:
            best_shift = shift
            best_result = result

    return best_shift, best_result


def sync_shift_assignment_suggestions():
    """
    Optimized sync rules:

    1. Only employees whose Profile.shift_category = regular.
    2. Only employees who have user account.
    3. Only employees who do not have any final ShiftAssignment.
    4. Only regular active shifts are used.
    5. Attendance data is loaded in one grouped query.
    6. Suggestions are created using bulk_create.
    """

    regular_shifts = get_regular_active_shifts()

    if not regular_shifts:
        return {
            'created': 0,
            'skipped': 0,
            'eligible_employees': 0,
            'message': 'No active regular shifts found.'
        }

    employees = get_regular_employees_without_any_shift()

    if not employees:
        return {
            'created': 0,
            'skipped': 0,
            'eligible_employees': 0,
            'message': 'No regular employees found without shift assignment.'
        }

    employee_by_enrollid = {
        employee.enrollid: employee
        for employee in employees
    }

    enrollids = list(employee_by_enrollid.keys())
    employee_ids = [employee.id for employee in employees]

    attendance_summary = list(
        Attendance.objects
        .filter(enrollid__in=enrollids)
        .values('enrollid', 'date')
        .annotate(
            first_time=Min('time'),
            last_time=Max('time'),
        )
        .order_by('enrollid', 'date')
    )

    if not attendance_summary:
        return {
            'created': 0,
            'skipped': 0,
            'eligible_employees': len(employees),
            'message': 'No attendance punch found for eligible regular employees.'
        }

    attendance_by_enrollid = {}

    for row in attendance_summary:
        enrollid = row['enrollid']
        punch_date = row['date']

        attendance_by_enrollid.setdefault(enrollid, {})
        attendance_by_enrollid[enrollid][punch_date] = {
            'first_time': row['first_time'],
            'last_time': row['last_time'],
        }

    existing_suggestion_keys = set(
        ShiftAssignmentSuggestion.objects
        .filter(employee_id__in=employee_ids)
        .values_list('employee_id', 'shift_date', 'shift_id')
    )

    existing_assignment_keys = set(
        ShiftAssignment.objects
        .filter(employee_id__in=employee_ids)
        .values_list('employee_id', 'shift_date')
    )

    suggestions_to_create = []
    skipped_count = 0

    for enrollid, attendance_day_map in attendance_by_enrollid.items():
        employee = employee_by_enrollid.get(enrollid)

        if not employee:
            skipped_count += 1
            continue

        for shift_date, punch_data in attendance_day_map.items():
            first_punch_time = punch_data.get('first_time')
            last_punch_time = punch_data.get('last_time')

            if not first_punch_time or not last_punch_time:
                skipped_count += 1
                continue

            if (employee.id, shift_date) in existing_assignment_keys:
                skipped_count += 1
                continue

            matched_shift, match_result = get_best_shift_match(
                regular_shifts=regular_shifts,
                shift_date=shift_date,
                first_punch_time=first_punch_time,
                last_punch_time=last_punch_time,
                attendance_day_map=attendance_day_map
            )

            if not matched_shift or not match_result:
                skipped_count += 1
                continue

            suggestion_key = (
                employee.id,
                shift_date,
                matched_shift.id,
            )

            if suggestion_key in existing_suggestion_keys:
                skipped_count += 1
                continue

            has_conflict = False
            conflict_reason = None

            if match_result['confidence'] == 'low':
                has_conflict = True
                conflict_reason = 'Low confidence match.'

            suggestions_to_create.append(
                ShiftAssignmentSuggestion(
                    employee=employee,
                    shift=matched_shift,
                    shift_date=shift_date,
                    first_punch_date=shift_date,
                    first_punch_time=first_punch_time,
                    last_punch_date=match_result['last_punch_date'],
                    last_punch_time=match_result['last_punch_time'],
                    confidence=match_result['confidence'],
                    status='pending',
                    detection_note=match_result['note'],
                    has_conflict=has_conflict,
                    conflict_reason=conflict_reason,
                )
            )

            existing_suggestion_keys.add(suggestion_key)

    if suggestions_to_create:
        ShiftAssignmentSuggestion.objects.bulk_create(
            suggestions_to_create,
            ignore_conflicts=True,
            batch_size=500
        )

    created_count = len(suggestions_to_create)

    return {
        'created': created_count,
        'skipped': skipped_count,
        'eligible_employees': len(employees),
        'message': (
            f'Sync complete. Created {created_count} regular shift suggestion(s). '
            f'Skipped {skipped_count}. '
            f'Eligible regular employees without shift: {len(employees)}.'
        )
    }