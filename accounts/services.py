import re

from django.db import connection, transaction

from attendance.models import Attendance
from accounts.models import (
    AttendanceUserMap,
    AttendanceUserSuggestion,
    UNKNOWN_DEVICE_ID,
)


def normalize_device_id(device_id):
    """
    Convert a null, empty, or whitespace-only device ID to
    UNKNOWN_DEVICE_ID.

    Attendance-machine employee identity:

        device_id + enrollid
    """
    if device_id is None:
        return UNKNOWN_DEVICE_ID

    normalized_device_id = str(
        device_id
    ).strip()

    return (
        normalized_device_id
        or UNKNOWN_DEVICE_ID
    )


def make_username_from_machine_name(
    machine_name,
    enrollid,
    device_id=None,
):
    """
    Create a safe suggested username from the attendance-machine name.

    The device ID is appended because the same employee name or enroll ID
    can exist on multiple attendance devices.
    """
    username = str(
        machine_name or ""
    ).strip().lower()

    username = re.sub(
        r"[^a-z0-9]+",
        "_",
        username,
    ).strip("_")

    if not username:
        username = f"emp_{enrollid}"

    normalized_device_id = normalize_device_id(
        device_id
    )

    if (
        normalized_device_id
        != UNKNOWN_DEVICE_ID
    ):
        safe_device = re.sub(
            r"[^a-z0-9]+",
            "_",
            normalized_device_id.lower(),
        ).strip("_")

        if (
            safe_device
            and not username.endswith(
                f"_{safe_device}"
            )
        ):
            username = (
                f"{username}_{safe_device}"
            )

    return username[:150]


def get_attendance_table_name():
    """
    Return the existing unmanaged attendance database table name.

    The Attendance model must remain unchanged because its database table
    is managed outside Django.
    """
    return Attendance._meta.db_table


