from collections import defaultdict
from datetime import datetime, timedelta

from django.db import transaction
from django.db.models import Max, Min

from accounts.models import AttendanceUserMap
from attendance.models import Attendance
from shifts.models import Shift

from .models import (
    ShiftAssignment,
    ShiftAssignmentSuggestion,
)


MINIMUM_SUGGESTION_SCORE = 60
MINIMUM_SCORE_IMPROVEMENT = 20
HIGH_CONFIDENCE_SCORE = 90
MEDIUM_CONFIDENCE_SCORE = 70

DEFAULT_LOOKBACK_DAYS = 45


def combine_dt(date_value, time_value):
    """
    Combine a date and time into a naive datetime.

    The Attendance and Shift models currently store separate
    date/time values, so timezone conversion is intentionally
    not applied here.
    """
    return datetime.combine(
        date_value,
        time_value,
    )


def get_shift_category_field_name():
    """
    Support projects where the Shift category field may be named
    either category or shift_category.
    """
    shift_fields = {
        field.name
        for field in Shift._meta.get_fields()
    }

    if 'category' in shift_fields:
        return 'category'

    if 'shift_category' in shift_fields:
        return 'shift_category'

    return None


def get_shift_category_value(shift):
    field_name = get_shift_category_field_name()

    if not field_name:
        return ''

    return (
        getattr(
            shift,
            field_name,
            '',
        )
        or ''
    )


def get_shift_windows(
    shift,
    shift_date,
):
    """
    Return the Shift login/logout windows as datetimes.

    For a cross-midnight Shift, the logout window belongs to the
    following calendar date.
    """
    login_start_dt = combine_dt(
        shift_date,
        shift.login_start,
    )

    login_end_dt = combine_dt(
        shift_date,
        shift.login_end,
    )

    logout_date = (
        shift_date + timedelta(days=1)
        if shift.crosses_midnight
        else shift_date
    )

    logout_start_dt = combine_dt(
        logout_date,
        shift.logout_start,
    )

    logout_end_dt = combine_dt(
        logout_date,
        shift.logout_end,
    )

    return {
        'login_start': login_start_dt,
        'login_end': login_end_dt,
        'logout_start': logout_start_dt,
        'logout_end': logout_end_dt,
        'logout_date': logout_date,
    }


def minutes_difference(
    first_datetime,
    second_datetime,
):
    return abs(
        (
            first_datetime
            - second_datetime
        ).total_seconds()
    ) / 60


def score_time_against_window(
    punch_datetime,
    window_start,
    window_end,
):
    """
    Score one punch against one permitted window.

    Exact in-window matches receive the highest score. Punches
    just outside a window may receive a smaller proximity score.
    """
    if (
        window_start
        <= punch_datetime
        <= window_end
    ):
        return {
            'score': 50,
            'matched': True,
            'distance_minutes': 0,
        }

    distance_from_start = minutes_difference(
        punch_datetime,
        window_start,
    )

    distance_from_end = minutes_difference(
        punch_datetime,
        window_end,
    )

    distance_minutes = min(
        distance_from_start,
        distance_from_end,
    )

    if distance_minutes <= 15:
        score = 42
    elif distance_minutes <= 30:
        score = 34
    elif distance_minutes <= 60:
        score = 22
    elif distance_minutes <= 90:
        score = 12
    else:
        score = 0

    return {
        'score': score,
        'matched': False,
        'distance_minutes': round(
            distance_minutes,
            2,
        ),
    }


def get_confidence_from_score(score):
    if score >= HIGH_CONFIDENCE_SCORE:
        return 'high'

    if score >= MEDIUM_CONFIDENCE_SCORE:
        return 'medium'

    if score >= MINIMUM_SUGGESTION_SCORE:
        return 'low'

    return None


def get_active_shifts():
    """
    Return every active Shift that may be considered by the
    attendance-matching process.

    Both regular and special Shifts are included because an admin
    may need a one-day override to either type.
    """
    return list(
        Shift.objects
        .filter(is_active=True)
        .order_by(
            'login_start',
            'name',
        )
    )


def get_eligible_employees():
    """
    Return active, linked employees who have a permanent default
    Shift saved in Profile.shift.

    Employees are not excluded merely because they already have
    one-day assignments. Assignments are checked separately for
    each specific attendance date.
    """
    return list(
        AttendanceUserMap.objects
        .select_related(
            'user',
            'user__profile',
            'user__profile__shift',
        )
        .filter(
            user__isnull=False,
            user__is_active=True,
            user__profile__shift__isnull=False,
            user__profile__shift__is_active=True,
        )
        .order_by(
            'enrollid',
        )
    )


