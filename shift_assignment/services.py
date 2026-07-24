from collections import defaultdict
from datetime import datetime, timedelta

from django.db import connection, transaction
from django.utils import timezone

from accounts.models import (
    AttendanceUserMap,
    UNKNOWN_DEVICE_ID,
)
from attendance.models import Attendance
from shifts.models import Shift

from .models import (
    ShiftAssignment,
    ShiftAssignmentSuggestion,
)


# ============================================================
# SHIFT MATCHING SETTINGS
# ============================================================

DEFAULT_LOOKBACK_DAYS = 45

# A first punch can be enough to create a suggestion.
MINIMUM_SUGGESTION_SCORE = 60

# An alternative Shift must score clearly better than the
# employee's permanent/default Shift.
MINIMUM_SCORE_IMPROVEMENT = 15

# The best alternative should normally score clearly higher than
# the second-best alternative.
MINIMUM_ALTERNATIVE_LEAD = 10

HIGH_CONFIDENCE_SCORE = 90
MEDIUM_CONFIDENCE_SCORE = 75

# First-punch matching is the main signal.
FIRST_PUNCH_MAX_SCORE = 80

# Last punch is optional supporting evidence.
LAST_PUNCH_MAX_SCORE = 20


# ============================================================
# BASIC HELPERS
# ============================================================

def normalize_device_id(value):
    """
    Normalize attendance-machine device IDs.

    Attendance employee identity is:

        device_id + enrollid
    """
    if value is None:
        return UNKNOWN_DEVICE_ID

    normalized_value = str(value).strip()

    return (
        normalized_value
        or UNKNOWN_DEVICE_ID
    )


def normalize_enrollid(value):
    """
    Normalize attendance/device enrollment IDs before matching.
    """
    if value is None:
        return None

    normalized_value = str(value).strip()

    if not normalized_value:
        return None

    try:
        numeric_value = float(
            normalized_value
        )

        if numeric_value.is_integer():
            return str(
                int(numeric_value)
            )

    except (
        TypeError,
        ValueError,
    ):
        pass

    return normalized_value.casefold()


def combine_dt(
    date_value,
    time_value,
):
    """
    Combine a date and time into a naive datetime.

    Attendance and Shift store date and time separately, so
    timezone conversion is intentionally not applied here.
    """
    if not date_value or not time_value:
        return None

    return datetime.combine(
        date_value,
        time_value,
    )


def get_shift_category_value(shift):
    """
    Return the Shift category while remaining compatible with
    older Shift model field names.
    """
    if not shift:
        return ""

    if hasattr(
        shift,
        "category",
    ):
        return (
            shift.category
            or ""
        )

    if hasattr(
        shift,
        "shift_category",
    ):
        return (
            shift.shift_category
            or ""
        )

    return ""


def get_shift_windows(
    shift,
    shift_date,
):
    """
    Return Shift login and logout windows as datetime values.

    For a cross-midnight Shift, the logout window belongs to the
    following calendar date.
    """
    if not shift or not shift_date:
        return {
            "login_start": None,
            "login_end": None,
            "logout_start": None,
            "logout_end": None,
            "logout_date": None,
        }

    if hasattr(
        shift,
        "get_login_start_datetime",
    ):
        login_start_dt = (
            shift.get_login_start_datetime(
                shift_date
            )
        )
    else:
        login_start_dt = combine_dt(
            shift_date,
            shift.login_start,
        )

    if hasattr(
        shift,
        "get_login_end_datetime",
    ):
        login_end_dt = (
            shift.get_login_end_datetime(
                shift_date
            )
        )
    else:
        login_end_dt = combine_dt(
            shift_date,
            shift.login_end,
        )

    if hasattr(
        shift,
        "get_logout_date",
    ):
        logout_date = (
            shift.get_logout_date(
                shift_date
            )
        )
    else:
        logout_date = (
            shift_date
            + timedelta(days=1)
            if shift.crosses_midnight
            else shift_date
        )

    if hasattr(
        shift,
        "get_logout_start_datetime",
    ):
        logout_start_dt = (
            shift.get_logout_start_datetime(
                shift_date
            )
        )
    else:
        logout_start_dt = combine_dt(
            logout_date,
            shift.logout_start,
        )

    if hasattr(
        shift,
        "get_logout_end_datetime",
    ):
        logout_end_dt = (
            shift.get_logout_end_datetime(
                shift_date
            )
        )
    else:
        logout_end_dt = combine_dt(
            logout_date,
            shift.logout_end,
        )

    return {
        "login_start": login_start_dt,
        "login_end": login_end_dt,
        "logout_start": logout_start_dt,
        "logout_end": logout_end_dt,
        "logout_date": logout_date,
    }


