from django.urls import path

from .views import (
    attendance_list,
    attendance_export_excel,
    attendance_export_pdf,
    employee_attendance_detail,
    attendance_salary_correction,
)


urlpatterns = [

    # ========================================================
    # ATTENDANCE LIST
    # ========================================================

    path(
        "",
        attendance_list,
        name="attendance_list",
    ),


    # ========================================================
    # SALARY SHEETS ATTENDANCE CORRECTION
    #
    # Used by the Salary Sheets workflow popup to:
    #
    # - inspect the employee's attendance for a problem date
    # - add a missing attendance punch safely
    # - complete an incomplete attendance day
    # - return JSON so salary can be recalculated immediately
    #
    # This route must stay before the generic employee detail
    # route for clear URL organization.
    # ========================================================

    path(
        "salary-correction/",
        attendance_salary_correction,
        name="attendance_salary_correction",
    ),


    # ========================================================
    # EXPORT
    # ========================================================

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


    # ========================================================
    # EMPLOYEE ATTENDANCE DETAIL
    # ========================================================

    path(
        "employee/<int:enrollid>/",
        employee_attendance_detail,
        name="employee_attendance_detail",
    ),
]