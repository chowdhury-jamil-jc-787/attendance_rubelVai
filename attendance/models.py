from django.db import models


class Attendance(models.Model):
    id = models.AutoField(
        primary_key=True
    )

    enrollid = models.IntegerField()

    name = models.CharField(
        max_length=255
    )

    date = models.DateField()

    time = models.TimeField()

    class Meta:
        db_table = "attendances"

        managed = False

        permissions = [
            (
                "view_attendance_management",
                "Can view attendance management",
            ),
            (
                "view_employee_attendance_detail",
                "Can view employee attendance detail",
            ),
            (
                "export_attendance_excel",
                "Can export attendance to Excel",
            ),
            (
                "export_attendance_pdf",
                "Can export attendance to PDF",
            ),
            (
                "correct_attendance_from_salary_sheets",
                "Can correct attendance from Salary Sheets",
            ),
        ]

    def __str__(self):
        return (
            f"{self.name} - "
            f"{self.date} "
            f"{self.time}"
        )