def minutes_difference(
    first_datetime,
    second_datetime,
):
    if (
        not first_datetime
        or not second_datetime
    ):
        return None

    return abs(
        (
            first_datetime
            - second_datetime
        ).total_seconds()
    ) / 60


def datetime_distance_to_window(
    value_datetime,
    window_start,
    window_end,
):
    """
    Return how many minutes a datetime is outside a window.

    A datetime inside the window has a distance of zero.
    """
    if (
        not value_datetime
        or not window_start
        or not window_end
    ):
        return None

    if (
        window_start
        <= value_datetime
        <= window_end
    ):
        return 0

    if value_datetime < window_start:
        return minutes_difference(
            value_datetime,
            window_start,
        )

    return minutes_difference(
        value_datetime,
        window_end,
    )


# ============================================================
# PUNCH SCORING
# ============================================================

def score_first_punch_against_window(
    punch_datetime,
    window_start,
    window_end,
):
    """
    Score the employee's first punch against a Shift login window.

    Score:
    - Inside login window: 80
    - Up to 15 minutes outside: 74
    - Up to 30 minutes outside: 68
    - Up to 60 minutes outside: 58
    - Up to 90 minutes outside: 45
    - Up to 120 minutes outside: 30
    - More than 120 minutes outside: 0
    """
    distance_minutes = (
        datetime_distance_to_window(
            punch_datetime,
            window_start,
            window_end,
        )
    )

    if distance_minutes is None:
        return {
            "score": 0,
            "matched": False,
            "distance_minutes": None,
        }

    if distance_minutes == 0:
        score = FIRST_PUNCH_MAX_SCORE
        matched = True

    elif distance_minutes <= 15:
        score = 74
        matched = False

    elif distance_minutes <= 30:
        score = 68
        matched = False

    elif distance_minutes <= 60:
        score = 58
        matched = False

    elif distance_minutes <= 90:
        score = 45
        matched = False

    elif distance_minutes <= 120:
        score = 30
        matched = False

    else:
        score = 0
        matched = False

    return {
        "score": score,
        "matched": matched,
        "distance_minutes": round(
            distance_minutes,
            2,
        ),
    }


def score_last_punch_against_window(
    punch_datetime,
    window_start,
    window_end,
):
    """
    Score an optional last punch against the Shift logout window.

    A missing last punch does not prevent a suggestion.
    """
    if not punch_datetime:
        return {
            "score": 0,
            "matched": False,
            "distance_minutes": None,
            "available": False,
        }

    distance_minutes = (
        datetime_distance_to_window(
            punch_datetime,
            window_start,
            window_end,
        )
    )

    if distance_minutes is None:
        return {
            "score": 0,
            "matched": False,
            "distance_minutes": None,
            "available": False,
        }

    if distance_minutes == 0:
        score = LAST_PUNCH_MAX_SCORE
        matched = True

    elif distance_minutes <= 15:
        score = 18
        matched = False

    elif distance_minutes <= 30:
        score = 15
        matched = False

    elif distance_minutes <= 60:
        score = 10
        matched = False

    elif distance_minutes <= 90:
        score = 5
        matched = False

    else:
        score = 0
        matched = False

    return {
        "score": score,
        "matched": matched,
        "distance_minutes": round(
            distance_minutes,
            2,
        ),
        "available": True,
    }


