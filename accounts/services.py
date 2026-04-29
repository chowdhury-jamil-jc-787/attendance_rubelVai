from django.contrib.auth.models import User, Group
from django.db import transaction
from django.db.models import Min

from attendance.models import Attendance
from accounts.models import AttendanceUserMap
from profiles.models import Profile


def sync_attendance_users_from_db():
    default_password = "12345678"
    employee_group, _ = Group.objects.get_or_create(name="Employee")

    attendance_users = (
        Attendance.objects
        .values("enrollid")
        .annotate(first_id=Min("id"))
        .order_by("enrollid")
    )

    created_count = 0
    skipped_count = 0
    repaired_count = 0

    for item in attendance_users:
        enrollid = item["enrollid"]

        with transaction.atomic():
            first_row = Attendance.objects.filter(id=item["first_id"]).first()
            machine_name = first_row.name.strip() if first_row and first_row.name else f"emp_{enrollid}"

            attendance_map = AttendanceUserMap.objects.select_related('user').filter(enrollid=enrollid).first()

            if attendance_map:
                user = attendance_map.user

                if not user.groups.filter(id=employee_group.id).exists():
                    user.groups.add(employee_group)

                profile, profile_created = Profile.objects.get_or_create(
                    user=user,
                    defaults={
                        'enrollid': enrollid,
                        'machine_name': machine_name,
                        'is_active': True,
                    }
                )

                updated = False

                if attendance_map.machine_name != machine_name:
                    attendance_map.machine_name = machine_name
                    updated = True

                if attendance_map.default_password != default_password:
                    attendance_map.default_password = default_password
                    updated = True

                if attendance_map.is_synced is not True:
                    attendance_map.is_synced = True
                    updated = True

                if updated:
                    attendance_map.save()

                profile_updated = False

                if profile.enrollid != enrollid:
                    profile.enrollid = enrollid
                    profile_updated = True

                if not profile.machine_name:
                    profile.machine_name = machine_name
                    profile_updated = True

                if profile.is_active is not True:
                    profile.is_active = True
                    profile_updated = True

                if profile_updated:
                    profile.save()

                if profile_created or updated or profile_updated:
                    repaired_count += 1
                else:
                    skipped_count += 1

                continue

            base_username = f"emp_{enrollid}"
            username = base_username
            suffix = 1

            while User.objects.filter(username=username).exists():
                username = f"{base_username}_{suffix}"
                suffix += 1

            user = User.objects.create_user(
                username=username,
                password=default_password,
                first_name=machine_name
            )
            user.groups.add(employee_group)

            AttendanceUserMap.objects.create(
                user=user,
                enrollid=enrollid,
                machine_name=machine_name,
                default_password=default_password,
                is_synced=True
            )

            Profile.objects.create(
                user=user,
                enrollid=enrollid,
                machine_name=machine_name,
                is_active=True
            )

            created_count += 1

    return {
        "created": created_count,
        "skipped": skipped_count,
        "repaired": repaired_count,
    } 