def build_attendance_day_map(
    employees,
    start_date=None,
    end_date=None,
):
    """
    Load attendance summaries in one grouped query.

    Result:
    {
        enrollid: {
            date: {
                'first_time': ...,
                'last_time': ...,
                'punch_count': ...
            }
        }
    }
    """
    if not employees:
        return {}

    enrollids = [
        employee.enrollid
        for employee in employees
    ]

    attendance_query = (
        Attendance.objects
        .filter(
            enrollid__in=enrollids,
        )
    )

    if start_date:
        attendance_query = (
            attendance_query.filter(
                date__gte=start_date,
            )
        )

    if end_date:
        attendance_query = (
            attendance_query.filter(
                date__lte=end_date,
            )
        )

    attendance_rows = (
        attendance_query
        .values(
            'enrollid',
            'date',
        )
        .annotate(
            first_time=Min('time'),
            last_time=Max('time'),
        )
        .order_by(
            'enrollid',
            'date',
        )
    )

    attendance_by_employee = defaultdict(dict)

    for row in attendance_rows:
        enrollid = row['enrollid']
        attendance_date = row['date']

        attendance_by_employee[
            enrollid
        ][attendance_date] = {
            'first_time': (
                row['first_time']
            ),
            'last_time': (
                row['last_time']
            ),
        }

    return dict(
        attendance_by_employee
    )


def detect_last_punch_for_shift(
    shift,
    shift_date,
    first_punch_time,
    same_day_last_time,
    attendance_day_map,
):
    """
    Resolve the correct logout punch for a Shift.

    For a same-day Shift, the last punch comes from shift_date.

    For a cross-midnight Shift, the next day's last punch is
    preferred because logout normally happens after midnight.
    """
    if not shift.crosses_midnight:
        return {
            'date': shift_date,
            'time': same_day_last_time,
            'found_next_day': False,
        }

    next_day = (
        shift_date
        + timedelta(days=1)
    )

    next_day_summary = (
        attendance_day_map.get(
            next_day
        )
    )

    if (
        next_day_summary
        and next_day_summary.get(
            'last_time'
        )
    ):
        return {
            'date': next_day,
            'time': (
                next_day_summary[
                    'last_time'
                ]
            ),
            'found_next_day': True,
        }

    return {
        'date': shift_date,
        'time': same_day_last_time,
        'found_next_day': False,
    }


def evaluate_shift_match(
    shift,
    shift_date,
    first_punch_time,
    last_punch_time,
    attendance_day_map,
):
    """
    Score one attendance date against one Shift.

    Maximum normal score:
    - Login match: 50
    - Logout match: 50

    Penalties are applied for incomplete or suspicious punch data.
    """
    windows = get_shift_windows(
        shift,
        shift_date,
    )

    first_punch_datetime = combine_dt(
        shift_date,
        first_punch_time,
    )

    detected_last_punch = (
        detect_last_punch_for_shift(
            shift=shift,
            shift_date=shift_date,
            first_punch_time=(
                first_punch_time
            ),
            same_day_last_time=(
                last_punch_time
            ),
            attendance_day_map=(
                attendance_day_map
            ),
        )
    )

    detected_last_date = (
        detected_last_punch['date']
    )

    detected_last_time = (
        detected_last_punch['time']
    )

    last_punch_datetime = combine_dt(
        detected_last_date,
        detected_last_time,
    )

    login_result = (
        score_time_against_window(
            punch_datetime=(
                first_punch_datetime
            ),
            window_start=(
                windows['login_start']
            ),
            window_end=(
                windows['login_end']
            ),
        )
    )

    logout_result = (
        score_time_against_window(
            punch_datetime=(
                last_punch_datetime
            ),
            window_start=(
                windows['logout_start']
            ),
            window_end=(
                windows['logout_end']
            ),
        )
    )

    score = (
        login_result['score']
        + logout_result['score']
    )

    notes = []

    if login_result['matched']:
        notes.append(
            'First punch matched the login window.'
        )
    else:
        notes.append(
            (
                'First punch was '
                f'{login_result["distance_minutes"]:.0f} '
                'minute(s) outside the login window.'
            )
        )

    if logout_result['matched']:
        notes.append(
            'Last punch matched the logout window.'
        )
    else:
        notes.append(
            (
                'Last punch was '
                f'{logout_result["distance_minutes"]:.0f} '
                'minute(s) outside the logout window.'
            )
        )

    if (
        first_punch_time
        == last_punch_time
        and not detected_last_punch[
            'found_next_day'
        ]
    ):
        score -= 25

        notes.append(
            'Only one usable punch was detected.'
        )

    if (
        shift.crosses_midnight
        and not detected_last_punch[
            'found_next_day'
        ]
    ):
        score -= 15

        notes.append(
            (
                'No next-day punch was found '
                'for the cross-midnight Shift.'
            )
        )

    score = max(
        0,
        min(
            score,
            100,
        ),
    )

    return {
        'score': score,
        'confidence': (
            get_confidence_from_score(
                score
            )
        ),
        'note': ' '.join(notes),
        'first_punch_date': shift_date,
        'first_punch_time': (
            first_punch_time
        ),
        'last_punch_date': (
            detected_last_date
        ),
        'last_punch_time': (
            detected_last_time
        ),
        'login_matched': (
            login_result['matched']
        ),
        'logout_matched': (
            logout_result['matched']
        ),
    }


