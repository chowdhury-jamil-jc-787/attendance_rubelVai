from django.urls import path

from .views import (
    # ========================================================
    # SALARY LIST / GENERATION
    # ========================================================
    salary_list,
    salary_generate,
    salary_export_pdf,

    # ========================================================
    # SALARY DETAIL / EDIT
    # ========================================================
    salary_detail,
    salary_update_suggestion_override,
    salary_update_deduction_decision,
    salary_update_final_salary,
    salary_update_adjustment,
    salary_delete_adjustment,

    # ========================================================
    # ATTENDANCE REVIEW
    # ========================================================
    salary_attendance_review,
    salary_bulk_attendance_approve,

    # ========================================================
    # SALARY CALCULATION REVIEW
    # ========================================================
    salary_calculation_review,
    salary_bulk_calculation_approve,

    # ========================================================
    # FINAL SALARY APPROVAL / BULK MAINTENANCE
    # ========================================================
    salary_approve,
    salary_bulk_final_approve,
    salary_bulk_force_final_approve,
    salary_bulk_unlock,
    salary_unlock,
    salary_delete,

    # ========================================================
    # MONTHLY PAYROLL BATCH
    # ========================================================
    payroll_batch_approve,
    payroll_wallet_post,
    payroll_batch_close,
    payroll_batch_reopen,

    # ========================================================
    # EMPLOYEE SALARY SETUP
    # ========================================================
    employee_salary_list,
    employee_salary_create,
    employee_salary_update,
    employee_salary_delete,
    employee_salary_bulk_action,
    employee_salary_setup_review,

    # ========================================================
    # EMPLOYEE WALLET
    # ========================================================
    employee_wallet_list,
    employee_wallet_detail,
    employee_wallet_transaction_create,

    # ========================================================
    # COMPANY WALLET
    # ========================================================
    company_wallet_dashboard,
    company_wallet_transaction_create,
)


