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
    Convert a NULL or empty device ID to UNKNOWN_DEVICE_ID.

    The unique attendance employee identity is:

        device_id + enrollid
    """
    if device_id is None:
        return UNKNOWN_DEVICE_ID

    device_id = str(device_id).strip()

    if not device_id:
        return UNKNOWN_DEVICE_ID

    return device_id


def make_username_from_machine_name(
    machine_name,
    enrollid,
    device_id=None
):
    """
    Create a safe suggested username from the attendance-machine name.

    The device ID is appended because the same enroll ID or employee name
    can exist on multiple attendance devices.
    """
    username = (
        machine_name.strip().lower()
        if machine_name
        else ""
    )

    username = re.sub(
        r"[^a-z0-9]+",
        "_",
        username
    )

    username = username.strip("_")

    if not username:
        username = f"emp_{enrollid}"

    normalized_device_id = normalize_device_id(
        device_id
    )

    if (
        normalized_device_id
        and normalized_device_id != UNKNOWN_DEVICE_ID
    ):
        safe_device = (
            str(normalized_device_id)
            .strip()
            .lower()
        )

        safe_device = re.sub(
            r"[^a-z0-9]+",
            "_",
            safe_device
        )

        safe_device = safe_device.strip("_")

        if (
            safe_device
            and not username.endswith(
                f"_{safe_device}"
            )
        ):
            username = (
                f"{username}_{safe_device}"
            )

    return username


def get_attendance_table_name():
    """
    Return the actual attendance database table name.
    """
    return Attendance._meta.db_table


def fetch_attendance_users_grouped_by_device_and_enrollid():
    """
    Fetch unique attendance employees using:

        normalized device_id + enrollid

    Enroll ID alone is not unique because different attendance devices
    can contain the same enroll ID.

    NULL or empty device IDs are converted to UNKNOWN_DEVICE_ID.

    Raw SQL is used because deviceid may exist in the database table
    without being declared as a field in the Attendance Django model.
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
            ]
        )

        rows = cursor.fetchall()

    attendance_users = []

    for row in rows:
        attendance_users.append({
            "device_id": normalize_device_id(
                row[0]
            ),
            "enrollid": row[1],
            "first_id": row[2],
        })

    return attendance_users


def get_attendance_row_by_id(row_id):
    """
    Return one attendance row by its database ID.
    """
    if not row_id:
        return None

    return (
        Attendance.objects
        .filter(id=row_id)
        .first()
    )


def sync_attendance_user_suggestions_from_db():
    """
    Synchronize attendance employees into user suggestions.

    This function does not create Django users directly.

    Unique attendance employee identity:

        device_id + enrollid

    Behaviour:

    1. If a current AttendanceUserMap exists for the same device ID and
       enroll ID, the attendance employee is skipped.

    2. If no mapped user and no suggestion exist, a new pending suggestion
       is created.

    3. If no mapped user exists but an old suggestion exists with status
       approved, removed, rejected, or another non-pending status, that
       suggestion is restored to pending.

    4. Old approval and review references are cleared when the suggestion
       is restored.

    Required workflow:

        pending
           -> remove
        removed
           -> sync
        pending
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
            first_row = get_attendance_row_by_id(
                first_id
            )

            machine_name = (
                first_row.name.strip()
                if (
                    first_row
                    and first_row.name
                    and first_row.name.strip()
                )
                else f"emp_{enrollid}"
            )

            already_user = (
                AttendanceUserMap.objects
                .filter(
                    device_id=device_id,
                    enrollid=enrollid
                )
                .exists()
            )

            if already_user:
                existing_user_count += 1
                skipped_count += 1
                continue

            existing_suggestion = (
                AttendanceUserSuggestion.objects
                .filter(
                    device_id=device_id,
                    enrollid=enrollid
                )
                .order_by("-id")
                .first()
            )

            suggested_username = (
                make_username_from_machine_name(
                    machine_name=machine_name,
                    enrollid=enrollid,
                    device_id=device_id,
                )
            )

            if existing_suggestion:
                update_fields = []

                if (
                    existing_suggestion.device_id
                    != device_id
                ):
                    existing_suggestion.device_id = (
                        device_id
                    )

                    update_fields.append(
                        "device_id"
                    )

                if (
                    existing_suggestion.machine_name
                    != machine_name
                ):
                    existing_suggestion.machine_name = (
                        machine_name
                    )

                    update_fields.append(
                        "machine_name"
                    )

                if (
                    not existing_suggestion.suggested_username
                    or existing_suggestion.status
                    != "pending"
                ):
                    existing_suggestion.suggested_username = (
                        suggested_username
                    )

                    update_fields.append(
                        "suggested_username"
                    )

                # No mapped user currently exists for this attendance
                # employee. Restore removed, approved, rejected, or any
                # other non-pending suggestion to pending.
                if (
                    existing_suggestion.status
                    != "pending"
                ):
                    existing_suggestion.status = (
                        "pending"
                    )

                    update_fields.append(
                        "status"
                    )

                # Clear the previously created user relationship.
                if (
                    existing_suggestion.created_user_id
                    is not None
                ):
                    existing_suggestion.created_user = (
                        None
                    )

                    update_fields.append(
                        "created_user"
                    )

                # Clear old review information when restoring to pending.
                if (
                    existing_suggestion.reviewed_by_id
                    is not None
                ):
                    existing_suggestion.reviewed_by = (
                        None
                    )

                    update_fields.append(
                        "reviewed_by"
                    )

                if (
                    existing_suggestion.reviewed_at
                    is not None
                ):
                    existing_suggestion.reviewed_at = (
                        None
                    )

                    update_fields.append(
                        "reviewed_at"
                    )

                update_fields = list(
                    dict.fromkeys(
                        update_fields
                    )
                )

                if update_fields:
                    existing_suggestion.save(
                        update_fields=update_fields
                    )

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
                status="pending",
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
    Backward-compatible function name.

    Existing views may still call sync_attendance_users_from_db().

    It now creates or restores user suggestions instead of directly
    creating Django users.
    """
    return (
        sync_attendance_user_suggestions_from_db()
    )