def get_best_alternative_shift(
    active_shifts,
    default_shift,
    shift_date,
    first_punch_time,
    last_punch_time,
    attendance_day_map,
):
    """
    Compare attendance with the permanent default Shift and every
    other active Shift.

    A suggestion is returned only when another Shift is clearly
    better than the default Shift.
    """
    default_result = (
        evaluate_shift_match(
            shift=default_shift,
            shift_date=shift_date,
            first_punch_time=(
                first_punch_time
            ),
            last_punch_time=(
                last_punch_time
            ),
            attendance_day_map=(
                attendance_day_map
            ),
        )
    )

    best_shift = None
    best_result = None

    for candidate_shift in active_shifts:
        if (
            candidate_shift.id
            == default_shift.id
        ):
            continue

        candidate_result = (
            evaluate_shift_match(
                shift=candidate_shift,
                shift_date=shift_date,
                first_punch_time=(
                    first_punch_time
                ),
                last_punch_time=(
                    last_punch_time
                ),
                attendance_day_map=(
                    attendance_day_map
                ),
            )
        )

        if (
            best_result is None
            or candidate_result['score']
            > best_result['score']
        ):
            best_shift = candidate_shift
            best_result = candidate_result

    if not best_shift or not best_result:
        return {
            'default_result': (
                default_result
            ),
            'suggested_shift': None,
            'suggested_result': None,
            'reason': (
                'No alternative active Shift was available.'
            ),
        }

    score_improvement = (
        best_result['score']
        - default_result['score']
    )

    if (
        best_result['score']
        < MINIMUM_SUGGESTION_SCORE
    ):
        return {
            'default_result': (
                default_result
            ),
            'suggested_shift': None,
            'suggested_result': None,
            'reason': (
                'No alternative Shift reached '
                'the minimum matching score.'
            ),
        }

    if (
        score_improvement
        < MINIMUM_SCORE_IMPROVEMENT
    ):
        return {
            'default_result': (
                default_result
            ),
            'suggested_shift': None,
            'suggested_result': None,
            'reason': (
                'The alternative Shift was not '
                'significantly better than the default Shift.'
            ),
        }

    if (
        default_result['score']
        >= HIGH_CONFIDENCE_SCORE
    ):
        return {
            'default_result': (
                default_result
            ),
            'suggested_shift': None,
            'suggested_result': None,
            'reason': (
                'Attendance already matched '
                'the employee default Shift.'
            ),
        }

    return {
        'default_result': (
            default_result
        ),
        'suggested_shift': (
            best_shift
        ),
        'suggested_result': (
            best_result
        ),
        'score_improvement': (
            score_improvement
        ),
        'reason': (
            f'Attendance matched {best_shift.name} '
            f'with score {best_result["score"]}, '
            f'while the default Shift '
            f'{default_shift.name} scored '
            f'{default_result["score"]}.'
        ),
    }


def get_existing_assignment_keys(
    employee_ids,
    start_date=None,
    end_date=None,
):
    query = (
        ShiftAssignment.objects
        .filter(
            employee_id__in=employee_ids,
            is_active=True,
        )
    )

    if start_date:
        query = query.filter(
            shift_date__gte=start_date,
        )

    if end_date:
        query = query.filter(
            shift_date__lte=end_date,
        )

    return set(
        query.values_list(
            'employee_id',
            'shift_date',
        )
    )


def get_existing_suggestion_map(
    employee_ids,
    start_date=None,
    end_date=None,
):
    query = (
        ShiftAssignmentSuggestion.objects
        .filter(
            employee_id__in=employee_ids,
        )
    )

    if start_date:
        query = query.filter(
            shift_date__gte=start_date,
        )

    if end_date:
        query = query.filter(
            shift_date__lte=end_date,
        )

    suggestion_map = {}

    for suggestion in query.select_related(
        'shift'
    ):
        suggestion_map[
            (
                suggestion.employee_id,
                suggestion.shift_date,
            )
        ] = suggestion

    return suggestion_map