urlpatterns = [

    # ========================================================
    # SALARY LIST / GENERATION
    # ========================================================

    path(
        '',
        salary_list,
        name='salary_list',
    ),

    path(
        'generate/',
        salary_generate,
        name='salary_generate',
    ),


    path(
        'export/pdf/',
        salary_export_pdf,
        name='salary_export_pdf',
    ),


    # ========================================================
    # BULK MONTHLY WORKFLOW
    #
    # IMPORTANT:
    # Keep all bulk routes ABOVE <int:salary_id>/ routes.
    # ========================================================

    # --------------------------------------------------------
    # BULK ATTENDANCE APPROVAL
    # --------------------------------------------------------

    path(
        'bulk/attendance-approve/',
        salary_bulk_attendance_approve,
        name='salary_bulk_attendance_approve',
    ),

    # --------------------------------------------------------
    # BULK CALCULATION APPROVAL
    # --------------------------------------------------------

    path(
        'bulk/calculation-approve/',
        salary_bulk_calculation_approve,
        name='salary_bulk_calculation_approve',
    ),

    # --------------------------------------------------------
    # BULK FINAL SALARY APPROVAL
    #
    # Normal Admin workflow:
    # Attendance Approved
    # -> Calculation Approved
    # -> Final Salary Approved
    # -> Employee Wallet Credited Automatically
    # --------------------------------------------------------

    path(
        'bulk/final-approve/',
        salary_bulk_final_approve,
        name='salary_bulk_final_approve',
    ),

    # --------------------------------------------------------
    # SUPER ADMIN FORCE FINAL APPROVAL
    #
    # This is intentionally separate from normal approval.
    #
    # It can force selected salary sheets through the final
    # approval workflow when the authorized Super Admin
    # supplies the required reason.
    #
    # The approved final salary is credited to the employee
    # wallet automatically inside the force-approval workflow.
    # --------------------------------------------------------

    path(
        'bulk/force-final-approve/',
        salary_bulk_force_final_approve,
        name='salary_bulk_force_final_approve',
    ),

    # --------------------------------------------------------
    # BULK SALARY UNLOCK
    #
    # Supports:
    # - selected approved salaries
    # - unlock_all=1 for all approved salaries in the month
    #
    # Existing salary wallet credit is safely reversed by the
    # unlock service before the salary returns to Draft.
    # --------------------------------------------------------

    path(
        'bulk/unlock/',
        salary_bulk_unlock,
        name='salary_bulk_unlock',
    ),


    # ========================================================
    # PAYROLL BATCH WORKFLOW
    # ========================================================

    path(
        'payroll-batch/<int:batch_id>/approve/',
        payroll_batch_approve,
        name='payroll_batch_approve',
    ),

    # --------------------------------------------------------
    # BACKWARD-COMPATIBLE WALLET POST ROUTE
    #
    # New final salary approval credits employee wallets
    # automatically. Keep this route only for older/catch-up
    # payroll records that may still require reconciliation.
    # --------------------------------------------------------

    path(
        'payroll-batch/<int:batch_id>/wallet-post/',
        payroll_wallet_post,
        name='payroll_wallet_post',
    ),

    path(
        'payroll-batch/<int:batch_id>/close/',
        payroll_batch_close,
        name='payroll_batch_close',
    ),

    path(
        'payroll-batch/<int:batch_id>/reopen/',
        payroll_batch_reopen,
        name='payroll_batch_reopen',
    ),


    # ========================================================
    # EMPLOYEE SALARY SETUP
    #
    # Keep employee-salary routes before <int:salary_id>/
    # ========================================================

    path(
        'employee-salary/',
        employee_salary_list,
        name='employee_salary_list',
    ),

    path(
        'employee-salary/create/',
        employee_salary_create,
        name='employee_salary_create',
    ),

    path(
        'employee-salary/bulk-action/',
        employee_salary_bulk_action,
        name='employee_salary_bulk_action',
    ),

    path(
        'employee-salary/<int:pk>/review/',
        employee_salary_setup_review,
        name='employee_salary_setup_review',
    ),

    path(
        'employee-salary/<int:pk>/edit/',
        employee_salary_update,
        name='employee_salary_update',
    ),

    path(
        'employee-salary/<int:pk>/delete/',
        employee_salary_delete,
        name='employee_salary_delete',
    ),


    # ========================================================
    # EMPLOYEE WALLET
    #
    # Put transaction route before <int:employee_id>/
    # ========================================================

    path(
        'wallets/',
        employee_wallet_list,
        name='employee_wallet_list',
    ),

    path(
        'wallets/transaction/',
        employee_wallet_transaction_create,
        name='employee_wallet_transaction_create',
    ),

    path(
        'wallets/<int:employee_id>/transaction/',
        employee_wallet_transaction_create,
        name='employee_wallet_transaction_create_for_employee',
    ),

    path(
        'wallets/<int:employee_id>/',
        employee_wallet_detail,
        name='employee_wallet_detail',
    ),


    # ========================================================
    # COMPANY WALLET
    # ========================================================

    path(
        'company-wallet/',
        company_wallet_dashboard,
        name='company_wallet_dashboard',
    ),

    path(
        'company-wallet/transaction/',
        company_wallet_transaction_create,
        name='company_wallet_transaction_create',
    ),


    # ========================================================
    # INDIVIDUAL SALARY DETAIL
    #
    # Generic <int:salary_id>/ MUST stay near the bottom.
    # ========================================================

    path(
        '<int:salary_id>/',
        salary_detail,
        name='salary_detail',
    ),


    # --------------------------------------------------------
    # ATTENDANCE REVIEW
    # --------------------------------------------------------

    path(
        '<int:salary_id>/attendance-review/',
        salary_attendance_review,
        name='salary_attendance_review',
    ),


    # --------------------------------------------------------
    # DEDUCTION / OVERRIDE
    # --------------------------------------------------------

    path(
        '<int:salary_id>/deduction-decision/',
        salary_update_deduction_decision,
        name='salary_update_deduction_decision',
    ),

    path(
        '<int:salary_id>/suggestion-override/',
        salary_update_suggestion_override,
        name='salary_update_suggestion_override',
    ),

    path(
        '<int:salary_id>/final-salary/',
        salary_update_final_salary,
        name='salary_update_final_salary',
    ),


    # --------------------------------------------------------
    # ADJUSTMENT
    # --------------------------------------------------------

    path(
        '<int:salary_id>/adjustment/',
        salary_update_adjustment,
        name='salary_update_adjustment',
    ),

    path(
        '<int:salary_id>/adjustment/<int:adjustment_id>/delete/',
        salary_delete_adjustment,
        name='salary_delete_adjustment',
    ),


    # --------------------------------------------------------
    # CALCULATION REVIEW
    # --------------------------------------------------------

    path(
        '<int:salary_id>/calculation-review/',
        salary_calculation_review,
        name='salary_calculation_review',
    ),


    # --------------------------------------------------------
    # FINAL APPROVAL / UNLOCK / DELETE
    # --------------------------------------------------------

    path(
        '<int:salary_id>/approve/',
        salary_approve,
        name='salary_approve',
    ),

    path(
        '<int:salary_id>/unlock/',
        salary_unlock,
        name='salary_unlock',
    ),

    path(
        '<int:salary_id>/delete/',
        salary_delete,
        name='salary_delete',
    ),
]