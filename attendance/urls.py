from django.urls import path

from .views import (
    attendance_list,
    attendance_export_excel,
    attendance_export_pdf,
    employee_attendance_detail,
)

urlpatterns = [
    path(
        "",
        attendance_list,
        name="attendance_list",
    ),

    # Export
    path(
        "export/excel/",
        attendance_export_excel,
        name="attendance_export_excel",
    ),
    path(
        "export/pdf/",
        attendance_export_pdf,
        name="attendance_export_pdf",
    ),

    # Employee detail
    path(
        "employee/<int:enrollid>/",
        employee_attendance_detail,
        name="employee_attendance_detail",
    ),
]