def fetch_attendance_users_grouped_by_device_and_enrollid():
    """
    Fetch unique attendance employees using:

        normalized device_id + enrollid

    Raw SQL is required because the existing attendance table contains
    deviceid, while the unmanaged Attendance model intentionally does not
    declare that field.
    """
    table_name = get_attendance_table_name()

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
                    MIN(id) AS first_id
                FROM `{table_name}`
                WHERE enrollid IS NOT NULL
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
                    enrollid
                ORDER BY
                    normalized_device_id,
                    enrollid
            """,
            [
                UNKNOWN_DEVICE_ID,
                UNKNOWN_DEVICE_ID,
            ],
        )

        rows = cursor.fetchall()

    attendance_users = []

    for (
        raw_device_id,
        enrollid,
        first_id,
    ) in rows:
        if enrollid is None:
            continue

        attendance_users.append({
            "device_id": normalize_device_id(
                raw_device_id
            ),
            "enrollid": enrollid,
            "first_id": first_id,
        })

    return attendance_users


def get_attendance_row_by_id(row_id):
    """
    Return one row from the unmanaged attendance table.
    """
    if not row_id:
        return None

    return (
        Attendance.objects
        .filter(id=row_id)
        .first()
    )


def get_machine_name(
    attendance_row,
    enrollid,
):
    """
    Resolve a usable machine/employee name from an attendance row.
    """
    if (
        attendance_row
        and attendance_row.name
    ):
        machine_name = str(
            attendance_row.name
        ).strip()

        if machine_name:
            return machine_name

    return f"emp_{enrollid}"


def restore_suggestion_to_pending(
    suggestion,
    device_id,
    machine_name,
    suggested_username,
):
    """
    Restore an existing user suggestion to pending when no mapped user
    currently exists.

    The selected Shift is not removed. This allows an earlier selected
    default Shift to remain available for review, while the approval view
    still requires the administrator to submit a valid active Shift.
    """
    update_fields = []

    if (
        suggestion.device_id
        != device_id
    ):
        suggestion.device_id = device_id
        update_fields.append(
            "device_id"
        )

    if (
        suggestion.machine_name
        != machine_name
    ):
        suggestion.machine_name = (
            machine_name
        )

        update_fields.append(
            "machine_name"
        )

    if (
        not suggestion.suggested_username
        or suggestion.suggested_username
        != suggested_username
        or suggestion.status
        != AttendanceUserSuggestion.STATUS_PENDING
    ):
        suggestion.suggested_username = (
            suggested_username
        )

        update_fields.append(
            "suggested_username"
        )

    if (
        suggestion.status
        != AttendanceUserSuggestion.STATUS_PENDING
    ):
        suggestion.status = (
            AttendanceUserSuggestion.STATUS_PENDING
        )

        update_fields.append(
            "status"
        )

    if (
        suggestion.created_user_id
        is not None
    ):
        suggestion.created_user = None

        update_fields.append(
            "created_user"
        )

    if (
        suggestion.reviewed_by_id
        is not None
    ):
        suggestion.reviewed_by = None

        update_fields.append(
            "reviewed_by"
        )

    if (
        suggestion.reviewed_at
        is not None
    ):
        suggestion.reviewed_at = None

        update_fields.append(
            "reviewed_at"
        )

    update_fields = list(
        dict.fromkeys(
            update_fields
        )
    )

    if update_fields:
        suggestion.save(
            update_fields=update_fields
        )

        return True

    return False


def sync_attendance_user_suggestions_from_db():
    """
    Synchronize attendance-machine employees into user suggestions.

    This function does not create Django users directly.

    Unique attendance employee identity:

        normalized device_id + enrollid

    Workflow:

    1. Skip the attendance employee when a matching AttendanceUserMap
       already exists.

    2. Create a pending AttendanceUserSuggestion when no mapped user and
       no suggestion exist.

    3. Restore an old approved or removed suggestion to pending when its
       mapped user no longer exists.

    4. Clear old user/reviewer references when restoring to pending.

    5. Preserve an existing exact suggestion.shift value. Approval still
       validates that the submitted Shift is active.
    """
    attendance_users = (
        fetch_attendance_users_grouped_by_device_and_enrollid()
    )

    created_count = 0
    skipped_count = 0
    existing_user_count = 0
    existing_suggestion_count = 0
    repaired_count = 0

    for item in attendance_users:
        device_id = normalize_device_id(
            item["device_id"]
        )

        enrollid = item["enrollid"]
        first_id = item["first_id"]

        with transaction.atomic():
            first_row = (
                get_attendance_row_by_id(
                    first_id
                )
            )

            machine_name = get_machine_name(
                attendance_row=first_row,
                enrollid=enrollid,
            )

            mapped_user_exists = (
                AttendanceUserMap.objects
                .filter(
                    device_id=device_id,
                    enrollid=enrollid,
                )
                .exists()
            )

            if mapped_user_exists:
                existing_user_count += 1
                skipped_count += 1
                continue

            suggested_username = (
                make_username_from_machine_name(
                    machine_name=machine_name,
                    enrollid=enrollid,
                    device_id=device_id,
                )
            )

            existing_suggestion = (
                AttendanceUserSuggestion.objects
                .select_related(
                    "shift",
                    "created_user",
                    "reviewed_by",
                )
                .filter(
                    device_id=device_id,
                    enrollid=enrollid,
                )
                .order_by("-id")
                .first()
            )

            if existing_suggestion:
                was_repaired = (
                    restore_suggestion_to_pending(
                        suggestion=(
                            existing_suggestion
                        ),
                        device_id=device_id,
                        machine_name=machine_name,
                        suggested_username=(
                            suggested_username
                        ),
                    )
                )

                if was_repaired:
                    repaired_count += 1
                else:
                    existing_suggestion_count += 1
                    skipped_count += 1

                continue

            AttendanceUserSuggestion.objects.create(
                device_id=device_id,
                enrollid=enrollid,
                machine_name=machine_name,
                suggested_username=(
                    suggested_username
                ),
                status=(
                    AttendanceUserSuggestion
                    .STATUS_PENDING
                ),
                shift=None,
                shift_category=None,
            )

            created_count += 1

    return {
        "created": created_count,
        "skipped": skipped_count,
        "repaired": repaired_count,
        "existing_users": (
            existing_user_count
        ),
        "existing_suggestions": (
            existing_suggestion_count
        ),
    }


def sync_attendance_users_from_db():
    """
    Backward-compatible service name.

    Existing views may continue calling this function. It creates or
    restores pending user suggestions instead of directly creating users.
    """
    return (
        sync_attendance_user_suggestions_from_db()
    )