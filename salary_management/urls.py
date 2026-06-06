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
    salary_delete,

    employee_salary_list,
    employee_salary_create,
    employee_salary_update,
    employee_salary_delete,
    employee_salary_bulk_action,

    employee_wallet_list,
    employee_wallet_detail,
    employee_wallet_transaction_create,

    company_wallet_dashboard,
    company_wallet_transaction_create,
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
    path('<int:salary_id>/delete/', salary_delete, name='salary_delete'),

    path('employee-salary/', employee_salary_list, name='employee_salary_list'),
    path('employee-salary/create/', employee_salary_create, name='employee_salary_create'),
    path('employee-salary/<int:pk>/edit/', employee_salary_update, name='employee_salary_update'),
    path('employee-salary/<int:pk>/delete/', employee_salary_delete, name='employee_salary_delete'),
    path('employee-salary/bulk-action/', employee_salary_bulk_action, name='employee_salary_bulk_action'),

    path('wallets/', employee_wallet_list, name='employee_wallet_list'),
    path('wallets/<int:employee_id>/', employee_wallet_detail, name='employee_wallet_detail'),
    path('wallets/transaction/', employee_wallet_transaction_create, name='employee_wallet_transaction_create'),
    path('wallets/<int:employee_id>/transaction/', employee_wallet_transaction_create, name='employee_wallet_transaction_create_for_employee'),

    path('company-wallet/', company_wallet_dashboard, name='company_wallet_dashboard'),
    path('company-wallet/transaction/', company_wallet_transaction_create, name='company_wallet_transaction_create'),
]