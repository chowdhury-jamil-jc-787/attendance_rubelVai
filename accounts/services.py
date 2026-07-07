import re

from django.db import transaction, connection
from django.db.models import Min

from attendance.models import Attendance
from accounts.models import (
    AttendanceUserMap,
    AttendanceUserSuggestion,
    UNKNOWN_DEVICE_ID,
)


def normalize_device_id(device_id):
    """
    deviceid can be NULL/empty from attendance table.
    For DB uniqueness, always convert missing deviceid to UNKNOWN_DEVICE.
    """
    if device_id is None:
        return UNKNOWN_DEVICE_ID

    device_id = str(device_id).strip()

    if not device_id:
        return UNKNOWN_DEVICE_ID

    return device_id


def make_username_from_machine_name(machine_name, enrollid, device_id=None):
    username = machine_name.strip().lower() if machine_name else ''
    username = re.sub(r'[^a-z0-9]+', '_', username)
    username = username.strip('_')

    if not username:
        username = f"emp_{enrollid}"

    # Same enrollid/name can exist in different devices, so keep username safer.
    if device_id and device_id != UNKNOWN_DEVICE_ID:
        safe_device = str(device_id).strip().lower()
        safe_device = re.sub(r'[^a-z0-9]+', '_', safe_device)
        safe_device = safe_device.strip('_')

        if safe_device and not username.endswith(f"_{safe_device}"):
            username = f"{username}_{safe_device}"

    return username


def get_attendance_table_name():
    return Attendance._meta.db_table


def fetch_attendance_users_grouped_by_device_and_enrollid():
    """
    Fetch unique attendance users by deviceid + enrollid.

    enrollid alone is not unique.
    deviceid can be NULL, so NULL/empty deviceid will become UNKNOWN_DEVICE.
    Uses raw SQL because deviceid may exist in DB table but not in Attendance model fields.
    """
    table_name = get_attendance_table_name()

    with connection.cursor() as cursor:
        cursor.execute(f"""
            SELECT
                COALESCE(NULLIF(TRIM(CAST(deviceid AS CHAR)), ''), %s) AS normalized_device_id,
                enrollid,
                MIN(id) AS first_id
            FROM `{table_name}`
            WHERE enrollid IS NOT NULL
            GROUP BY
                COALESCE(NULLIF(TRIM(CAST(deviceid AS CHAR)), ''), %s),
                enrollid
            ORDER BY
                normalized_device_id,
                enrollid
        """, [UNKNOWN_DEVICE_ID, UNKNOWN_DEVICE_ID])

        rows = cursor.fetchall()

    attendance_users = []

    for row in rows:
        attendance_users.append({
            "device_id": normalize_device_id(row[0]),
            "enrollid": row[1],
            "first_id": row[2],
        })

    return attendance_users


def get_attendance_row_by_id(row_id):
    if not row_id:
        return None

    return Attendance.objects.filter(id=row_id).first()


def sync_attendance_user_suggestions_from_db():
    """
    This sync does NOT create Django users directly.

    Correct unique employee identity:
        device_id + enrollid

    Why:
        - enrollid can be duplicated across different devices
        - deviceid can be NULL, so NULL/empty deviceid becomes UNKNOWN_DEVICE
        - duplicate check must use device_id + enrollid, not enrollid alone
    """

    attendance_users = fetch_attendance_users_grouped_by_device_and_enrollid()

    created_count = 0
    skipped_count = 0
    existing_user_count = 0
    existing_suggestion_count = 0
    repaired_count = 0

    for item in attendance_users:
        device_id = normalize_device_id(item["device_id"])
        enrollid = item["enrollid"]
        first_id = item["first_id"]

        with transaction.atomic():
            first_row = get_attendance_row_by_id(first_id)

            machine_name = (
                first_row.name.strip()
                if first_row and first_row.name
                else f"emp_{enrollid}"
            )

            # IMPORTANT:
            # Check by device_id + enrollid.
            # Do not check enrollid alone.
            already_user = AttendanceUserMap.objects.filter(
                device_id=device_id,
                enrollid=enrollid
            ).exists()

            if already_user:
                existing_user_count += 1
                skipped_count += 1
                continue

            existing_suggestion = AttendanceUserSuggestion.objects.filter(
                device_id=device_id,
                enrollid=enrollid
            ).first()

            suggested_username = make_username_from_machine_name(
                machine_name=machine_name,
                enrollid=enrollid,
                device_id=device_id,
            )

            if existing_suggestion:
                suggestion_updated = False

                if existing_suggestion.device_id != device_id:
                    existing_suggestion.device_id = device_id
                    suggestion_updated = True

                if existing_suggestion.machine_name != machine_name:
                    existing_suggestion.machine_name = machine_name
                    suggestion_updated = True

                if not existing_suggestion.suggested_username:
                    existing_suggestion.suggested_username = suggested_username
                    suggestion_updated = True

                if existing_suggestion.status == "removed":
                    existing_suggestion.status = "pending"
                    suggestion_updated = True

                if suggestion_updated:
                    existing_suggestion.save()
                    repaired_count += 1
                else:
                    existing_suggestion_count += 1
                    skipped_count += 1

                continue

            AttendanceUserSuggestion.objects.create(
                device_id=device_id,
                enrollid=enrollid,
                machine_name=machine_name,
                suggested_username=suggested_username,
                status="pending"
            )

            created_count += 1

    return {
        "created": created_count,
        "skipped": skipped_count,
        "repaired": repaired_count,
        "existing_users": existing_user_count,
        "existing_suggestions": existing_suggestion_count,
    }


def sync_attendance_users_from_db():
    """
    Backward-compatible function name.

    Existing views may still call sync_attendance_users_from_db().
    This now redirects to suggestion sync instead of creating users directly.
    """

    return sync_attendance_user_suggestions_from_db()