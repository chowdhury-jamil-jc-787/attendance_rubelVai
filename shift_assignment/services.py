from datetime import datetime, timedelta

from attendance.models import Attendance
from accounts.models import AttendanceUserMap
from shifts.models import Shift
from .models import ShiftAssignmentSuggestion, ShiftAssignment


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


def get_shift_day_bonus(shift_name, shift_date):
    name = (shift_name or '').strip().lower()
    weekday = shift_date.weekday()

    if name == 'thursday night shift':
        return 20 if weekday == 3 else -100

    if name == 'friday day shift':
        return 20 if weekday == 4 else -100

    return 0


def get_confidence_from_score(score):
    if score >= 90:
        return 'high'
    elif score >= 60:
        return 'medium'
    elif score >= 40:
        return 'low'
    return None


def evaluate_shift_match(shift, shift_date, enrollid, first_punch_time, last_punch_time):
    windows = get_shift_windows(shift, shift_date)

    first_punch_dt = combine_dt(shift_date, first_punch_time)

    score = 0
    notes = []

    day_bonus = get_shift_day_bonus(shift.name, shift_date)
    score += day_bonus

    if day_bonus == 20:
        notes.append('Matched special weekday rule.')
    elif day_bonus < 0:
        notes.append('Invalid weekday for special shift.')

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
        next_day_punch = (
            Attendance.objects
            .filter(enrollid=enrollid, date=next_day)
            .order_by('-time')
            .first()
        )

        if next_day_punch:
            next_day_last_dt = combine_dt(next_day, next_day_punch.time)
            if windows['logout_start'] <= next_day_last_dt <= windows['logout_end']:
                detected_last_punch_date = next_day
                detected_last_punch_time = next_day_punch.time
                score += 50
                score += 20
                notes.append('Cross-midnight logout matched.')
            else:
                notes.append('Next-day logout found but outside window.')
        else:
            notes.append('No next-day logout punch found.')
            score -= 10

    confidence = get_confidence_from_score(score)

    return {
        'score': score,
        'confidence': confidence,
        'note': ' | '.join(notes),
        'last_punch_date': detected_last_punch_date,
        'last_punch_time': detected_last_punch_time,
    }


def build_conflict_reason(employee, shift_date, confidence, shift):
    reasons = []

    existing_final = ShiftAssignment.objects.filter(
        employee=employee,
        shift_date=shift_date
    ).exists()

    if existing_final:
        reasons.append('Final assignment already exists.')

    pending_count = ShiftAssignmentSuggestion.objects.filter(
        employee=employee,
        shift_date=shift_date,
        status='pending'
    ).count()

    if pending_count > 0:
        reasons.append('Another pending suggestion already exists.')

    if confidence == 'low':
        reasons.append('Low confidence match.')

    name = (shift.name or '').strip().lower()
    weekday = shift_date.weekday()

    if name == 'thursday night shift' and weekday != 3:
        reasons.append('Thursday Night Shift on wrong weekday.')

    if name == 'friday day shift' and weekday != 4:
        reasons.append('Friday Day Shift on wrong weekday.')

    if reasons:
        return True, ' | '.join(reasons)

    return False, ''


def sync_shift_assignment_suggestions():
    created_count = 0
    skipped_count = 0

    active_shifts = Shift.objects.filter(is_active=True).order_by('name')

    if not active_shifts.exists():
        return {
            'created': 0,
            'skipped': 0,
            'message': 'No active shifts found.'
        }

    grouped = (
        Attendance.objects
        .values('enrollid', 'date')
        .order_by('date', 'enrollid')
    )

    for row in grouped:
        enrollid = row['enrollid']
        shift_date = row['date']

        day_punches = Attendance.objects.filter(
            enrollid=enrollid,
            date=shift_date
        ).order_by('time')

        if not day_punches.exists():
            skipped_count += 1
            continue

        first_punch = day_punches.first()
        last_punch = day_punches.last()

        first_punch_time = first_punch.time
        last_punch_time = last_punch.time

        try:
            employee = AttendanceUserMap.objects.get(enrollid=enrollid)
        except AttendanceUserMap.DoesNotExist:
            skipped_count += 1
            continue

        best_match = None

        for shift in active_shifts:
            result = evaluate_shift_match(
                shift=shift,
                shift_date=shift_date,
                enrollid=enrollid,
                first_punch_time=first_punch_time,
                last_punch_time=last_punch_time
            )

            if result['confidence'] is None:
                continue

            if best_match is None or result['score'] > best_match['score']:
                best_match = {
                    'shift': shift,
                    'score': result['score'],
                    'confidence': result['confidence'],
                    'note': result['note'],
                    'last_punch_date': result['last_punch_date'],
                    'last_punch_time': result['last_punch_time'],
                }

        if best_match is None:
            skipped_count += 1
            continue

        suggestion_exists = ShiftAssignmentSuggestion.objects.filter(
            employee=employee,
            shift=best_match['shift'],
            shift_date=shift_date
        ).exists()

        if suggestion_exists:
            skipped_count += 1
            continue

        has_conflict, conflict_reason = build_conflict_reason(
            employee=employee,
            shift_date=shift_date,
            confidence=best_match['confidence'],
            shift=best_match['shift']
        )

        ShiftAssignmentSuggestion.objects.create(
            employee=employee,
            shift=best_match['shift'],
            shift_date=shift_date,
            first_punch_date=shift_date,
            first_punch_time=first_punch_time,
            last_punch_date=best_match['last_punch_date'],
            last_punch_time=best_match['last_punch_time'],
            confidence=best_match['confidence'],
            status='pending',
            detection_note=f"Score: {best_match['score']} | {best_match['note']}",
            has_conflict=has_conflict,
            conflict_reason=conflict_reason
        )

        created_count += 1

    return {
        'created': created_count,
        'skipped': skipped_count,
        'message': f'Suggestion sync complete. Created {created_count}, skipped {skipped_count}.'
    }