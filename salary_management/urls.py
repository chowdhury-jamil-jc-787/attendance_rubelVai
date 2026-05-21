from django.urls import path
from .views import (
    salary_list,
    salary_generate,
    salary_detail,
    salary_update_suggestion_override,
    salary_update_final_salary,
    salary_update_adjustment,
    salary_delete_adjustment,
    salary_approve,
    salary_unlock,

    employee_salary_list,
    employee_salary_create,
    employee_salary_update,
)

urlpatterns = [
    path('', salary_list, name='salary_list'),
    path('generate/', salary_generate, name='salary_generate'),

    path('<int:salary_id>/', salary_detail, name='salary_detail'),
    path('<int:salary_id>/suggestion-override/', salary_update_suggestion_override, name='salary_update_suggestion_override'),
    path('<int:salary_id>/final-salary/', salary_update_final_salary, name='salary_update_final_salary'),
    path('<int:salary_id>/adjustment/', salary_update_adjustment, name='salary_update_adjustment'),
    path('<int:salary_id>/adjustment/<int:adjustment_id>/delete/', salary_delete_adjustment, name='salary_delete_adjustment'),
    path('<int:salary_id>/approve/', salary_approve, name='salary_approve'),
    path('<int:salary_id>/unlock/', salary_unlock, name='salary_unlock'),

    path('employee-salary/', employee_salary_list, name='employee_salary_list'),
    path('employee-salary/create/', employee_salary_create, name='employee_salary_create'),
    path('employee-salary/<int:pk>/edit/', employee_salary_update, name='employee_salary_update'),
]