def get_confidence_from_score(score):
    if score >= HIGH_CONFIDENCE_SCORE:
        return (
            ShiftAssignmentSuggestion
            .CONFIDENCE_HIGH
        )

    if score >= MEDIUM_CONFIDENCE_SCORE:
        return (
            ShiftAssignmentSuggestion
            .CONFIDENCE_MEDIUM
        )

    if score >= MINIMUM_SUGGESTION_SCORE:
        return (
            ShiftAssignmentSuggestion
            .CONFIDENCE_LOW
        )

    return None


# ============================================================
# DATABASE DATA LOADERS
# ============================================================

def get_active_shifts():
    """
    Return all active Shifts that can be considered by sync.
    """
    return list(
        Shift.objects
        .filter(
            is_active=True,
        )
        .order_by(
            "login_start",
            "name",
        )
    )


def get_eligible_employees():
    """
    Return active linked employees who have an active permanent
    default Shift in Profile.shift.
    """
    return list(
        AttendanceUserMap.objects
        .select_related(
            "user",
            "user__profile",
            "user__profile__shift",
        )
        .filter(
            user__isnull=False,
            user__is_active=True,
            user__profile__shift__isnull=False,
            user__profile__shift__is_active=True,
        )
        .order_by(
            "device_id",
            "enrollid",
        )
    )


def build_attendance_day_map(
    employees,
    start_date=None,
    end_date=None,
):
    """
    Load attendance grouped by:

        device_id + enrollid + date

    Attendance.deviceid exists in the database table but is not
    declared on the unmanaged Attendance model. Raw SQL is therefore
    required.

    The query includes the day after end_date so cross-midnight
    Shifts can use their next-day logout punch.
    """
    if not employees:
        return {}

    enrollids = sorted({
        employee.enrollid
        for employee in employees
        if employee.enrollid is not None
    })

    if not enrollids:
        return {}

    table_name = (
        connection.ops.quote_name(
            Attendance._meta.db_table
        )
    )

    placeholders = ", ".join(
        ["%s"] * len(enrollids)
    )

    query = f"""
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
            MIN(`time`) AS first_time,
            MAX(`time`) AS last_time,
            COUNT(id) AS punch_count
        FROM {table_name}
        WHERE enrollid IN ({placeholders})
    """

    params = [
        UNKNOWN_DEVICE_ID,
        *enrollids,
    ]

    if start_date:
        query += " AND `date` >= %s"
        params.append(
            start_date
        )

    if end_date:
        query += " AND `date` <= %s"
        params.append(
            end_date
            + timedelta(days=1)
        )

    query += """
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
            normalized_device_id,
            enrollid,
            `date`
    """

    params.append(
        UNKNOWN_DEVICE_ID
    )

    with connection.cursor() as cursor:
        cursor.execute(
            query,
            params,
        )

        rows = cursor.fetchall()

    attendance_by_employee = defaultdict(
        dict
    )

    for row in rows:
        device_id = normalize_device_id(
            row[0]
        )

        enrollid = normalize_enrollid(
            row[1]
        )

        attendance_date = row[2]
        first_time = row[3]
        last_time = row[4]
        punch_count = row[5] or 0

        if enrollid is None:
            continue

        attendance_by_employee[
            (
                device_id,
                enrollid,
            )
        ][attendance_date] = {
            "first_time": first_time,
            "last_time": last_time,
            "punch_count": punch_count,
            "has_multiple_punches": (
                punch_count > 1
                and bool(
                    first_time
                    and last_time
                    and first_time != last_time
                )
            ),
        }

    return dict(
        attendance_by_employee
    )


def get_existing_assignment_keys(
    employee_ids,
    start_date=None,
    end_date=None,
):
    """
    Return employee/date keys that already have an active
    ShiftAssignment.

    These assignments have the highest priority.
    """
    if not employee_ids:
        return set()

    queryset = (
        ShiftAssignment.objects
        .filter(
            employee_id__in=employee_ids,
            is_active=True,
        )
    )

    if start_date:
        queryset = queryset.filter(
            shift_date__gte=start_date,
        )

    if end_date:
        queryset = queryset.filter(
            shift_date__lte=end_date,
        )

    return set(
        queryset.values_list(
            "employee_id",
            "shift_date",
        )
    )


