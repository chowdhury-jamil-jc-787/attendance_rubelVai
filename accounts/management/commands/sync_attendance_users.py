from django.core.management.base import BaseCommand
from django.contrib.auth.models import User, Group
from django.db.models import Min

from attendance.models import Attendance
from accounts.models import AttendanceUserMap


class Command(BaseCommand):
    help = "Detect new enrollid from attendance table and auto create auth users"

    def handle(self, *args, **kwargs):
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

        for item in attendance_users:
            enrollid = item["enrollid"]

            if AttendanceUserMap.objects.filter(enrollid=enrollid).exists():
                skipped_count += 1
                continue

            first_row = Attendance.objects.filter(id=item["first_id"]).first()
            machine_name = first_row.name.strip() if first_row and first_row.name else f"emp_{enrollid}"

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

            created_count += 1
            self.stdout.write(self.style.SUCCESS(
                f"Created user: {username} for enrollid: {enrollid}"
            ))

        self.stdout.write(self.style.WARNING(
            f"Done. Created: {created_count}, Skipped: {skipped_count}"
        ))