def sync_shift_assignment_suggestions(
    start_date=None,
    end_date=None,
):
    """
    Detect possible one-day Shift changes from attendance punches.

    Workflow:

    1. Load active employees with a permanent Profile.shift.
    2. Read attendance punches by employee and date.
    3. Skip a date that already has an active one-day assignment.
    4. Compare attendance against the permanent default Shift.
    5. Compare attendance against all other active Shifts.
    6. Create or refresh a pending suggestion only when another
       Shift is clearly more suitable.
    7. Never change Profile.shift and never create an assignment
       automatically. Admin approval is required.
    """
    today = datetime.now().date()

    if end_date is None:
        end_date = today

    if start_date is None:
        start_date = (
            end_date
            - timedelta(
                days=DEFAULT_LOOKBACK_DAYS
            )
        )

    if start_date > end_date:
        return {
            'created': 0,
            'updated': 0,
            'skipped': 0,
            'eligible_employees': 0,
            'message': (
                'The suggestion start date cannot '
                'be later than the end date.'
            ),
        }

    active_shifts = get_active_shifts()

    if not active_shifts:
        return {
            'created': 0,
            'updated': 0,
            'skipped': 0,
            'eligible_employees': 0,
            'message': (
                'No active Shifts were found.'
            ),
        }

    employees = get_eligible_employees()

    if not employees:
        return {
            'created': 0,
            'updated': 0,
            'skipped': 0,
            'eligible_employees': 0,
            'message': (
                'No active employees with a '
                'default Shift were found.'
            ),
        }

    employee_by_enrollid = {
        employee.enrollid: employee
        for employee in employees
    }

    employee_ids = [
        employee.id
        for employee in employees
    ]

    attendance_by_employee = (
        build_attendance_day_map(
            employees=employees,
            start_date=start_date,
            end_date=end_date,
        )
    )

    if not attendance_by_employee:
        return {
            'created': 0,
            'updated': 0,
            'skipped': 0,
            'eligible_employees': (
                len(employees)
            ),
            'message': (
                'No attendance punches were found '
                'for eligible employees in the '
                'selected date range.'
            ),
        }

    existing_assignment_keys = (
        get_existing_assignment_keys(
            employee_ids=employee_ids,
            start_date=start_date,
            end_date=end_date,
        )
    )

    existing_suggestion_map = (
        get_existing_suggestion_map(
            employee_ids=employee_ids,
            start_date=start_date,
            end_date=end_date,
        )
    )

    suggestions_to_create = []
    suggestions_to_update = []

    skipped_count = 0
    matched_default_count = 0
    assignment_exists_count = 0
    insufficient_match_count = 0

    for (
        enrollid,
        attendance_day_map,
    ) in attendance_by_employee.items():
        employee = (
            employee_by_enrollid.get(
                enrollid
            )
        )

        if not employee:
            skipped_count += 1
            continue

        try:
            profile = employee.user.profile
        except Exception:
            skipped_count += 1
            continue

        default_shift = profile.shift

        if (
            not default_shift
            or not default_shift.is_active
        ):
            skipped_count += 1
            continue

        for (
            attendance_date,
            punch_data,
        ) in attendance_day_map.items():
            first_punch_time = (
                punch_data.get(
                    'first_time'
                )
            )

            last_punch_time = (
                punch_data.get(
                    'last_time'
                )
            )

            if (
                not first_punch_time
                or not last_punch_time
            ):
                skipped_count += 1
                continue

            assignment_key = (
                employee.id,
                attendance_date,
            )

            if (
                assignment_key
                in existing_assignment_keys
            ):
                assignment_exists_count += 1
                skipped_count += 1
                continue

            match_data = (
                get_best_alternative_shift(
                    active_shifts=active_shifts,
                    default_shift=default_shift,
                    shift_date=(
                        attendance_date
                    ),
                    first_punch_time=(
                        first_punch_time
                    ),
                    last_punch_time=(
                        last_punch_time
                    ),
                    attendance_day_map=(
                        attendance_day_map
                    ),
                )
            )

            suggested_shift = (
                match_data[
                    'suggested_shift'
                ]
            )

            suggested_result = (
                match_data[
                    'suggested_result'
                ]
            )

            default_result = (
                match_data[
                    'default_result'
                ]
            )

            if (
                not suggested_shift
                or not suggested_result
            ):
                if (
                    default_result['score']
                    >= HIGH_CONFIDENCE_SCORE
                ):
                    matched_default_count += 1
                else:
                    insufficient_match_count += 1

                skipped_count += 1
                continue

            confidence = (
                suggested_result[
                    'confidence'
                ]
                or 'low'
            )

            detection_note = (
                f'Default Shift: '
                f'{default_shift.name}. '
                f'Suggested Shift: '
                f'{suggested_shift.name}. '
                f'{match_data["reason"]} '
                f'{suggested_result["note"]}'
            )

            has_conflict = (
                confidence == 'low'
            )

            conflict_reason = (
                (
                    'The Shift match has low confidence '
                    'and should be reviewed carefully.'
                )
                if has_conflict
                else None
            )

            existing_suggestion = (
                existing_suggestion_map.get(
                    assignment_key
                )
            )

            if existing_suggestion:
                if (
                    existing_suggestion.status
                    == 'approved'
                ):
                    skipped_count += 1
                    continue

                if (
                    existing_suggestion.status
                    == 'rejected'
                ):
                    skipped_count += 1
                    continue

                changed = False

                if (
                    existing_suggestion.shift_id
                    != suggested_shift.id
                ):
                    existing_suggestion.shift = (
                        suggested_shift
                    )
                    changed = True

                update_values = {
                    'first_punch_date': (
                        attendance_date
                    ),
                    'first_punch_time': (
                        first_punch_time
                    ),
                    'last_punch_date': (
                        suggested_result[
                            'last_punch_date'
                        ]
                    ),
                    'last_punch_time': (
                        suggested_result[
                            'last_punch_time'
                        ]
                    ),
                    'confidence': confidence,
                    'detection_note': (
                        detection_note
                    ),
                    'has_conflict': (
                        has_conflict
                    ),
                    'conflict_reason': (
                        conflict_reason
                    ),
                }

                for (
                    field_name,
                    field_value,
                ) in update_values.items():
                    if (
                        getattr(
                            existing_suggestion,
                            field_name,
                        )
                        != field_value
                    ):
                        setattr(
                            existing_suggestion,
                            field_name,
                            field_value,
                        )
                        changed = True

                if changed:
                    suggestions_to_update.append(
                        existing_suggestion
                    )

                continue

            suggestion = (
                ShiftAssignmentSuggestion(
                    employee=employee,
                    shift=suggested_shift,
                    shift_date=(
                        attendance_date
                    ),
                    first_punch_date=(
                        attendance_date
                    ),
                    first_punch_time=(
                        first_punch_time
                    ),
                    last_punch_date=(
                        suggested_result[
                            'last_punch_date'
                        ]
                    ),
                    last_punch_time=(
                        suggested_result[
                            'last_punch_time'
                        ]
                    ),
                    confidence=confidence,
                    status='pending',
                    detection_note=(
                        detection_note
                    ),
                    has_conflict=(
                        has_conflict
                    ),
                    conflict_reason=(
                        conflict_reason
                    ),
                )
            )

            suggestions_to_create.append(
                suggestion
            )

            existing_suggestion_map[
                assignment_key
            ] = suggestion

    with transaction.atomic():
        if suggestions_to_create:
            ShiftAssignmentSuggestion.objects.bulk_create(
                suggestions_to_create,
                ignore_conflicts=True,
                batch_size=500,
            )

        if suggestions_to_update:
            ShiftAssignmentSuggestion.objects.bulk_update(
                suggestions_to_update,
                fields=[
                    'shift',
                    'first_punch_date',
                    'first_punch_time',
                    'last_punch_date',
                    'last_punch_time',
                    'confidence',
                    'detection_note',
                    'has_conflict',
                    'conflict_reason',
                    'updated_at',
                ],
                batch_size=500,
            )

    created_count = len(
        suggestions_to_create
    )

    updated_count = len(
        suggestions_to_update
    )

    return {
        'created': created_count,
        'updated': updated_count,
        'skipped': skipped_count,
        'eligible_employees': (
            len(employees)
        ),
        'matched_default': (
            matched_default_count
        ),
        'assignment_exists': (
            assignment_exists_count
        ),
        'insufficient_match': (
            insufficient_match_count
        ),
        'start_date': str(start_date),
        'end_date': str(end_date),
        'message': (
            f'Suggestion sync completed. '
            f'{created_count} new suggestion(s) created, '
            f'{updated_count} pending suggestion(s) refreshed, '
            f'{matched_default_count} attendance date(s) matched '
            f'the employee default Shift, '
            f'{assignment_exists_count} date(s) already had '
            f'a one-day assignment, and '
            f'{skipped_count} date(s) were skipped.'
        ),
    }