def get_existing_suggestion_map(
    employee_ids,
    start_date=None,
    end_date=None,
):
    if not employee_ids:
        return {}

    queryset = (
        ShiftAssignmentSuggestion.objects
        .filter(
            employee_id__in=employee_ids,
        )
    )

    if start_date:
        queryset = queryset.filter(
            shift_date__gte=start_date,
        )

    if end_date:
        queryset = queryset.filter(
            shift_date__lte=end_date,
        )

    suggestion_map = {}

    for suggestion in (
        queryset
        .select_related("shift")
        .order_by("id")
    ):
        suggestion_map[
            (
                suggestion.employee_id,
                suggestion.shift_date,
            )
        ] = suggestion

    return suggestion_map


# ============================================================
# LAST-PUNCH RESOLUTION
# ============================================================

def detect_last_punch_for_shift(
    shift,
    shift_date,
    first_punch_time,
    same_day_last_time,
    attendance_day_map,
):
    """
    Resolve the optional last punch for a Shift.

    Same-day Shift:
    - Use the same-day last punch when it differs from the first.

    Cross-midnight Shift:
    - Prefer a following-day punch within or closest to the
      configured logout window.
    - Otherwise fall back to a distinct same-day last punch.
    """
    has_distinct_same_day_last = bool(
        same_day_last_time
        and first_punch_time
        and same_day_last_time
        != first_punch_time
    )

    if not shift.crosses_midnight:
        if has_distinct_same_day_last:
            return {
                "date": shift_date,
                "time": same_day_last_time,
                "found_next_day": False,
                "available": True,
            }

        return {
            "date": None,
            "time": None,
            "found_next_day": False,
            "available": False,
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

    if next_day_summary:
        next_day_candidates = []

        next_day_first_time = (
            next_day_summary.get(
                "first_time"
            )
        )

        next_day_last_time = (
            next_day_summary.get(
                "last_time"
            )
        )

        if next_day_first_time:
            next_day_candidates.append(
                next_day_first_time
            )

        if (
            next_day_last_time
            and next_day_last_time
            != next_day_first_time
        ):
            next_day_candidates.append(
                next_day_last_time
            )

        windows = get_shift_windows(
            shift,
            shift_date,
        )

        best_candidate = None
        best_distance = None

        for candidate_time in (
            next_day_candidates
        ):
            candidate_datetime = combine_dt(
                next_day,
                candidate_time,
            )

            candidate_distance = (
                datetime_distance_to_window(
                    candidate_datetime,
                    windows["logout_start"],
                    windows["logout_end"],
                )
            )

            if candidate_distance is None:
                continue

            if (
                best_distance is None
                or candidate_distance
                < best_distance
            ):
                best_candidate = candidate_time
                best_distance = (
                    candidate_distance
                )

        if best_candidate:
            return {
                "date": next_day,
                "time": best_candidate,
                "found_next_day": True,
                "available": True,
            }

    if has_distinct_same_day_last:
        return {
            "date": shift_date,
            "time": same_day_last_time,
            "found_next_day": False,
            "available": True,
        }

    return {
        "date": None,
        "time": None,
        "found_next_day": False,
        "available": False,
    }


# ============================================================
# SHIFT EVALUATION
# ============================================================

def evaluate_shift_match(
    shift,
    shift_date,
    first_punch_time,
    last_punch_time,
    attendance_day_map,
):
    """
    Score one attendance date against one Shift.

    Maximum score:
    - First punch: 80
    - Optional last punch: 20
    """
    windows = get_shift_windows(
        shift,
        shift_date,
    )

    first_punch_datetime = combine_dt(
        shift_date,
        first_punch_time,
    )

    login_result = (
        score_first_punch_against_window(
            punch_datetime=(
                first_punch_datetime
            ),
            window_start=(
                windows["login_start"]
            ),
            window_end=(
                windows["login_end"]
            ),
        )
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
        detected_last_punch.get(
            "date"
        )
    )

    detected_last_time = (
        detected_last_punch.get(
            "time"
        )
    )

    last_punch_datetime = (
        combine_dt(
            detected_last_date,
            detected_last_time,
        )
        if (
            detected_last_date
            and detected_last_time
        )
        else None
    )

    logout_result = (
        score_last_punch_against_window(
            punch_datetime=(
                last_punch_datetime
            ),
            window_start=(
                windows["logout_start"]
            ),
            window_end=(
                windows["logout_end"]
            ),
        )
    )

    score = (
        login_result["score"]
        + logout_result["score"]
    )

    score = max(
        0,
        min(
            int(score),
            100,
        ),
    )

    notes = []

    if login_result["matched"]:
        notes.append(
            (
                "The first punch matched "
                "the Shift login window."
            )
        )

    elif (
        login_result[
            "distance_minutes"
        ]
        is not None
    ):
        notes.append(
            (
                "The first punch was "
                f'{login_result["distance_minutes"]:.0f} '
                "minute(s) outside the Shift "
                "login window."
            )
        )

    else:
        notes.append(
            (
                "No usable first punch "
                "was available."
            )
        )

    if logout_result["available"]:
        if logout_result["matched"]:
            notes.append(
                (
                    "The last punch matched "
                    "the Shift logout window."
                )
            )

        else:
            notes.append(
                (
                    "The last punch was "
                    f'{logout_result["distance_minutes"]:.0f} '
                    "minute(s) outside the Shift "
                    "logout window."
                )
            )

    else:
        notes.append(
            (
                "Only the first punch was used because "
                "no separate last punch was available."
            )
        )

    if (
        shift.crosses_midnight
        and logout_result["available"]
        and detected_last_punch[
            "found_next_day"
        ]
    ):
        notes.append(
            (
                "A next-day punch was used for "
                "the cross-midnight Shift."
            )
        )

    return {
        "score": score,
        "confidence": (
            get_confidence_from_score(
                score
            )
        ),
        "note": " ".join(notes),
        "first_punch_date": shift_date,
        "first_punch_time": (
            first_punch_time
        ),
        "last_punch_date": (
            detected_last_date
        ),
        "last_punch_time": (
            detected_last_time
        ),
        "login_matched": (
            login_result["matched"]
        ),
        "logout_matched": (
            logout_result["matched"]
        ),
        "last_punch_available": (
            logout_result["available"]
        ),
        "login_distance_minutes": (
            login_result[
                "distance_minutes"
            ]
        ),
        "logout_distance_minutes": (
            logout_result[
                "distance_minutes"
            ]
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
    Compare attendance against the permanent/default Shift and
    every other active Shift.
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

    candidate_matches = []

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

        candidate_matches.append({
            "shift": candidate_shift,
            "result": candidate_result,
        })

    default_category = (
        get_shift_category_value(
            default_shift
        )
    )

    same_category_matches = [
        item
        for item in candidate_matches
        if (
            default_category
            and get_shift_category_value(
                item["shift"]
            )
            == default_category
        )
    ]

    ranked_matches = (
        same_category_matches
        if same_category_matches
        else candidate_matches
    )

    ranked_matches.sort(
        key=lambda item: (
            item["result"]["score"],
            -(
                item["result"][
                    "login_distance_minutes"
                ]
                if item["result"][
                    "login_distance_minutes"
                ]
                is not None
                else 999999
            ),
            -item["shift"].id,
        ),
        reverse=True,
    )

    if not ranked_matches:
        return {
            "default_result": (
                default_result
            ),
            "suggested_shift": None,
            "suggested_result": None,
            "reason_code": (
                "no_alternative_shift"
            ),
            "reason": (
                "No alternative active Shift "
                "was available."
            ),
        }

    best_candidate = ranked_matches[0]
    best_shift = best_candidate["shift"]
    best_result = best_candidate["result"]

    second_best_result = (
        ranked_matches[1]["result"]
        if len(ranked_matches) > 1
        else None
    )

    score_improvement = (
        best_result["score"]
        - default_result["score"]
    )

    alternative_lead = (
        best_result["score"]
        - second_best_result["score"]
        if second_best_result
        else best_result["score"]
    )

    if (
        default_result["score"]
        >= HIGH_CONFIDENCE_SCORE
    ):
        return {
            "default_result": (
                default_result
            ),
            "suggested_shift": None,
            "suggested_result": None,
            "reason_code": (
                "matched_default_shift"
            ),
            "reason": (
                "Attendance strongly matched the "
                "permanent/default Shift."
            ),
        }

    if (
        best_result["score"]
        < MINIMUM_SUGGESTION_SCORE
    ):
        return {
            "default_result": (
                default_result
            ),
            "suggested_shift": None,
            "suggested_result": None,
            "reason_code": (
                "minimum_score_not_reached"
            ),
            "reason": (
                "No alternative Shift reached "
                "the minimum matching score."
            ),
        }

    if (
        score_improvement
        < MINIMUM_SCORE_IMPROVEMENT
    ):
        return {
            "default_result": (
                default_result
            ),
            "suggested_shift": None,
            "suggested_result": None,
            "reason_code": (
                "default_not_clearly_beaten"
            ),
            "reason": (
                "The alternative Shift was not "
                "clearly better than the employee's "
                "permanent/default Shift."
            ),
        }

    if (
        second_best_result
        and alternative_lead
        < MINIMUM_ALTERNATIVE_LEAD
    ):
        return {
            "default_result": (
                default_result
            ),
            "suggested_shift": best_shift,
            "suggested_result": best_result,
            "score_improvement": (
                score_improvement
            ),
            "alternative_lead": (
                alternative_lead
            ),
            "reason_code": (
                "ambiguous_alternative"
            ),
            "reason": (
                "Multiple alternative Shifts had similar "
                "matching scores. The highest-ranked Shift "
                "was retained as a low-confidence suggestion "
                "for manual review."
            ),
        }

    return {
        "default_result": (
            default_result
        ),
        "suggested_shift": best_shift,
        "suggested_result": best_result,
        "score_improvement": (
            score_improvement
        ),
        "alternative_lead": (
            alternative_lead
        ),
        "reason_code": (
            "alternative_shift_detected"
        ),
        "reason": (
            f"The first punch matched "
            f"{best_shift.name} with score "
            f'{best_result["score"]}, while the '
            f"permanent/default Shift "
            f"{default_shift.name} scored "
            f'{default_result["score"]}.'
        ),
    }


# ============================================================
# SUGGESTION SYNC
# ============================================================

def sync_shift_assignment_suggestions(
    start_date=None,
    end_date=None,
):
    """
    Detect possible one-day Shift changes from attendance punches.

    Priority and workflow:

    1. Profile.shift is the permanent/default Shift.
    2. An active date-specific ShiftAssignment overrides it.
    3. Existing assignments are skipped by suggestion sync.
    4. The first punch is the primary matching signal.
    5. The last punch is optional supporting evidence.
    6. Profile.shift is never changed.
    7. ShiftAssignment is never created automatically.
    8. Administrator approval is required.
    """
    today = timezone.localdate()

    if end_date is None:
        end_date = today

    if start_date is None:
        start_date = (
            end_date
            - timedelta(
                days=DEFAULT_LOOKBACK_DAYS
            )
        )

    empty_result = {
        "created": 0,
        "updated": 0,
        "skipped": 0,
        "eligible_employees": 0,
        "matched_default": 0,
        "assignment_exists": 0,
        "insufficient_match": 0,
        "ambiguous_match": 0,
        "first_punch_only": 0,
        "approved_suggestions_skipped": 0,
        "rejected_suggestions_skipped": 0,
        "start_date": str(start_date),
        "end_date": str(end_date),
    }

    if start_date > end_date:
        return {
            **empty_result,
            "message": (
                "The suggestion start date cannot "
                "be later than the end date."
            ),
        }

    active_shifts = get_active_shifts()

    if not active_shifts:
        return {
            **empty_result,
            "message": (
                "No active Shifts were found."
            ),
        }

    employees = get_eligible_employees()

    if not employees:
        return {
            **empty_result,
            "message": (
                "No active employees with a "
                "permanent/default Shift were found."
            ),
        }

    employee_by_identity = {
        (
            normalize_device_id(
                employee.device_id
            ),
            normalize_enrollid(
                employee.enrollid
            ),
        ): employee
        for employee in employees
        if normalize_enrollid(
            employee.enrollid
        ) is not None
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
            **empty_result,
            "eligible_employees": (
                len(employees)
            ),
            "message": (
                "No attendance punches were found "
                "for eligible employees in the "
                "selected date range."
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
    ambiguous_match_count = 0
    first_punch_only_count = 0
    approved_suggestion_count = 0
    rejected_suggestion_count = 0

    sync_timestamp = timezone.now()

    for (
        attendance_identity,
        attendance_day_map,
    ) in attendance_by_employee.items():
        employee = (
            employee_by_identity.get(
                attendance_identity
            )
        )

        if not employee:
            skipped_count += 1
            continue

        profile = getattr(
            employee.user,
            "profile",
            None,
        )

        if not profile:
            skipped_count += 1
            continue

        default_shift = getattr(
            profile,
            "shift",
            None,
        )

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
            # The extra day is loaded only to support a previous
            # cross-midnight Shift's logout punch.
            if (
                attendance_date < start_date
                or attendance_date > end_date
            ):
                continue

            first_punch_time = (
                punch_data.get(
                    "first_time"
                )
            )

            last_punch_time = (
                punch_data.get(
                    "last_time"
                )
            )

            if not first_punch_time:
                insufficient_match_count += 1
                skipped_count += 1
                continue

            has_multiple_punches = bool(
                punch_data.get(
                    "has_multiple_punches"
                )
            )

            if not has_multiple_punches:
                first_punch_only_count += 1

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
                    shift_date=attendance_date,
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
                match_data.get(
                    "suggested_shift"
                )
            )

            suggested_result = (
                match_data.get(
                    "suggested_result"
                )
            )

            default_result = (
                match_data.get(
                    "default_result"
                )
            )

            reason_code = (
                match_data.get(
                    "reason_code"
                )
            )

            if (
                not suggested_shift
                or not suggested_result
            ):
                if (
                    reason_code
                    == "matched_default_shift"
                    or (
                        default_result
                        and default_result[
                            "score"
                        ]
                        >= HIGH_CONFIDENCE_SCORE
                    )
                ):
                    matched_default_count += 1

                elif (
                    reason_code
                    == "ambiguous_alternative"
                ):
                    ambiguous_match_count += 1

                else:
                    insufficient_match_count += 1

                skipped_count += 1
                continue

            is_ambiguous = (
                reason_code
                == "ambiguous_alternative"
            )

            if is_ambiguous:
                ambiguous_match_count += 1

            confidence = (
                ShiftAssignmentSuggestion
                .CONFIDENCE_LOW
                if is_ambiguous
                else (
                    suggested_result.get(
                        "confidence"
                    )
                    or (
                        ShiftAssignmentSuggestion
                        .CONFIDENCE_LOW
                    )
                )
            )

            first_punch_description = (
                first_punch_time.strftime(
                    "%I:%M %p"
                )
                if hasattr(
                    first_punch_time,
                    "strftime",
                )
                else str(
                    first_punch_time
                )
            )

            detection_note = (
                f"Permanent/default Shift: "
                f"{default_shift.name}. "
                f"Attendance date: "
                f"{attendance_date}. "
                f"First punch: "
                f"{first_punch_description}. "
                f"Suggested one-day Shift: "
                f"{suggested_shift.name}. "
                f'{match_data.get("reason", "")} '
                f'{suggested_result.get("note", "")}'
            ).strip()

            has_conflict = bool(
                confidence
                == (
                    ShiftAssignmentSuggestion
                    .CONFIDENCE_LOW
                )
                or is_ambiguous
            )

            if is_ambiguous:
                conflict_reason = (
                    "Multiple active Shifts matched this "
                    "attendance punch with similar scores. "
                    "Review the highest-ranked Shift manually "
                    "before approval."
                )

            elif (
                confidence
                == (
                    ShiftAssignmentSuggestion
                    .CONFIDENCE_LOW
                )
            ):
                conflict_reason = (
                    "The Shift was detected mainly from the "
                    "first punch and has low confidence. "
                    "Review it before approval."
                )

            else:
                conflict_reason = None

            existing_suggestion = (
                existing_suggestion_map.get(
                    assignment_key
                )
            )

            if existing_suggestion:
                if (
                    existing_suggestion.status
                    == (
                        ShiftAssignmentSuggestion
                        .STATUS_APPROVED
                    )
                ):
                    approved_suggestion_count += 1
                    skipped_count += 1
                    continue

                if (
                    existing_suggestion.status
                    == (
                        ShiftAssignmentSuggestion
                        .STATUS_REJECTED
                    )
                ):
                    rejected_suggestion_count += 1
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
                    "first_punch_date": (
                        attendance_date
                    ),
                    "first_punch_time": (
                        first_punch_time
                    ),
                    "last_punch_date": (
                        suggested_result.get(
                            "last_punch_date"
                        )
                    ),
                    "last_punch_time": (
                        suggested_result.get(
                            "last_punch_time"
                        )
                    ),
                    "confidence": confidence,
                    "status": (
                        ShiftAssignmentSuggestion
                        .STATUS_PENDING
                    ),
                    "detection_note": (
                        detection_note
                    ),
                    "has_conflict": (
                        has_conflict
                    ),
                    "conflict_reason": (
                        conflict_reason
                    ),
                    "reviewed_by": None,
                    "reviewed_at": None,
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
                    existing_suggestion.updated_at = (
                        sync_timestamp
                    )

                    suggestions_to_update.append(
                        existing_suggestion
                    )

                continue

            suggestion = (
                ShiftAssignmentSuggestion(
                    employee=employee,
                    shift=suggested_shift,
                    shift_date=attendance_date,
                    first_punch_date=(
                        attendance_date
                    ),
                    first_punch_time=(
                        first_punch_time
                    ),
                    last_punch_date=(
                        suggested_result.get(
                            "last_punch_date"
                        )
                    ),
                    last_punch_time=(
                        suggested_result.get(
                            "last_punch_time"
                        )
                    ),
                    confidence=confidence,
                    status=(
                        ShiftAssignmentSuggestion
                        .STATUS_PENDING
                    ),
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

    update_fields = [
        "shift",
        "first_punch_date",
        "first_punch_time",
        "last_punch_date",
        "last_punch_time",
        "confidence",
        "status",
        "detection_note",
        "has_conflict",
        "conflict_reason",
        "reviewed_by",
        "reviewed_at",
        "updated_at",
    ]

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
                fields=update_fields,
                batch_size=500,
            )

    created_count = len(
        suggestions_to_create
    )

    updated_count = len(
        suggestions_to_update
    )

    return {
        "created": created_count,
        "updated": updated_count,
        "skipped": skipped_count,
        "eligible_employees": (
            len(employees)
        ),
        "matched_default": (
            matched_default_count
        ),
        "assignment_exists": (
            assignment_exists_count
        ),
        "insufficient_match": (
            insufficient_match_count
        ),
        "ambiguous_match": (
            ambiguous_match_count
        ),
        "first_punch_only": (
            first_punch_only_count
        ),
        "approved_suggestions_skipped": (
            approved_suggestion_count
        ),
        "rejected_suggestions_skipped": (
            rejected_suggestion_count
        ),
        "start_date": str(
            start_date
        ),
        "end_date": str(
            end_date
        ),
        "message": (
            f"Suggestion sync completed. "
            f"{created_count} new suggestion(s) created, "
            f"{updated_count} pending suggestion(s) refreshed, "
            f"{matched_default_count} attendance date(s) matched "
            f"the permanent/default Shift, "
            f"{assignment_exists_count} date(s) already had "
            f"a one-day Shift assignment, "
            f"{first_punch_only_count} date(s) were evaluated "
            f"using only the first punch, "
            f"{ambiguous_match_count} date(s) had ambiguous "
            f"Shift matches, "
            f"{insufficient_match_count} date(s) had no clear "
            f"Shift match, and "
            f"{skipped_count} date(s) were skipped."
        ),
    }