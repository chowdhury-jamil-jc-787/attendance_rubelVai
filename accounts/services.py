import re

from django.db import transaction
from django.db.models import Min

from attendance.models import Attendance
from accounts.models import AttendanceUserMap, AttendanceUserSuggestion


def make_username_from_machine_name(machine_name, enrollid):
    username = machine_name.strip().lower()
    username = re.sub(r'[^a-z0-9]+', '_', username)
    username = username.strip('_')

    if not username:
        username = f"emp_{enrollid}"

    return username


def sync_attendance_user_suggestions_from_db():
    """
    This sync does NOT create Django users directly.

    It checks attendance machine users and creates pending suggestions only.
    Super Admin will later approve/remove suggestions from the suggestion page.
    """

    attendance_users = (
        Attendance.objects
        .values("enrollid")
        .annotate(first_id=Min("id"))
        .order_by("enrollid")
    )

    created_count = 0
    skipped_count = 0
    existing_user_count = 0
    existing_suggestion_count = 0
    repaired_count = 0

    for item in attendance_users:
        enrollid = item["enrollid"]

        with transaction.atomic():
            first_row = Attendance.objects.filter(id=item["first_id"]).first()
            machine_name = first_row.name.strip() if first_row and first_row.name else f"emp_{enrollid}"

            already_user = AttendanceUserMap.objects.filter(enrollid=enrollid).exists()

            if already_user:
                existing_user_count += 1
                skipped_count += 1
                continue

            existing_suggestion = AttendanceUserSuggestion.objects.filter(enrollid=enrollid).first()

            if existing_suggestion:
                suggestion_updated = False

                if existing_suggestion.machine_name != machine_name:
                    existing_suggestion.machine_name = machine_name
                    suggestion_updated = True

                if not existing_suggestion.suggested_username:
                    existing_suggestion.suggested_username = make_username_from_machine_name(machine_name, enrollid)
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

            suggested_username = make_username_from_machine_name(machine_name, enrollid)

            AttendanceUserSuggestion.objects.create(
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

    Your existing views may still call sync_attendance_users_from_db().
    So this function now redirects to suggestion sync instead of creating users.
    """

    return sync_attendance_user_suggestions_from_db()