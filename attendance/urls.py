from django.urls import path
from .views import (
    attendance_list,
    attendance_export_csv,
    attendance_export_excel,
    employee_attendance_detail,
)

urlpatterns = [
    path('', attendance_list, name='attendance_list'),
    path('export/csv/', attendance_export_csv, name='attendance_export_csv'),
    path('export/excel/', attendance_export_excel, name='attendance_export_excel'),
    path('employee/<int:enrollid>/', employee_attendance_detail, name='employee_attendance_detail'),
]