from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q, Sum, Count
from django.http import HttpResponseForbidden
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone

from attendance.decorators import permission_required_custom
from profiles.models import Factory

from .forms import (
    EmployeeSalaryForm,
    EmployeeSalarySetupApprovalForm,

    SalaryGenerateForm,

    SalaryAttendanceReviewForm,
    SalaryBulkAttendanceApprovalForm,

    SalaryDeductionDecisionForm,
    SalarySuggestionOverrideForm,
    SalaryFinalSalaryForm,

    SalaryCalculationReviewForm,
    SalaryBulkCalculationApprovalForm,

    SalaryFinalApprovalForm,
    SalaryBulkFinalApprovalForm,

    SalaryAdjustmentForm,

    PayrollBatchApprovalForm,
    PayrollWalletPostingForm,
    PayrollBatchCloseForm,
    PayrollBatchReopenForm,

    EmployeeWalletTransactionForm,
    CompanyWalletTransactionForm,

    SalaryDeleteForm,
)

from .models import (
    EmployeeSalary,
    PayrollBatch,
    MonthlySalarySheet,
    SalaryAdjustment,
    SalaryAuditLog,

    EmployeeWallet,
    EmployeeWalletTransaction,

    CompanyWalletTransaction,
)

from .services import (
    # --------------------------------------------------------
    # Generation / calculation
    # --------------------------------------------------------
    generate_salary_for_month,
    generate_salary_for_employee,
    recalculate_salary_sheet,
    get_payroll_month_summary,

    # --------------------------------------------------------
    # Attendance workflow
    # --------------------------------------------------------
    approve_salary_attendance,
    reject_salary_attendance,
    approve_ready_attendance_for_month,
    validate_salary_attendance_snapshot,

    # --------------------------------------------------------
    # Deduction / calculation workflow
    # --------------------------------------------------------
    apply_salary_deduction_decision,
    approve_salary_calculation,
    reject_salary_calculation,
    approve_ready_calculations_for_month,

    # --------------------------------------------------------
    # Final salary / payroll workflow
    # --------------------------------------------------------
    approve_salary_sheet,
    approve_payroll_batch,
    get_payroll_batch_validation,

    # --------------------------------------------------------
    # Wallet / close workflow
    # --------------------------------------------------------
    credit_salary_to_employee_wallet,
    post_payroll_batch_to_wallets,
    reconcile_payroll_batch,
    unlock_salary_sheet,
    close_payroll_batch,
    reopen_payroll_batch,

    # --------------------------------------------------------
    # Audit
    # --------------------------------------------------------
    create_salary_audit_log,

    # --------------------------------------------------------
    # Existing helpers
    # --------------------------------------------------------
    format_minutes,

    add_external_deposit,
    add_cash_payment,
    add_advance_payment,

    create_employee_wallet_transaction,
    create_company_wallet_transaction,

    get_or_create_employee_wallet,
    get_or_create_company_wallet,
)


# ============================================================
# COMMON HELPERS
# ============================================================

def is_super_admin_user(user):
    return (
        user.is_authenticated
        and (
            user.is_superuser
            or user.groups.filter(
                name='Super Admin'
            ).exists()
        )
    )


def user_has_salary_permission(
    user,
    permission_codename,
):
    """
    Super Admin always has access.

    Example:
        approve_salary_attendance
        approve_salary_calculation
        approve_payroll_batch
    """
    if is_super_admin_user(user):
        return True

    return user.has_perm(
        f'salary_management.{permission_codename}'
    )


def can_edit_salary_sheet(
    user,
    sheet,
):
    """
    Approved salary is locked.

    Even Super Admin should use the explicit Unlock workflow
    before changing an approved salary.
    """
    if sheet.status == 'approved':
        return False

    if (
        sheet.batch
        and sheet.batch.status == 'closed'
    ):
        return False

    return (
        is_super_admin_user(user)
        or user.has_perm(
            'salary_management.edit_salary'
        )
    )


def force_approve_salary_sheet(
    sheet,
    approved_by,
    reason,
    deduction_decision,
    custom_deduction_amount=None,
):
    """
    Super Admin emergency final approval for one salary sheet.

    Force approval still requires the Admin to explicitly choose the
    deduction decision before approval:

        system
            Use the salary's system deduction decision.

        no_deduction
            Use zero effective deduction.

        custom
            Use the supplied custom deduction amount.

    This intentionally bypasses the normal attendance/calculation
    approval gates, but it does NOT bypass irreversible payroll safety:

    - an already approved salary is not re-approved
    - an approved / wallet-posted / closed payroll batch is not changed
    - a salary that is already wallet credited is not changed
    - the deduction decision is saved and salary is recalculated first
    - employee wallet credit happens automatically after approval

    The salary approval and wallet credit happen inside the same
    database transaction. If wallet credit fails, the forced approval
    is rolled back.
    """
    reason = (
        reason
        or ''
    ).strip()

    if not reason:
        raise ValueError(
            'Force approval reason is required.'
        )

    if not is_super_admin_user(
        approved_by
    ):
        raise ValueError(
            'Only Super Admin can force final salary approval.'
        )

    deduction_decision = (
        deduction_decision
        or ''
    ).strip().lower()

    valid_decisions = {
        'system',
        'no_deduction',
        'custom',
    }

    if deduction_decision not in valid_decisions:
        raise ValueError(
            (
                'Choose a valid deduction decision: '
                'System Deduction, No Deduction, '
                'or Custom Deduction.'
            )
        )

    custom_amount = None

    if deduction_decision == 'custom':
        if custom_deduction_amount in [
            None,
            '',
        ]:
            raise ValueError(
                (
                    'Custom deduction amount is required '
                    'when Custom Deduction is selected.'
                )
            )

        try:
            custom_amount = Decimal(
                str(
                    custom_deduction_amount
                )
            )

        except Exception:
            raise ValueError(
                'Enter a valid custom deduction amount.'
            )

        if not custom_amount.is_finite():
            raise ValueError(
                'Enter a valid custom deduction amount.'
            )

        if custom_amount < Decimal('0.00'):
            raise ValueError(
                'Custom deduction cannot be negative.'
            )

    # Read only the batch id first so the lock order stays
    # consistent with the monthly payroll workflow:
    #
    #     batch -> salary sheet -> wallet
    #
    sheet_reference = (
        MonthlySalarySheet.objects
        .only(
            'id',
            'batch_id',
        )
        .get(
            id=sheet.id
        )
    )

    with transaction.atomic():
        locked_batch = None

        if sheet_reference.batch_id:
            locked_batch = (
                PayrollBatch.objects
                .select_for_update()
                .get(
                    id=sheet_reference.batch_id
                )
            )

            if locked_batch.status in [
                'approved',
                'wallet_posted',
                'closed',
            ]:
                raise ValueError(
                    (
                        'Force approval is blocked because the '
                        'payroll batch is already approved, '
                        'wallet posted, or closed.'
                    )
                )

        locked_sheet = (
            MonthlySalarySheet.objects
            .select_for_update()
            .select_related(
                'employee',
            )
            .get(
                id=sheet.id
            )
        )

        if locked_sheet.status == 'approved':
            raise ValueError(
                'Salary is already approved.'
            )

        if (
            locked_sheet.is_wallet_credited
            or locked_sheet.wallet_status == 'credited'
        ):
            raise ValueError(
                (
                    'Force approval is blocked because this salary '
                    'has already been credited to the employee wallet.'
                )
            )

        if (
            deduction_decision == 'custom'
            and custom_amount > locked_sheet.base_salary
        ):
            raise ValueError(
                (
                    'Custom deduction cannot be greater '
                    'than base salary.'
                )
            )

        old_values = {
            'status':
                locked_sheet.status,

            'attendance_review_status':
                locked_sheet.attendance_review_status,

            'calculation_review_status':
                locked_sheet.calculation_review_status,

            'is_recalculation_required':
                locked_sheet.is_recalculation_required,

            'deduction_decision':
                locked_sheet.deduction_decision,

            'custom_deduction_amount':
                locked_sheet.custom_deduction_amount,

            'effective_deduction':
                locked_sheet.effective_deduction,

            'total_deduction':
                locked_sheet.total_deduction,

            'wallet_status':
                locked_sheet.wallet_status,

            'final_salary':
                locked_sheet.final_salary,
        }

        # ----------------------------------------------------
        # FORCE DEDUCTION DECISION
        #
        # Reuse the exact same deduction service used by the
        # salary detail page. This keeps System / No Deduction /
        # Custom Deduction behavior consistent everywhere.
        # ----------------------------------------------------

        locked_sheet = (
            apply_salary_deduction_decision(
                sheet=locked_sheet,
                decision=deduction_decision,
                decided_by=approved_by,
                custom_amount=custom_amount,
                reason=(
                    reason
                    if deduction_decision in [
                        'no_deduction',
                        'custom',
                    ]
                    else ''
                ),
            )
        )

        # Make sure all effective deduction / adjustment / final
        # salary values are current before storing the immutable
        # approval snapshot.
        recalculate_salary_sheet(
            locked_sheet
        )

        now = timezone.now()

        # ----------------------------------------------------
        # FORCE ATTENDANCE REVIEW STATE
        # ----------------------------------------------------

        locked_sheet.attendance_review_status = (
            'approved'
        )

        locked_sheet.attendance_approved_by = (
            approved_by
        )

        locked_sheet.attendance_approved_at = (
            now
        )

        locked_sheet.attendance_rejected_by = None
        locked_sheet.attendance_rejected_at = None
        locked_sheet.attendance_rejection_reason = ''

        # ----------------------------------------------------
        # FORCE CALCULATION REVIEW STATE
        # ----------------------------------------------------

        locked_sheet.calculation_review_status = (
            'approved'
        )

        locked_sheet.calculation_reviewed_by = (
            approved_by
        )

        locked_sheet.calculation_reviewed_at = (
            now
        )

        locked_sheet.calculation_rejected_by = None
        locked_sheet.calculation_rejected_at = None
        locked_sheet.calculation_rejection_reason = ''

        locked_sheet.is_recalculation_required = False
        locked_sheet.recalculation_reason = ''

        # ----------------------------------------------------
        # FINAL SALARY APPROVAL + IMMUTABLE SNAPSHOT
        # ----------------------------------------------------

        locked_sheet.status = 'approved'
        locked_sheet.approved_by = approved_by
        locked_sheet.approved_at = now

        locked_sheet.approved_base_salary = (
            locked_sheet.base_salary
        )

        locked_sheet.approved_total_deduction = (
            locked_sheet.total_deduction
        )

        locked_sheet.approved_bonus_amount = (
            locked_sheet.bonus_amount
        )

        locked_sheet.approved_final_salary = (
            locked_sheet.final_salary
        )

        # Intermediate state only. Wallet credit below changes
        # this to Credited when the transaction succeeds.
        locked_sheet.wallet_status = 'ready'
        locked_sheet.wallet_ready_at = now

        locked_sheet.version += 1

        locked_sheet.save(
            update_fields=[
                'attendance_review_status',
                'attendance_approved_by',
                'attendance_approved_at',
                'attendance_rejected_by',
                'attendance_rejected_at',
                'attendance_rejection_reason',

                'calculation_review_status',
                'calculation_reviewed_by',
                'calculation_reviewed_at',
                'calculation_rejected_by',
                'calculation_rejected_at',
                'calculation_rejection_reason',
                'is_recalculation_required',
                'recalculation_reason',

                'status',
                'approved_by',
                'approved_at',
                'approved_base_salary',
                'approved_total_deduction',
                'approved_bonus_amount',
                'approved_final_salary',

                'wallet_status',
                'wallet_ready_at',
                'version',
                'updated_at',
            ]
        )

        # ----------------------------------------------------
        # AUTOMATIC EMPLOYEE WALLET CREDIT
        # ----------------------------------------------------

        credit_salary_to_employee_wallet(
            sheet=locked_sheet,
            created_by=approved_by,
        )

        locked_sheet.refresh_from_db()

        decision_labels = {
            'system':
                'System Deduction',

            'no_deduction':
                'No Deduction',

            'custom':
                'Custom Deduction',
        }

        create_salary_audit_log(
            action='salary_approved',
            created_by=approved_by,
            payroll_batch=(
                locked_batch
                or locked_sheet.batch
            ),
            salary_sheet=locked_sheet,
            old_values=old_values,
            new_values={
                'force_approved':
                    True,

                'status':
                    locked_sheet.status,

                'attendance_review_status':
                    locked_sheet.attendance_review_status,

                'calculation_review_status':
                    locked_sheet.calculation_review_status,

                'is_recalculation_required':
                    locked_sheet.is_recalculation_required,

                'deduction_decision':
                    locked_sheet.deduction_decision,

                'deduction_decision_label':
                    decision_labels[
                        deduction_decision
                    ],

                'custom_deduction_amount':
                    locked_sheet.custom_deduction_amount,

                'effective_deduction':
                    locked_sheet.effective_deduction,

                'total_deduction':
                    locked_sheet.approved_total_deduction,

                'base_salary':
                    locked_sheet.approved_base_salary,

                'bonus':
                    locked_sheet.approved_bonus_amount,

                'final_salary':
                    locked_sheet.approved_final_salary,

                'wallet_status':
                    locked_sheet.wallet_status,
            },
            reason=(
                'SUPER ADMIN FORCE FINAL APPROVAL: '
                f'{reason}'
            ),
        )

        return locked_sheet


def get_salary_month_name(month):
    month_names = {
        1: 'January',
        2: 'February',
        3: 'March',
        4: 'April',
        5: 'May',
        6: 'June',
        7: 'July',
        8: 'August',
        9: 'September',
        10: 'October',
        11: 'November',
        12: 'December',
    }

    try:
        return month_names.get(
            int(month),
            '',
        )

    except (
        TypeError,
        ValueError,
    ):
        return ''


def get_employee_display_name(user):
    return (
        user.get_full_name()
        or user.first_name
        or user.username
    )


def get_employee_factory_display(user):
    profile = getattr(
        user,
        'profile',
        None,
    )

    if (
        not profile
        or not getattr(
            profile,
            'factory',
            None,
        )
    ):
        return '-'

    return str(
        profile.factory
    )


def get_employee_enrollid(user):
    profile = getattr(
        user,
        'profile',
        None,
    )

    if (
        profile
        and getattr(
            profile,
            'enrollid',
            None,
        )
    ):
        return profile.enrollid

    attendance_map = getattr(
        user,
        'attendance_map',
        None,
    )

    if attendance_map:
        return attendance_map.enrollid

    return '-'


def add_form_errors_to_messages(
    request,
    form,
):
    for field, errors in form.errors.items():
        field_name = (
            field
            .replace(
                '_',
                ' ',
            )
            .title()
        )

        for error in errors:
            if field == '__all__':
                messages.error(
                    request,
                    str(error),
                )

            else:
                messages.error(
                    request,
                    f'{field_name}: {error}',
                )


def get_factory_options():
    """
    All factories come directly from DB.
    """
    return (
        Factory.objects
        .all()
        .order_by(
            'factory_name',
            'factory_no',
            'id',
        )
    )


def get_active_factory_options():
    """
    Backward compatibility.
    """
    return get_factory_options()


def get_sort_link(
    current_sort,
    current_direction,
    target_sort,
):
    if current_sort == target_sort:
        return (
            'desc'
            if current_direction == 'asc'
            else 'asc'
        )

    return 'asc'


def parse_salary_ids(request):
    """
    Supports either:

        selected_ids=1&selected_ids=2

    or:

        salary_ids=1,2,3
    """
    ids = request.POST.getlist(
        'selected_ids'
    )

    if not ids:
        raw_ids = (
            request.POST
            .get(
                'salary_ids',
                '',
            )
            .strip()
        )

        if raw_ids:
            ids = [
                item.strip()
                for item in raw_ids.split(',')
                if item.strip()
            ]

    clean_ids = []

    for item in ids:
        try:
            clean_ids.append(
                int(item)
            )
        except (
            TypeError,
            ValueError,
        ):
            continue

    return clean_ids


def get_or_create_month_batch(
    year,
    month,
):
    """
    Only used by views that need the batch object.

    Normal generation uses the service function.
    """
    return (
        PayrollBatch.objects
        .filter(
            year=year,
            month=month,
        )
        .first()
    )


def redirect_salary_month(
    year,
    month,
    **extra,
):
    url = reverse(
        'salary_list'
    )

    query = [
        f'year={year}',
        f'month={month}',
    ]

    for key, value in extra.items():
        if value not in [
            None,
            '',
        ]:
            query.append(
                f'{key}={value}'
            )

    return redirect(
        f"{url}?{'&'.join(query)}"
    )


# ============================================================
# SALARY LIST FILTER
# ============================================================

def apply_salary_filters(request):
    search = (
        request.GET
        .get(
            'search',
            '',
        )
        .strip()
    )

    year = (
        request.GET
        .get(
            'year',
            '',
        )
        .strip()
    )

    month = (
        request.GET
        .get(
            'month',
            '',
        )
        .strip()
    )

    status = (
        request.GET
        .get(
            'status',
            '',
        )
        .strip()
    )

    attendance_status = (
        request.GET
        .get(
            'attendance_status',
            '',
        )
        .strip()
    )

    calculation_status = (
        request.GET
        .get(
            'calculation_status',
            '',
        )
        .strip()
    )

    wallet_status = (
        request.GET
        .get(
            'wallet_status',
            '',
        )
        .strip()
    )

    review = (
        request.GET
        .get(
            'review',
            '',
        )
        .strip()
        .lower()
    )

    today = timezone.localdate()

    try:
        selected_year = (
            int(year)
            if year
            else today.year
        )

    except ValueError:
        selected_year = today.year

    try:
        selected_month = (
            int(month)
            if month
            else today.month
        )

    except ValueError:
        selected_month = today.month

    if (
        selected_month < 1
        or selected_month > 12
    ):
        selected_month = today.month

    sheets = (
        MonthlySalarySheet.objects
        .select_related(
            'batch',

            'employee',
            'employee__profile',
            'employee__profile__factory',
            'employee__attendance_map',

            'generated_by',

            'attendance_approved_by',
            'attendance_rejected_by',

            'deduction_decision_by',

            'calculation_reviewed_by',
            'calculation_rejected_by',

            'approved_by',
            'unlocked_by',

            'admin_override_updated_by',
            'manual_final_salary_updated_by',
        )
        .prefetch_related(
            'adjustments'
        )
        .filter(
            year=selected_year,
            month=selected_month,
        )
        .order_by(
            'employee__first_name',
            'employee__username',
        )
    )

    # --------------------------------------------------------
    # SEARCH
    # --------------------------------------------------------

    if search:
        sheets = sheets.filter(
            Q(
                employee__username__icontains=search
            )
            | Q(
                employee__first_name__icontains=search
            )
            | Q(
                employee__last_name__icontains=search
            )
            | Q(
                employee__email__icontains=search
            )
            | Q(
                employee__profile__enrollid__icontains=search
            )
            | Q(
                employee__profile__machine_name__icontains=search
            )
            | Q(
                employee__profile__factory__factory_name__icontains=search
            )
            | Q(
                employee__attendance_map__machine_name__icontains=search
            )
            | Q(
                employee__attendance_map__enrollid__icontains=search
            )
        )

    # --------------------------------------------------------
    # NORMAL FILTERS
    # --------------------------------------------------------

    valid_salary_statuses = {
        item[0]
        for item
        in MonthlySalarySheet.STATUS_CHOICES
    }

    if status in valid_salary_statuses:
        sheets = sheets.filter(
            status=status
        )

    else:
        status = ''

    valid_attendance_statuses = {
        item[0]
        for item
        in MonthlySalarySheet
        .ATTENDANCE_REVIEW_STATUS_CHOICES
    }

    if (
        attendance_status
        in valid_attendance_statuses
    ):
        sheets = sheets.filter(
            attendance_review_status=(
                attendance_status
            )
        )

    else:
        attendance_status = ''

    valid_calculation_statuses = {
        item[0]
        for item
        in MonthlySalarySheet
        .CALCULATION_REVIEW_STATUS_CHOICES
    }

    if (
        calculation_status
        in valid_calculation_statuses
    ):
        sheets = sheets.filter(
            calculation_review_status=(
                calculation_status
            )
        )

    else:
        calculation_status = ''

    valid_wallet_statuses = {
        item[0]
        for item
        in MonthlySalarySheet
        .WALLET_STATUS_CHOICES
    }

    if wallet_status in valid_wallet_statuses:
        sheets = sheets.filter(
            wallet_status=wallet_status
        )

    else:
        wallet_status = ''

    # --------------------------------------------------------
    # QUICK REVIEW FILTER
    #
    # These are useful for top compact buttons:
    #
    # Ready
    # Pending
    # Exception
    # Approved
    # --------------------------------------------------------

    if review == 'ready':
        sheets = sheets.filter(
            status='draft',
            attendance_review_status='approved',
            calculation_review_status='approved',
            is_recalculation_required=False,
        )

    elif review == 'pending':
        sheets = sheets.filter(
            Q(
                attendance_review_status='pending'
            )
            | Q(
                calculation_review_status='pending'
            )
            | Q(
                calculation_review_status=
                'recalculation_required'
            )
            | Q(
                is_recalculation_required=True
            )
        )

    elif review == 'exception':
        sheets = sheets.filter(
            calculation_review_status='exception'
        )

    elif review == 'approved':
        sheets = sheets.filter(
            status='approved'
        )

    else:
        review = ''

    return sheets, {
        'search': search,

        'year': selected_year,
        'month': selected_month,

        'status': status,

        'attendance_status':
            attendance_status,

        'calculation_status':
            calculation_status,

        'wallet_status':
            wallet_status,

        'review':
            review,
    }


# ============================================================
# OLD SUMMARY COMPATIBILITY
# ============================================================

def salary_summary(sheets):
    total_base = (
        sheets.aggregate(
            total=Sum(
                'base_salary'
            )
        )['total']
        or Decimal('0.00')
    )

    total_final = (
        sheets.aggregate(
            total=Sum(
                'final_salary'
            )
        )['total']
        or Decimal('0.00')
    )

    total_deduction = (
        sheets.aggregate(
            total=Sum(
                'total_deduction'
            )
        )['total']
        or Decimal('0.00')
    )

    total_bonus = (
        sheets.aggregate(
            total=Sum(
                'bonus_amount'
            )
        )['total']
        or Decimal('0.00')
    )

    return {
        'total_sheets':
            sheets.count(),

        'approved_count':
            sheets.filter(
                status='approved'
            ).count(),

        'draft_count':
            sheets.filter(
                status='draft'
            ).count(),

        'total_base_salary':
            total_base,

        'total_final_salary':
            total_final,

        'total_deduction':
            total_deduction,

        'total_bonus':
            total_bonus,
    }


# ============================================================
# SALARY SHEET LIST
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.view_salary_management'
)
def salary_list(request):
    sheets, filters = (
        apply_salary_filters(
            request
        )
    )

    filtered_summary = (
        salary_summary(
            sheets
        )
    )

    month_summary = (
        get_payroll_month_summary(
            year=filters['year'],
            month=filters['month'],
        )
    )

    batch = (
        month_summary[
            'batch'
        ]
    )

    paginator = Paginator(
        sheets,
        25,
    )

    page_number = (
        request.GET.get(
            'page'
        )
    )

    page_obj = (
        paginator.get_page(
            page_number
        )
    )

    today_year = (
        timezone
        .localdate()
        .year
    )

    year_options = list(
        range(
            today_year - 5,
            today_year + 3,
        )
    )

    month_options = [
        {
            'value': index,
            'label':
                get_salary_month_name(
                    index
                ),
        }
        for index in range(
            1,
            13,
        )
    ]

    # --------------------------------------------------------
    # Suggestions
    # --------------------------------------------------------

    all_salary_sheets = (
        MonthlySalarySheet.objects
        .select_related(
            'employee',
            'employee__profile',
            'employee__profile__factory',
            'employee__attendance_map',
        )
        .filter(
            year=filters['year'],
            month=filters['month'],
        )
        .order_by(
            'employee__first_name',
            'employee__username',
        )
    )

    # --------------------------------------------------------
    # Safe action counts
    # --------------------------------------------------------

    ready_attendance_count = (
        MonthlySalarySheet.objects
        .filter(
            year=filters['year'],
            month=filters['month'],
            status='draft',
            attendance_review_status='ready',
            is_recalculation_required=False,
        )
        .count()
    )

    ready_calculation_count = (
        MonthlySalarySheet.objects
        .filter(
            year=filters['year'],
            month=filters['month'],
            status='draft',
            attendance_review_status='approved',
            calculation_review_status='ready',
            is_recalculation_required=False,
        )
        .count()
    )

    exception_count = (
        MonthlySalarySheet.objects
        .filter(
            year=filters['year'],
            month=filters['month'],
            status='draft',
            calculation_review_status='exception',
        )
        .count()
    )

    final_ready_count = (
        MonthlySalarySheet.objects
        .filter(
            year=filters['year'],
            month=filters['month'],
            status='draft',
            attendance_review_status='approved',
            calculation_review_status='approved',
            is_recalculation_required=False,
        )
        .count()
    )

    payroll_validation = None

    if batch:
        payroll_validation = (
            get_payroll_batch_validation(
                batch
            )
        )

    return render(
        request,
        'backend/salary/salary_list.html',
        {
            'page_obj':
                page_obj,

            # ------------------------------------------------
            # FILTERS
            # ------------------------------------------------

            'search':
                filters['search'],

            'selected_year':
                filters['year'],

            'selected_month':
                filters['month'],

            'selected_status':
                filters['status'],

            'selected_attendance_status':
                filters[
                    'attendance_status'
                ],

            'selected_calculation_status':
                filters[
                    'calculation_status'
                ],

            'selected_wallet_status':
                filters[
                    'wallet_status'
                ],

            'selected_review':
                filters[
                    'review'
                ],

            # ------------------------------------------------
            # FILTER OPTIONS
            # ------------------------------------------------

            'month_name':
                get_salary_month_name(
                    filters['month']
                ),

            'year_options':
                year_options,

            'month_options':
                month_options,

            'status_choices':
                MonthlySalarySheet
                .STATUS_CHOICES,

            'attendance_status_choices':
                MonthlySalarySheet
                .ATTENDANCE_REVIEW_STATUS_CHOICES,

            'calculation_status_choices':
                MonthlySalarySheet
                .CALCULATION_REVIEW_STATUS_CHOICES,

            'wallet_status_choices':
                MonthlySalarySheet
                .WALLET_STATUS_CHOICES,

            # ------------------------------------------------
            # SEARCH SUGGESTIONS
            # ------------------------------------------------

            'all_salary_sheets':
                all_salary_sheets,

            # ------------------------------------------------
            # BATCH / MONTH
            # ------------------------------------------------

            'payroll_batch':
                batch,

            'payroll_validation':
                payroll_validation,

            # ------------------------------------------------
            # MONTH WORKFLOW COUNTS
            # ------------------------------------------------

            'attendance_pending_count':
                month_summary[
                    'attendance_pending'
                ],

            'attendance_ready_count':
                month_summary[
                    'attendance_ready'
                ],

            'attendance_approved_count':
                month_summary[
                    'attendance_approved'
                ],

            'calculation_pending_count':
                month_summary[
                    'calculation_pending'
                ],

            'calculation_ready_count':
                month_summary[
                    'calculation_ready'
                ],

            'calculation_exception_count':
                month_summary[
                    'calculation_exception'
                ],

            'calculation_approved_count':
                month_summary[
                    'calculation_approved'
                ],

            'recalculation_required_count':
                month_summary[
                    'recalculation_required'
                ],

            'wallet_pending_count':
                month_summary[
                    'wallet_pending'
                ],

            'wallet_credited_count':
                month_summary[
                    'wallet_credited'
                ],

            # ------------------------------------------------
            # BUTTON COUNTS
            # ------------------------------------------------

            'ready_attendance_count':
                ready_attendance_count,

            'ready_calculation_count':
                ready_calculation_count,

            'exception_count':
                exception_count,

            'final_ready_count':
                final_ready_count,

            # ------------------------------------------------
            # MONTH TOTALS
            # ------------------------------------------------

            'month_total_sheets':
                month_summary[
                    'total'
                ],

            'month_total_base_salary':
                month_summary[
                    'total_base_salary'
                ],

            'month_system_total_deduction':
                month_summary[
                    'system_total_deduction'
                ],

            'month_effective_total_deduction':
                month_summary[
                    'effective_total_deduction'
                ],

            'month_total_bonus':
                month_summary[
                    'total_bonus'
                ],

            'month_total_final_salary':
                month_summary[
                    'total_final_salary'
                ],

            # ------------------------------------------------
            # PERMISSIONS
            # ------------------------------------------------

            'can_approve_attendance':
                user_has_salary_permission(
                    request.user,
                    'approve_salary_attendance',
                ),

            'can_approve_calculation':
                user_has_salary_permission(
                    request.user,
                    'approve_salary_calculation',
                ),

            'can_approve_salary':
                user_has_salary_permission(
                    request.user,
                    'approve_salary',
                ),

            'can_force_final_approve':
                is_super_admin_user(
                    request.user
                ),

            'can_approve_payroll':
                user_has_salary_permission(
                    request.user,
                    'approve_payroll_batch',
                ),

            'can_post_wallet':
                user_has_salary_permission(
                    request.user,
                    'post_salary_wallet',
                ),

            'can_close_payroll':
                user_has_salary_permission(
                    request.user,
                    'close_payroll_batch',
                ),

            'can_reopen_payroll':
                user_has_salary_permission(
                    request.user,
                    'reopen_payroll_batch',
                ),

            # ------------------------------------------------
            # BACKWARD COMPATIBILITY
            # ------------------------------------------------

            **filtered_summary,
        }
    )


# ============================================================
# GENERATE SALARY
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.create_salary'
)
def salary_generate(request):
    today = (
        timezone.localdate()
    )

    if request.method == 'POST':
        form = SalaryGenerateForm(
            request.POST
        )

        if form.is_valid():
            year = (
                form.cleaned_data[
                    'year'
                ]
            )

            month = int(
                form.cleaned_data[
                    'month'
                ]
            )

            employee = (
                form.cleaned_data.get(
                    'employee'
                )
            )

            try:
                result = (
                    generate_salary_for_month(
                        year=year,
                        month=month,
                        generated_by=request.user,
                        employee=employee,
                    )
                )

            except ValueError as error:
                messages.error(
                    request,
                    str(error),
                )

            else:
                messages.success(
                    request,
                    (
                        'Salary preparation complete. '
                        f"Created: {result['created']}, "
                        f"Updated: {result['updated']}, "
                        f"Attendance Ready: "
                        f"{result['attendance_ready']}, "
                        f"Attendance Pending: "
                        f"{result['attendance_pending']}, "
                        f"Calculation Ready: "
                        f"{result['calculation_ready']}, "
                        f"Exceptions: "
                        f"{result['calculation_exception']}, "
                        f"Approved Skipped: "
                        f"{result['approved_skipped']}."
                    )
                )

                return redirect_salary_month(
                    year,
                    month,
                )

        else:
            add_form_errors_to_messages(
                request,
                form,
            )

    else:
        form = SalaryGenerateForm(
            initial={
                'year':
                    today.year,

                'month':
                    today.month,
            }
        )

    return render(
        request,
        'backend/salary/salary_generate.html',
        {
            'form':
                form,
        }
    )


# ============================================================
# SALARY DETAIL
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.view_salary_management'
)
def salary_detail(
    request,
    salary_id,
):
    sheet = get_object_or_404(
        MonthlySalarySheet.objects
        .select_related(
            'batch',

            'employee',
            'employee__profile',
            'employee__profile__factory',
            'employee__attendance_map',

            'generated_by',

            'attendance_approved_by',
            'attendance_rejected_by',

            'deduction_decision_by',

            'calculation_reviewed_by',
            'calculation_rejected_by',

            'approved_by',
            'unlocked_by',

            'admin_override_updated_by',
            'manual_final_salary_updated_by',
        )
        .prefetch_related(
            'adjustments',
            'adjustments__created_by',
            'audit_logs',
            'audit_logs__created_by',
        ),
        id=salary_id,
    )

    employee_wallet = (
        get_or_create_employee_wallet(
            sheet.employee
        )
    )

    adjustment_form = (
        SalaryAdjustmentForm(
            salary_sheet=sheet
        )
    )

    deduction_decision_form = (
        SalaryDeductionDecisionForm(
            instance=sheet,
            salary_sheet=sheet,
        )
    )

    suggestion_override_form = (
        SalarySuggestionOverrideForm(
            instance=sheet,
            salary_sheet=sheet,
        )
    )

    final_salary_form = (
        SalaryFinalSalaryForm(
            instance=sheet,
            salary_sheet=sheet,
        )
    )

    attendance_review_form = (
        SalaryAttendanceReviewForm(
            salary_sheet=sheet
        )
    )

    calculation_review_form = (
        SalaryCalculationReviewForm(
            salary_sheet=sheet
        )
    )

    final_approval_form = (
        SalaryFinalApprovalForm(
            salary_sheet=sheet
        )
    )

    delete_form = (
        SalaryDeleteForm()
    )

    deduction_adjustments = (
        sheet.adjustments.filter(
            adjustment_type='deduction'
        )
    )

    bonus_adjustments = (
        sheet.adjustments.filter(
            adjustment_type='bonus'
        )
    )

    salary_wallet_transactions = (
        EmployeeWalletTransaction.objects
        .filter(
            salary_sheet=sheet
        )
        .select_related(
            'created_by'
        )
        .order_by(
            '-created_at'
        )
    )

    audit_logs = (
        SalaryAuditLog.objects
        .filter(
            salary_sheet=sheet
        )
        .select_related(
            'created_by'
        )
        .order_by(
            '-created_at'
        )[:100]
    )

    return render(
        request,
        'backend/salary/salary_detail.html',
        {
            'sheet':
                sheet,

            'payroll_batch':
                sheet.batch,

            'employee_wallet':
                employee_wallet,

            'employee_name':
                get_employee_display_name(
                    sheet.employee
                ),

            'employee_enrollid':
                get_employee_enrollid(
                    sheet.employee
                ),

            'employee_factory':
                get_employee_factory_display(
                    sheet.employee
                ),

            'month_name':
                get_salary_month_name(
                    sheet.month
                ),

            # ------------------------------------------------
            # FORMS
            # ------------------------------------------------

            'attendance_review_form':
                attendance_review_form,

            'deduction_decision_form':
                deduction_decision_form,

            'suggestion_override_form':
                suggestion_override_form,

            'final_salary_form':
                final_salary_form,

            'calculation_review_form':
                calculation_review_form,

            'final_approval_form':
                final_approval_form,

            'adjustment_form':
                adjustment_form,

            'delete_form':
                delete_form,

            # ------------------------------------------------
            # DATA
            # ------------------------------------------------

            'deduction_adjustments':
                deduction_adjustments,

            'bonus_adjustments':
                bonus_adjustments,

            'salary_wallet_transactions':
                salary_wallet_transactions,

            'audit_logs':
                audit_logs,

            'worked_time':
                format_minutes(
                    sheet.worked_minutes
                ),

            'expected_time':
                format_minutes(
                    sheet.expected_work_minutes
                ),

            'less_work_time':
                format_minutes(
                    sheet.less_work_minutes
                ),

            'suggested_less_work_time':
                format_minutes(
                    sheet.suggested_less_work_minutes
                ),

            # ------------------------------------------------
            # PERMISSIONS
            # ------------------------------------------------

            'can_edit_sheet':
                can_edit_salary_sheet(
                    request.user,
                    sheet,
                ),

            'can_approve_attendance':
                user_has_salary_permission(
                    request.user,
                    'approve_salary_attendance',
                ),

            'can_approve_calculation':
                user_has_salary_permission(
                    request.user,
                    'approve_salary_calculation',
                ),

            'can_approve_salary':
                user_has_salary_permission(
                    request.user,
                    'approve_salary',
                ),

            'is_super_admin':
                is_super_admin_user(
                    request.user
                ),
        }
    )


# ============================================================
# ATTENDANCE REVIEW - ONE EMPLOYEE
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.approve_salary_attendance'
)
def salary_attendance_review(
    request,
    salary_id,
):
    sheet = get_object_or_404(
        MonthlySalarySheet,
        id=salary_id,
    )

    if request.method != 'POST':
        return redirect(
            'salary_detail',
            salary_id=sheet.id,
        )

    form = (
        SalaryAttendanceReviewForm(
            request.POST,
            salary_sheet=sheet,
        )
    )

    if not form.is_valid():
        add_form_errors_to_messages(
            request,
            form,
        )

        return redirect(
            'salary_detail',
            salary_id=sheet.id,
        )

    action = (
        form.cleaned_data[
            'action'
        ]
    )

    reason = (
        form.cleaned_data.get(
            'reason',
            '',
        )
    )

    try:
        if action == 'approve':
            approve_salary_attendance(
                sheet=sheet,
                approved_by=request.user,
            )

            messages.success(
                request,
                (
                    'Attendance approved. '
                    'Salary calculation is now '
                    'ready for Admin review.'
                )
            )

        else:
            reject_salary_attendance(
                sheet=sheet,
                rejected_by=request.user,
                reason=reason,
            )

            messages.success(
                request,
                'Attendance rejected successfully.'
            )

    except ValueError as error:
        messages.error(
            request,
            str(error),
        )

    return redirect(
        'salary_detail',
        salary_id=sheet.id,
    )


# ============================================================
# BULK ATTENDANCE APPROVAL
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.approve_salary_attendance'
)
def salary_bulk_attendance_approve(
    request,
):
    if request.method != 'POST':
        return redirect(
            'salary_list'
        )

    form = (
        SalaryBulkAttendanceApprovalForm(
            request.POST
        )
    )

    if not form.is_valid():
        add_form_errors_to_messages(
            request,
            form,
        )

        return redirect(
            'salary_list'
        )

    year = (
        form.cleaned_data[
            'year'
        ]
    )

    month = (
        form.cleaned_data[
            'month'
        ]
    )

    salary_ids = (
        parse_salary_ids(
            request
        )
    )

    result = (
        approve_ready_attendance_for_month(
            year=year,
            month=month,
            approved_by=request.user,
            salary_ids=(
                salary_ids
                or None
            ),
        )
    )

    messages.success(
        request,
        (
            'Attendance review complete. '
            f"Approved: {result['approved']}, "
            f"Skipped: {result['skipped']}."
        )
    )

    return redirect_salary_month(
        year,
        month,
    )


# ============================================================
# ADMIN DEDUCTION DECISION
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.edit_salary'
)
def salary_update_deduction_decision(
    request,
    salary_id,
):
    sheet = get_object_or_404(
        MonthlySalarySheet,
        id=salary_id,
    )

    if request.method != 'POST':
        return redirect(
            'salary_detail',
            salary_id=sheet.id,
        )

    if not can_edit_salary_sheet(
        request.user,
        sheet,
    ):
        messages.error(
            request,
            (
                'This salary cannot be edited. '
                'Unlock or reopen the payroll first.'
            )
        )

        return redirect(
            'salary_detail',
            salary_id=sheet.id,
        )

    form = (
        SalaryDeductionDecisionForm(
            request.POST,
            instance=sheet,
            salary_sheet=sheet,
        )
    )

    if not form.is_valid():
        add_form_errors_to_messages(
            request,
            form,
        )

        return redirect(
            'salary_detail',
            salary_id=sheet.id,
        )

    try:
        updated_sheet = (
            apply_salary_deduction_decision(
                sheet=sheet,

                decision=(
                    form.cleaned_data[
                        'deduction_decision'
                    ]
                ),

                custom_amount=(
                    form.cleaned_data.get(
                        'custom_deduction_amount'
                    )
                ),

                reason=(
                    form.cleaned_data.get(
                        'deduction_decision_reason',
                        '',
                    )
                ),

                decided_by=request.user,
            )
        )

        # Admin changed/confirmed the salary decision.
        # Calculation needs Admin approval after this decision.
        if (
            updated_sheet
            .calculation_review_status
            == 'approved'
        ):
            updated_sheet.calculation_review_status = (
                'ready'
            )

            updated_sheet.calculation_reviewed_by = None
            updated_sheet.calculation_reviewed_at = None
            updated_sheet.version += 1

            updated_sheet.save(
                update_fields=[
                    'calculation_review_status',
                    'calculation_reviewed_by',
                    'calculation_reviewed_at',
                    'version',
                    'updated_at',
                ]
            )

        messages.success(
            request,
            (
                'Deduction decision saved. '
                'Please review and approve the '
                'salary calculation.'
            )
        )

    except ValueError as error:
        messages.error(
            request,
            str(error),
        )

    return redirect(
        'salary_detail',
        salary_id=sheet.id,
    )


# ============================================================
# LEGACY SUGGESTION OVERRIDE
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.edit_salary'
)
def salary_update_suggestion_override(
    request,
    salary_id,
):
    sheet = get_object_or_404(
        MonthlySalarySheet,
        id=salary_id,
    )

    if request.method != 'POST':
        return redirect(
            'salary_detail',
            salary_id=sheet.id,
        )

    if not can_edit_salary_sheet(
        request.user,
        sheet,
    ):
        messages.error(
            request,
            (
                'Approved or closed salary '
                'cannot be changed. Unlock it first.'
            )
        )

        return redirect(
            'salary_detail',
            salary_id=sheet.id,
        )

    form = (
        SalarySuggestionOverrideForm(
            request.POST,
            instance=sheet,
            salary_sheet=sheet,
        )
    )

    if form.is_valid():
        old_values = {
            'admin_absent_deduct_days':
                sheet.admin_absent_deduct_days,

            'admin_leave_deduct_days':
                sheet.admin_leave_deduct_days,

            'admin_late_deduction':
                sheet.admin_late_deduction,

            'admin_early_out_deduction':
                sheet.admin_early_out_deduction,

            'admin_less_work_deduction':
                sheet.admin_less_work_deduction,
        }

        updated_sheet = (
            form.save(
                commit=False
            )
        )

        has_override = (
            (
                updated_sheet
                .admin_absent_deduct_days
                or 0
            ) > 0

            or (
                updated_sheet
                .admin_leave_deduct_days
                or 0
            ) > 0

            or (
                updated_sheet
                .admin_late_deduction
                or 0
            ) > 0

            or (
                updated_sheet
                .admin_early_out_deduction
                or 0
            ) > 0

            or (
                updated_sheet
                .admin_less_work_deduction
                or 0
            ) > 0
        )

        if has_override:
            updated_sheet.admin_override_updated_by = (
                request.user
            )

            updated_sheet.admin_override_updated_at = (
                timezone.now()
            )

        else:
            updated_sheet.admin_override_reason = ''

            updated_sheet.admin_override_updated_by = None
            updated_sheet.admin_override_updated_at = None

        # Any salary edit invalidates previous calculation approval.
        updated_sheet.calculation_review_status = (
            'ready'
            if (
                updated_sheet
                .attendance_review_status
                == 'approved'
            )
            else 'pending'
        )

        updated_sheet.calculation_reviewed_by = None
        updated_sheet.calculation_reviewed_at = None

        updated_sheet.version += 1

        updated_sheet.save()

        recalculate_salary_sheet(
            updated_sheet
        )

        create_salary_audit_log(
            action='deduction_custom',
            created_by=request.user,
            payroll_batch=updated_sheet.batch,
            salary_sheet=updated_sheet,
            old_values=old_values,
            new_values={
                'admin_absent_deduct_days':
                    updated_sheet
                    .admin_absent_deduct_days,

                'admin_leave_deduct_days':
                    updated_sheet
                    .admin_leave_deduct_days,

                'admin_late_deduction':
                    updated_sheet
                    .admin_late_deduction,

                'admin_early_out_deduction':
                    updated_sheet
                    .admin_early_out_deduction,

                'admin_less_work_deduction':
                    updated_sheet
                    .admin_less_work_deduction,
            },
            reason=(
                updated_sheet
                .admin_override_reason
            ),
        )

        messages.success(
            request,
            (
                'Salary deduction override saved. '
                'Calculation approval is required again.'
            )
        )

    else:
        add_form_errors_to_messages(
            request,
            form,
        )

    return redirect(
        'salary_detail',
        salary_id=sheet.id,
    )


# ============================================================
# MANUAL FINAL SALARY
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.edit_salary'
)
def salary_update_final_salary(
    request,
    salary_id,
):
    sheet = get_object_or_404(
        MonthlySalarySheet,
        id=salary_id,
    )

    if request.method != 'POST':
        return redirect(
            'salary_detail',
            salary_id=sheet.id,
        )

    if not can_edit_salary_sheet(
        request.user,
        sheet,
    ):
        messages.error(
            request,
            (
                'Approved or closed salary '
                'cannot be changed. Unlock it first.'
            )
        )

        return redirect(
            'salary_detail',
            salary_id=sheet.id,
        )

    old_value = (
        sheet.manual_final_salary
    )

    form = (
        SalaryFinalSalaryForm(
            request.POST,
            instance=sheet,
            salary_sheet=sheet,
        )
    )

    if form.is_valid():
        updated_sheet = (
            form.save(
                commit=False
            )
        )

        if (
            updated_sheet
            .manual_final_salary
            is not None
        ):
            updated_sheet.manual_final_salary_updated_by = (
                request.user
            )

            updated_sheet.manual_final_salary_updated_at = (
                timezone.now()
            )

            success_message = (
                'Manual final salary saved.'
            )

        else:
            updated_sheet.manual_final_salary_reason = ''

            updated_sheet.manual_final_salary_updated_by = None
            updated_sheet.manual_final_salary_updated_at = None

            success_message = (
                'Manual final salary cleared. '
                'Calculated final salary will be used.'
            )

        updated_sheet.calculation_review_status = (
            'ready'
            if (
                updated_sheet
                .attendance_review_status
                == 'approved'
            )
            else 'pending'
        )

        updated_sheet.calculation_reviewed_by = None
        updated_sheet.calculation_reviewed_at = None

        updated_sheet.version += 1

        updated_sheet.save()

        recalculate_salary_sheet(
            updated_sheet
        )

        create_salary_audit_log(
            action='final_salary_override',
            created_by=request.user,
            payroll_batch=updated_sheet.batch,
            salary_sheet=updated_sheet,
            old_values={
                'manual_final_salary':
                    old_value,
            },
            new_values={
                'manual_final_salary':
                    updated_sheet
                    .manual_final_salary,

                'final_salary':
                    updated_sheet
                    .final_salary,
            },
            reason=(
                updated_sheet
                .manual_final_salary_reason
            ),
        )

        messages.success(
            request,
            (
                f'{success_message} '
                'Calculation approval is required again.'
            )
        )

    else:
        add_form_errors_to_messages(
            request,
            form,
        )

    return redirect(
        'salary_detail',
        salary_id=sheet.id,
    )


# ============================================================
# EXTRA ADJUSTMENT
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.edit_salary'
)
def salary_update_adjustment(
    request,
    salary_id,
):
    sheet = get_object_or_404(
        MonthlySalarySheet,
        id=salary_id,
    )

    if request.method != 'POST':
        return redirect(
            'salary_detail',
            salary_id=sheet.id,
        )

    if not can_edit_salary_sheet(
        request.user,
        sheet,
    ):
        messages.error(
            request,
            (
                'Approved or closed salary '
                'cannot be adjusted. Unlock it first.'
            )
        )

        return redirect(
            'salary_detail',
            salary_id=sheet.id,
        )

    form = (
        SalaryAdjustmentForm(
            request.POST,
            salary_sheet=sheet,
        )
    )

    if form.is_valid():
        adjustment = (
            form.save(
                commit=False
            )
        )

        adjustment.salary_sheet = (
            sheet
        )

        adjustment.created_by = (
            request.user
        )

        adjustment.save()

        sheet.calculation_review_status = (
            'ready'
            if (
                sheet.attendance_review_status
                == 'approved'
            )
            else 'pending'
        )

        sheet.calculation_reviewed_by = None
        sheet.calculation_reviewed_at = None
        sheet.version += 1

        sheet.save(
            update_fields=[
                'calculation_review_status',
                'calculation_reviewed_by',
                'calculation_reviewed_at',
                'version',
                'updated_at',
            ]
        )

        recalculate_salary_sheet(
            sheet
        )

        create_salary_audit_log(
            action='adjustment_added',
            created_by=request.user,
            payroll_batch=sheet.batch,
            salary_sheet=sheet,
            new_values={
                'adjustment_type':
                    adjustment.adjustment_type,

                'amount':
                    adjustment.amount,
            },
            reason=adjustment.reason,
        )

        messages.success(
            request,
            (
                'Salary adjustment saved. '
                'Calculation approval is required again.'
            )
        )

    else:
        add_form_errors_to_messages(
            request,
            form,
        )

    return redirect(
        'salary_detail',
        salary_id=sheet.id,
    )


# ============================================================
# DELETE ADJUSTMENT
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.edit_salary'
)
def salary_delete_adjustment(
    request,
    salary_id,
    adjustment_id,
):
    sheet = get_object_or_404(
        MonthlySalarySheet,
        id=salary_id,
    )

    if request.method != 'POST':
        return redirect(
            'salary_detail',
            salary_id=sheet.id,
        )

    if not can_edit_salary_sheet(
        request.user,
        sheet,
    ):
        messages.error(
            request,
            (
                'Approved or closed salary '
                'adjustment cannot be removed.'
            )
        )

        return redirect(
            'salary_detail',
            salary_id=sheet.id,
        )

    adjustment = get_object_or_404(
        SalaryAdjustment,
        id=adjustment_id,
        salary_sheet=sheet,
    )

    adjustment_type = (
        adjustment
        .get_adjustment_type_display()
    )

    adjustment_amount = (
        adjustment.amount
    )

    adjustment_reason = (
        adjustment.reason
    )

    create_salary_audit_log(
        action='adjustment_deleted',
        created_by=request.user,
        payroll_batch=sheet.batch,
        salary_sheet=sheet,
        old_values={
            'adjustment_type':
                adjustment.adjustment_type,

            'amount':
                adjustment.amount,
        },
        reason=adjustment_reason,
    )

    adjustment.delete()

    sheet.calculation_review_status = (
        'ready'
        if (
            sheet.attendance_review_status
            == 'approved'
        )
        else 'pending'
    )

    sheet.calculation_reviewed_by = None
    sheet.calculation_reviewed_at = None
    sheet.version += 1

    sheet.save(
        update_fields=[
            'calculation_review_status',
            'calculation_reviewed_by',
            'calculation_reviewed_at',
            'version',
            'updated_at',
        ]
    )

    recalculate_salary_sheet(
        sheet
    )

    messages.success(
        request,
        (
            f'{adjustment_type} '
            f'{adjustment_amount} removed. '
            'Calculation approval is required again.'
        )
    )

    return redirect(
        'salary_detail',
        salary_id=sheet.id,
    )


# ============================================================
# CALCULATION REVIEW - ONE EMPLOYEE
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.approve_salary_calculation'
)
def salary_calculation_review(
    request,
    salary_id,
):
    sheet = get_object_or_404(
        MonthlySalarySheet,
        id=salary_id,
    )

    if request.method != 'POST':
        return redirect(
            'salary_detail',
            salary_id=sheet.id,
        )

    form = (
        SalaryCalculationReviewForm(
            request.POST,
            salary_sheet=sheet,
        )
    )

    if not form.is_valid():
        add_form_errors_to_messages(
            request,
            form,
        )

        return redirect(
            'salary_detail',
            salary_id=sheet.id,
        )

    action = (
        form.cleaned_data[
            'action'
        ]
    )

    reason = (
        form.cleaned_data.get(
            'reason',
            '',
        )
    )

    try:
        if action == 'approve':
            approve_salary_calculation(
                sheet=sheet,
                approved_by=request.user,
            )

            messages.success(
                request,
                (
                    'Salary calculation approved. '
                    'This employee is now ready '
                    'for final payroll approval.'
                )
            )

        else:
            reject_salary_calculation(
                sheet=sheet,
                rejected_by=request.user,
                reason=reason,
            )

            messages.success(
                request,
                'Salary calculation rejected.'
            )

    except ValueError as error:
        messages.error(
            request,
            str(error),
        )

    return redirect(
        'salary_detail',
        salary_id=sheet.id,
    )


# ============================================================
# BULK CALCULATION APPROVAL
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.approve_salary_calculation'
)
def salary_bulk_calculation_approve(
    request,
):
    if request.method != 'POST':
        return redirect(
            'salary_list'
        )

    form = (
        SalaryBulkCalculationApprovalForm(
            request.POST
        )
    )

    if not form.is_valid():
        add_form_errors_to_messages(
            request,
            form,
        )

        return redirect(
            'salary_list'
        )

    year = (
        form.cleaned_data[
            'year'
        ]
    )

    month = (
        form.cleaned_data[
            'month'
        ]
    )

    salary_ids = (
        parse_salary_ids(
            request
        )
    )

    # --------------------------------------------------------
    # SELECTED ROW BULK APPROVAL
    #
    # Important:
    # The old month helper pre-filtered the queryset before
    # processing it. Because of that:
    #
    #   - "exception" rows could disappear before approval
    #   - pending/recalculate rows could disappear before the
    #     skipped counter was calculated
    #
    # That produced misleading results such as:
    #
    #   Approved: 0, Skipped: 0
    #
    # For explicitly selected rows we now run the SAME safe
    # single-sheet approval service for every selected salary.
    #
    # approve_salary_calculation() remains the source of truth.
    # It will approve valid Ready / Exception rows and raise a
    # ValueError for rows that still fail workflow validation
    # such as pending attendance or recalculation required.
    #
    # Therefore:
    #
    #   valid selected row      -> Approved
    #   invalid selected row    -> Skipped
    #
    # Nothing bypasses the service validation.
    # --------------------------------------------------------

    if salary_ids:
        unique_salary_ids = list(
            dict.fromkeys(
                salary_ids
            )
        )

        selected_sheets = list(
            MonthlySalarySheet.objects
            .filter(
                id__in=unique_salary_ids,
                year=year,
                month=month,
            )
            .order_by(
                'id'
            )
        )

        result = {
            'approved': 0,
            'skipped': (
                len(
                    unique_salary_ids
                )
                - len(
                    selected_sheets
                )
            ),
        }

        for sheet in selected_sheets:
            try:
                approve_salary_calculation(
                    sheet=sheet,
                    approved_by=request.user,
                )

            except ValueError:
                # The selected row exists, but it does not
                # currently satisfy the calculation approval
                # workflow gate. Count it as skipped instead
                # of silently dropping it.
                result[
                    'skipped'
                ] += 1

            else:
                result[
                    'approved'
                ] += 1

    else:
        # ----------------------------------------------------
        # MONTH-LEVEL FALLBACK
        #
        # Keep the existing service helper for requests where
        # no explicit salary IDs were supplied.
        # ----------------------------------------------------

        include_exceptions = (
            request.POST.get(
                'include_exceptions'
            )
            == '1'
        )

        result = (
            approve_ready_calculations_for_month(
                year=year,
                month=month,
                approved_by=request.user,
                salary_ids=None,
                include_exceptions=(
                    include_exceptions
                ),
            )
        )

    messages.success(
        request,
        (
            'Salary calculation review complete. '
            f"Approved: {result['approved']}, "
            f"Skipped: {result['skipped']}."
        )
    )

    return redirect_salary_month(
        year,
        month,
    )


# ============================================================
# BULK FINAL SALARY APPROVAL - SELECTED EMPLOYEES
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.approve_salary'
)
def salary_bulk_final_approve(
    request,
):
    """
    Normal Admin bulk final approval.

    Every selected salary is passed through the exact same
    approve_salary_sheet() service used by single final approval.
    Therefore this bulk action never bypasses attendance,
    calculation, stale-attendance, recalculation, or math gates.
    """
    if request.method != 'POST':
        return redirect(
            'salary_list'
        )

    confirmation = (
        request.POST
        .get(
            'confirmation',
            '',
        )
        .strip()
        .lower()
    )

    if confirmation not in [
        'on',
        '1',
        'true',
        'yes',
    ]:
        messages.error(
            request,
            'Final salary approval confirmation is required.',
        )

        return redirect(
            'salary_list'
        )

    try:
        year = int(
            request.POST.get(
                'year',
                '',
            )
        )

        month = int(
            request.POST.get(
                'month',
                '',
            )
        )

    except (
        TypeError,
        ValueError,
    ):
        messages.error(
            request,
            'Valid payroll year and month are required.',
        )

        return redirect(
            'salary_list'
        )

    if (
        year < 2000
        or year > 2100
        or month < 1
        or month > 12
    ):
        messages.error(
            request,
            'Valid payroll year and month are required.',
        )

        return redirect(
            'salary_list'
        )

    salary_ids = (
        parse_salary_ids(
            request
        )
    )

    if not salary_ids:
        messages.error(
            request,
            'Select at least one salary to final approve.',
        )

        return redirect_salary_month(
            year,
            month,
        )

    unique_salary_ids = list(
        dict.fromkeys(
            salary_ids
        )
    )

    selected_sheets = list(
        MonthlySalarySheet.objects
        .filter(
            id__in=unique_salary_ids,
            year=year,
            month=month,
        )
        .order_by(
            'id'
        )
    )

    approved = 0

    skipped = (
        len(
            unique_salary_ids
        )
        - len(
            selected_sheets
        )
    )

    for sheet in selected_sheets:
        try:
            # Keep salary approval + wallet credit atomic for each
            # selected employee. If wallet credit fails, that salary
            # approval is rolled back as well.
            with transaction.atomic():
                approved_sheet = (
                    approve_salary_sheet(
                        sheet=sheet,
                        approved_by=request.user,
                    )
                )

                # Safe even when approve_salary_sheet() already performs
                # automatic wallet credit: the wallet service uses a stable
                # salary reference and will not double-credit.
                credit_salary_to_employee_wallet(
                    sheet=approved_sheet,
                    created_by=request.user,
                )

        except ValueError:
            skipped += 1

        else:
            approved += 1

    messages.success(
        request,
        (
            'Final salary approval complete. '
            f'Approved: {approved}, '
            f'Skipped: {skipped}. '
            'Approved salaries were credited to employee wallets automatically.'
        )
    )

    return redirect_salary_month(
        year,
        month,
    )


# ============================================================
# SUPER ADMIN FORCE FINAL APPROVAL
# ============================================================

@login_required
def salary_bulk_force_final_approve(
    request,
):
    """
    Emergency Super Admin bulk final approval.

    Supports two modes:

        selected_ids / salary_ids
            -> force only those selected salaries

        force_all=1 with no selected IDs
            -> force every eligible draft salary in the month

    Every force approval MUST explicitly choose the deduction mode:

        system
        no_deduction
        custom

    For safety, Force All does not accept one shared custom deduction
    amount for every employee. Use selected Force Final Approve when
    Custom Deduction is required.

    A mandatory force reason is required. Employee wallet credit
    happens automatically inside the same force-approval transaction.
    """
    if not is_super_admin_user(
        request.user
    ):
        return HttpResponseForbidden(
            (
                'Only Super Admin can use '
                'Force Final Approve.'
            )
        )

    if request.method != 'POST':
        return redirect(
            'salary_list'
        )

    confirmation = (
        request.POST
        .get(
            'confirmation',
            '',
        )
        .strip()
        .lower()
    )

    if confirmation not in [
        'on',
        '1',
        'true',
        'yes',
    ]:
        messages.error(
            request,
            'Force final approval confirmation is required.',
        )

        return redirect(
            'salary_list'
        )

    try:
        year = int(
            request.POST.get(
                'year',
                '',
            )
        )

        month = int(
            request.POST.get(
                'month',
                '',
            )
        )

    except (
        TypeError,
        ValueError,
    ):
        messages.error(
            request,
            'Valid payroll year and month are required.',
        )

        return redirect(
            'salary_list'
        )

    if (
        year < 2000
        or year > 2100
        or month < 1
        or month > 12
    ):
        messages.error(
            request,
            'Valid payroll year and month are required.',
        )

        return redirect(
            'salary_list'
        )

    reason = (
        request.POST
        .get(
            'force_reason',
            '',
        )
        .strip()
    )

    if not reason:
        messages.error(
            request,
            (
                'A reason is required for '
                'Super Admin force approval.'
            ),
        )

        return redirect_salary_month(
            year,
            month,
        )

    deduction_decision = (
        request.POST
        .get(
            'force_deduction_decision',
            '',
        )
        .strip()
        .lower()
    )

    valid_decisions = {
        'system',
        'no_deduction',
        'custom',
    }

    if deduction_decision not in valid_decisions:
        messages.error(
            request,
            (
                'Choose System Deduction, '
                'No Deduction, or Custom Deduction '
                'before force approval.'
            ),
        )

        return redirect_salary_month(
            year,
            month,
        )

    salary_ids = (
        parse_salary_ids(
            request
        )
    )

    force_all = (
        request.POST.get(
            'force_all',
            '',
        )
        == '1'
    )

    if (
        not salary_ids
        and not force_all
    ):
        messages.error(
            request,
            (
                'Select at least one salary, '
                'or use Force All for the month.'
            ),
        )

        return redirect_salary_month(
            year,
            month,
        )

    # --------------------------------------------------------
    # FORCE ALL + CUSTOM DEDUCTION SAFETY
    #
    # One custom amount must never be silently applied to every
    # employee in a month. Custom Deduction is therefore allowed
    # for selected Force Final Approve only.
    # --------------------------------------------------------

    if (
        force_all
        and not salary_ids
        and deduction_decision == 'custom'
    ):
        messages.error(
            request,
            (
                'Force All cannot use one Custom Deduction '
                'amount for every employee. Use System '
                'Deduction or No Deduction, or select the '
                'specific salary record(s) that need a '
                'Custom Deduction.'
            ),
        )

        return redirect_salary_month(
            year,
            month,
        )

    custom_deduction_amount = None

    if deduction_decision == 'custom':
        raw_custom_amount = (
            request.POST
            .get(
                'force_custom_deduction_amount',
                '',
            )
            .strip()
        )

        if not raw_custom_amount:
            messages.error(
                request,
                (
                    'Custom deduction amount is required '
                    'when Custom Deduction is selected.'
                ),
            )

            return redirect_salary_month(
                year,
                month,
            )

        try:
            custom_deduction_amount = Decimal(
                raw_custom_amount
            )

        except Exception:
            messages.error(
                request,
                'Enter a valid custom deduction amount.',
            )

            return redirect_salary_month(
                year,
                month,
            )

        if (
            not custom_deduction_amount.is_finite()
            or custom_deduction_amount
            < Decimal('0.00')
        ):
            messages.error(
                request,
                (
                    'Custom deduction must be a valid '
                    'non-negative amount.'
                ),
            )

            return redirect_salary_month(
                year,
                month,
            )

    queryset = (
        MonthlySalarySheet.objects
        .filter(
            year=year,
            month=month,
        )
        .order_by(
            'id'
        )
    )

    missing_selected_count = 0

    if salary_ids:
        unique_salary_ids = list(
            dict.fromkeys(
                salary_ids
            )
        )

        queryset = queryset.filter(
            id__in=unique_salary_ids
        )

        selected_sheets = list(
            queryset
        )

        missing_selected_count = (
            len(
                unique_salary_ids
            )
            - len(
                selected_sheets
            )
        )

    else:
        selected_sheets = list(
            queryset
        )

    if not selected_sheets:
        messages.error(
            request,
            'No salary sheets were found for force approval.',
        )

        return redirect_salary_month(
            year,
            month,
        )

    approved = 0
    skipped = missing_selected_count

    for sheet in selected_sheets:
        try:
            force_approve_salary_sheet(
                sheet=sheet,
                approved_by=request.user,
                reason=reason,
                deduction_decision=(
                    deduction_decision
                ),
                custom_deduction_amount=(
                    custom_deduction_amount
                ),
            )

        except (
            ValueError,
            MonthlySalarySheet.DoesNotExist,
        ):
            skipped += 1

        else:
            approved += 1

    decision_labels = {
        'system':
            'System Deduction',

        'no_deduction':
            'No Deduction',

        'custom':
            'Custom Deduction',
    }

    messages.success(
        request,
        (
            'Super Admin force final approval complete. '
            f'Approved: {approved}, '
            f'Skipped: {skipped}. '
            f'Deduction: '
            f'{decision_labels[deduction_decision]}. '
            'Approved salaries were credited to '
            'employee wallets automatically.'
        )
    )

    return redirect_salary_month(
        year,
        month,
    )


# ============================================================
# FINAL SALARY APPROVAL - ONE EMPLOYEE
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.approve_salary'
)
def salary_approve(
    request,
    salary_id,
):
    sheet = get_object_or_404(
        MonthlySalarySheet,
        id=salary_id,
    )

    if request.method != 'POST':
        return redirect(
            'salary_detail',
            salary_id=sheet.id,
        )

    form = (
        SalaryFinalApprovalForm(
            request.POST,
            salary_sheet=sheet,
        )
    )

    if not form.is_valid():
        add_form_errors_to_messages(
            request,
            form,
        )

        return redirect(
            'salary_detail',
            salary_id=sheet.id,
        )

    try:
        # Salary approval and employee-wallet credit are one Admin
        # action. The outer transaction guarantees all-or-nothing.
        with transaction.atomic():
            approved_sheet = (
                approve_salary_sheet(
                    sheet=sheet,
                    approved_by=request.user,
                )
            )

            # Safe/idempotent if the service already credited during
            # approve_salary_sheet(). It will reuse the same reference.
            credit_salary_to_employee_wallet(
                sheet=approved_sheet,
                created_by=request.user,
            )

        messages.success(
            request,
            (
                'Salary approved and locked. '
                'The approved final salary was credited '
                'to the employee wallet automatically.'
            )
        )

    except ValueError as error:
        messages.error(
            request,
            str(error),
        )

    return redirect(
        'salary_detail',
        salary_id=sheet.id,
    )


# ============================================================
# MONTHLY FINAL PAYROLL APPROVAL
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.approve_payroll_batch'
)
def payroll_batch_approve(
    request,
    batch_id,
):
    batch = get_object_or_404(
        PayrollBatch,
        id=batch_id,
    )

    if request.method != 'POST':
        return redirect_salary_month(
            batch.year,
            batch.month,
        )

    form = (
        PayrollBatchApprovalForm(
            request.POST,
            batch=batch,
        )
    )

    if not form.is_valid():
        add_form_errors_to_messages(
            request,
            form,
        )

        return redirect_salary_month(
            batch.year,
            batch.month,
        )

    try:
        # Keep monthly approval and any missing employee-wallet credits
        # inside one transaction. Normally each salary is already credited
        # at final approval; this also safely catches up any salary approved
        # through an older code path.
        with transaction.atomic():
            updated_batch = (
                approve_payroll_batch(
                    batch=batch,
                    approved_by=request.user,
                )
            )

            approved_sheets = (
                MonthlySalarySheet.objects
                .select_for_update()
                .filter(
                    batch=updated_batch,
                    status='approved',
                )
                .order_by(
                    'id'
                )
            )

            for approved_sheet in approved_sheets:
                credit_salary_to_employee_wallet(
                    sheet=approved_sheet,
                    created_by=request.user,
                )

        messages.success(
            request,
            (
                f'{get_salary_month_name(updated_batch.month)} '
                f'{updated_batch.year} payroll approved. '
                f'{updated_batch.approved_employee_count} '
                'salary sheet(s) locked. '
                'Approved salaries are credited to employee wallets automatically.'
            )
        )

    except ValueError as error:
        messages.error(
            request,
            str(error),
        )

    return redirect_salary_month(
        batch.year,
        batch.month,
    )


# ============================================================
# WALLET POSTING - MONTH
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.post_salary_wallet'
)
def payroll_wallet_post(
    request,
    batch_id,
):
    batch = get_object_or_404(
        PayrollBatch,
        id=batch_id,
    )

    if request.method != 'POST':
        return redirect_salary_month(
            batch.year,
            batch.month,
        )

    form = (
        PayrollWalletPostingForm(
            request.POST,
            batch=batch,
        )
    )

    if not form.is_valid():
        add_form_errors_to_messages(
            request,
            form,
        )

        return redirect_salary_month(
            batch.year,
            batch.month,
        )

    try:
        result = (
            post_payroll_batch_to_wallets(
                batch=batch,
                posted_by=request.user,
            )
        )

        reconciliation = (
            result[
                'reconciliation'
            ]
        )

        messages.success(
            request,
            (
                'Wallet posting completed. '
                f"Posted: {result['posted']}, "
                f"Already posted: "
                f"{result['already_posted']}. "
                f"Reconciled total: "
                f"{reconciliation['net_wallet_credit']}."
            )
        )

    except ValueError as error:
        messages.error(
            request,
            str(error),
        )

    return redirect_salary_month(
        batch.year,
        batch.month,
    )


# ============================================================
# CLOSE PAYROLL MONTH
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.close_payroll_batch'
)
def payroll_batch_close(
    request,
    batch_id,
):
    batch = get_object_or_404(
        PayrollBatch,
        id=batch_id,
    )

    if request.method != 'POST':
        return redirect_salary_month(
            batch.year,
            batch.month,
        )

    form = (
        PayrollBatchCloseForm(
            request.POST,
            batch=batch,
        )
    )

    if not form.is_valid():
        add_form_errors_to_messages(
            request,
            form,
        )

        return redirect_salary_month(
            batch.year,
            batch.month,
        )

    try:
        close_payroll_batch(
            batch=batch,
            closed_by=request.user,
            note=(
                form.cleaned_data.get(
                    'close_note',
                    '',
                )
            ),
        )

        messages.success(
            request,
            (
                f'{get_salary_month_name(batch.month)} '
                f'{batch.year} payroll closed successfully.'
            )
        )

    except ValueError as error:
        messages.error(
            request,
            str(error),
        )

    return redirect_salary_month(
        batch.year,
        batch.month,
    )


# ============================================================
# REOPEN PAYROLL MONTH
# ============================================================

@login_required
def payroll_batch_reopen(
    request,
    batch_id,
):
    batch = get_object_or_404(
        PayrollBatch,
        id=batch_id,
    )

    if request.method != 'POST':
        return redirect_salary_month(
            batch.year,
            batch.month,
        )

    if not (
        is_super_admin_user(
            request.user
        )
        or user_has_salary_permission(
            request.user,
            'reopen_payroll_batch',
        )
    ):
        return HttpResponseForbidden(
            (
                'You do not have permission '
                'to reopen payroll.'
            )
        )

    form = (
        PayrollBatchReopenForm(
            request.POST,
            batch=batch,
        )
    )

    if not form.is_valid():
        add_form_errors_to_messages(
            request,
            form,
        )

        return redirect_salary_month(
            batch.year,
            batch.month,
        )

    try:
        reopen_payroll_batch(
            batch=batch,
            reopened_by=request.user,
            reason=(
                form.cleaned_data[
                    'reopen_reason'
                ]
            ),
        )

        messages.success(
            request,
            (
                'Payroll reopened. '
                'Affected salaries can now be '
                'unlocked and corrected.'
            )
        )

    except ValueError as error:
        messages.error(
            request,
            str(error),
        )

    return redirect_salary_month(
        batch.year,
        batch.month,
    )


# ============================================================
# SALARY UNLOCK
# ============================================================

@login_required
def salary_unlock(
    request,
    salary_id,
):
    sheet = get_object_or_404(
        MonthlySalarySheet,
        id=salary_id,
    )

    if request.method != 'POST':
        return redirect(
            'salary_detail',
            salary_id=sheet.id,
        )

    if not (
        is_super_admin_user(
            request.user
        )
        or request.user.has_perm(
            'salary_management.unlock_salary'
        )
    ):
        return HttpResponseForbidden(
            (
                'Only authorized Admin can '
                'unlock approved salary.'
            )
        )

    unlock_reason = (
        request.POST
        .get(
            'unlock_reason',
            '',
        )
        .strip()
    )

    if not unlock_reason:
        messages.error(
            request,
            'Unlock reason is required.'
        )

        return redirect(
            'salary_detail',
            salary_id=sheet.id,
        )

    try:
        unlock_salary_sheet(
            sheet=sheet,
            unlocked_by=request.user,
            reason=unlock_reason,
        )

        messages.success(
            request,
            (
                'Salary unlocked safely. '
                'If a wallet credit existed it was '
                'reversed. Salary must now be '
                'recalculated and reviewed again.'
            )
        )

    except ValueError as error:
        messages.error(
            request,
            str(error),
        )

    return redirect(
        'salary_detail',
        salary_id=sheet.id,
    )


# ============================================================
# SALARY DELETE
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.delete_salary'
)
def salary_delete(
    request,
    salary_id,
):
    sheet = get_object_or_404(
        MonthlySalarySheet.objects
        .select_related(
            'batch',
            'employee',
        ),
        id=salary_id,
    )

    if request.method != 'POST':
        return redirect(
            'salary_detail',
            salary_id=sheet.id,
        )

    if sheet.status == 'approved':
        messages.error(
            request,
            (
                'Approved salary cannot be deleted. '
                'Unlock it first.'
            )
        )

        return redirect(
            'salary_detail',
            salary_id=sheet.id,
        )

    if (
        sheet.batch
        and sheet.batch.status == 'closed'
    ):
        messages.error(
            request,
            (
                'Closed payroll salary cannot '
                'be deleted. Reopen the payroll first.'
            )
        )

        return redirect(
            'salary_detail',
            salary_id=sheet.id,
        )

    form = SalaryDeleteForm(
        request.POST
    )

    if not form.is_valid():
        add_form_errors_to_messages(
            request,
            form,
        )

        return redirect(
            'salary_detail',
            salary_id=sheet.id,
        )

    employee_name = (
        get_employee_display_name(
            sheet.employee
        )
    )

    year = sheet.year
    month = sheet.month

    deleted_note = (
        form.cleaned_data[
            'deleted_note'
        ]
    )

    create_salary_audit_log(
        action='salary_deleted',
        created_by=request.user,
        payroll_batch=sheet.batch,
        salary_sheet=sheet,
        old_values={
            'employee_id':
                sheet.employee_id,

            'year':
                sheet.year,

            'month':
                sheet.month,

            'base_salary':
                sheet.base_salary,

            'final_salary':
                sheet.final_salary,
        },
        reason=deleted_note,
    )

    sheet.deleted_note = (
        deleted_note
    )

    sheet.deleted_by = (
        request.user
    )

    sheet.deleted_at = (
        timezone.now()
    )

    sheet.save(
        update_fields=[
            'deleted_note',
            'deleted_by',
            'deleted_at',
            'updated_at',
        ]
    )

    sheet.delete()

    messages.success(
        request,
        (
            f'{employee_name} salary sheet for '
            f'{month}/{year} deleted successfully.'
        )
    )

    return redirect_salary_month(
        year,
        month,
    )


# ============================================================
# EMPLOYEE SALARY SETUP LIST
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.view_salary_management'
)
def employee_salary_list(request):
    search = (
        request.GET
        .get(
            'search',
            '',
        )
        .strip()
    )

    factory_id = (
        request.GET
        .get(
            'factory',
            '',
        )
        .strip()
    )

    status = (
        request.GET
        .get(
            'status',
            '',
        )
        .strip()
        .lower()
    )

    setup_status = (
        request.GET
        .get(
            'setup_status',
            '',
        )
        .strip()
        .lower()
    )

    sort = (
        request.GET
        .get(
            'sort',
            'employee',
        )
        .strip()
    )

    direction = (
        request.GET
        .get(
            'direction',
            'asc',
        )
        .strip()
    )

    if direction not in [
        'asc',
        'desc',
    ]:
        direction = 'asc'

    sort_map = {
        'employee':
            'employee__first_name',

        'username':
            'employee__username',

        'salary':
            'monthly_salary',

        'factory':
            'employee__profile__factory__factory_name',

        'factory_no':
            'employee__profile__factory__factory_no',

        'status':
            'is_active',

        'created':
            'created_at',

        'updated':
            'updated_at',
    }

    if sort not in sort_map:
        sort = 'employee'

    sort_field = (
        sort_map[
            sort
        ]
    )

    if direction == 'desc':
        sort_field = (
            f'-{sort_field}'
        )

    salaries = (
        EmployeeSalary.objects
        .select_related(
            'employee',
            'employee__profile',
            'employee__profile__factory',
            'employee__attendance_map',

            'setup_approved_by',
            'setup_rejected_by',

            'created_by',
            'updated_by',
        )
    )

    all_salaries = (
        EmployeeSalary.objects
        .select_related(
            'employee',
            'employee__profile',
            'employee__profile__factory',
            'employee__attendance_map',
        )
        .order_by(
            'employee__first_name',
            'employee__username',
        )
    )

    all_factories = (
        get_factory_options()
    )

    # --------------------------------------------------------
    # SEARCH
    # --------------------------------------------------------

    if search:
        salaries = salaries.filter(
            Q(
                employee__username__icontains=search
            )
            | Q(
                employee__first_name__icontains=search
            )
            | Q(
                employee__last_name__icontains=search
            )
            | Q(
                employee__email__icontains=search
            )
            | Q(
                employee__profile__enrollid__icontains=search
            )
            | Q(
                employee__profile__machine_name__icontains=search
            )
            | Q(
                employee__profile__factory__factory_name__icontains=search
            )
            | Q(
                employee__profile__factory__factory_no__icontains=search
            )
            | Q(
                employee__attendance_map__machine_name__icontains=search
            )
            | Q(
                employee__attendance_map__enrollid__icontains=search
            )
        )

    # --------------------------------------------------------
    # FACTORY
    # --------------------------------------------------------

    if factory_id:
        try:
            selected_factory_id = int(
                factory_id
            )

        except (
            TypeError,
            ValueError,
        ):
            factory_id = ''

        else:
            if (
                Factory.objects
                .filter(
                    id=selected_factory_id
                )
                .exists()
            ):
                salaries = salaries.filter(
                    employee__profile__factory_id=(
                        selected_factory_id
                    )
                )

            else:
                factory_id = ''

    # --------------------------------------------------------
    # ACTIVE STATUS
    # --------------------------------------------------------

    if status == 'active':
        salaries = salaries.filter(
            is_active=True
        )

    elif status == 'inactive':
        salaries = salaries.filter(
            is_active=False
        )

    else:
        status = ''

    # --------------------------------------------------------
    # SETUP APPROVAL STATUS
    # --------------------------------------------------------

    if setup_status in [
        'draft',
        'approved',
        'rejected',
    ]:
        salaries = salaries.filter(
            setup_status=setup_status
        )

    else:
        setup_status = ''

    salaries = salaries.order_by(
        sort_field,
        'employee__username',
    )

    # --------------------------------------------------------
    # COUNTS
    # --------------------------------------------------------

    total_salaries = (
        EmployeeSalary.objects
        .count()
    )

    active_count = (
        EmployeeSalary.objects
        .filter(
            is_active=True
        )
        .count()
    )

    inactive_count = (
        EmployeeSalary.objects
        .filter(
            is_active=False
        )
        .count()
    )

    setup_pending_count = (
        EmployeeSalary.objects
        .filter(
            setup_status='draft'
        )
        .count()
    )

    setup_approved_count = (
        EmployeeSalary.objects
        .filter(
            setup_status='approved'
        )
        .count()
    )

    setup_rejected_count = (
        EmployeeSalary.objects
        .filter(
            setup_status='rejected'
        )
        .count()
    )

    filtered_salaries = (
        salaries.count()
    )

    total_fixed_salary = (
        salaries.aggregate(
            total=Sum(
                'monthly_salary'
            )
        )['total']
        or Decimal('0.00')
    )

    paginator = Paginator(
        salaries,
        20,
    )

    page_obj = (
        paginator.get_page(
            request.GET.get(
                'page'
            )
        )
    )

    # --------------------------------------------------------
    # HISTORY COUNTS
    # --------------------------------------------------------

    page_employee_ids = [
        item.employee_id
        for item
        in page_obj.object_list
    ]

    salary_sheet_counts = {
        row[
            'employee_id'
        ]:
            row[
                'count'
            ]

        for row in (
            MonthlySalarySheet.objects
            .filter(
                employee_id__in=(
                    page_employee_ids
                )
            )
            .values(
                'employee_id'
            )
            .annotate(
                count=Count(
                    'id'
                )
            )
        )
    }

    wallet_transaction_counts = {
        row[
            'employee_id'
        ]:
            row[
                'count'
            ]

        for row in (
            EmployeeWalletTransaction.objects
            .filter(
                employee_id__in=(
                    page_employee_ids
                )
            )
            .values(
                'employee_id'
            )
            .annotate(
                count=Count(
                    'id'
                )
            )
        )
    }

    for item in page_obj.object_list:
        item.salary_sheet_count = (
            salary_sheet_counts.get(
                item.employee_id,
                0,
            )
        )

        item.wallet_transaction_count = (
            wallet_transaction_counts.get(
                item.employee_id,
                0,
            )
        )

    query_without_page = (
        request.GET.copy()
    )

    query_without_page.pop(
        'page',
        None,
    )

    query_string = (
        query_without_page
        .urlencode()
    )

    return render(
        request,
        'backend/salary/employee_salary_list.html',
        {
            'page_obj':
                page_obj,

            'search':
                search,

            'factory_id':
                factory_id,

            'selected_factory':
                factory_id,

            'selected_status':
                status,

            'selected_setup_status':
                setup_status,

            'sort':
                sort,

            'direction':
                direction,

            'query_string':
                query_string,

            # ------------------------------------------------
            # COUNTS
            # ------------------------------------------------

            'total_salaries':
                total_salaries,

            'active_count':
                active_count,

            'inactive_count':
                inactive_count,

            'setup_pending_count':
                setup_pending_count,

            'setup_approved_count':
                setup_approved_count,

            'setup_rejected_count':
                setup_rejected_count,

            'filtered_salaries':
                filtered_salaries,

            'total_fixed_salary':
                total_fixed_salary,

            # ------------------------------------------------
            # SEARCH / FACTORY
            # ------------------------------------------------

            'all_salaries':
                all_salaries,

            'all_factories':
                all_factories,

            'factory_choices':
                all_factories,

            'factory_options':
                all_factories,

            # ------------------------------------------------
            # OLD COMPATIBILITY
            # ------------------------------------------------

            'factory_category':
                factory_id,

            'factory_no':
                '',

            'factory_category_options':
                [],

            'factory_no_options':
                [],

            # ------------------------------------------------
            # PERMISSIONS
            # ------------------------------------------------

            'can_approve_salary_setup':
                user_has_salary_permission(
                    request.user,
                    'approve_salary_setup',
                ),

            # ------------------------------------------------
            # SORT DIRECTIONS
            # ------------------------------------------------

            'employee_sort_direction':
                get_sort_link(
                    sort,
                    direction,
                    'employee',
                ),

            'salary_sort_direction':
                get_sort_link(
                    sort,
                    direction,
                    'salary',
                ),

            'factory_sort_direction':
                get_sort_link(
                    sort,
                    direction,
                    'factory',
                ),

            'factory_no_sort_direction':
                get_sort_link(
                    sort,
                    direction,
                    'factory_no',
                ),

            'status_sort_direction':
                get_sort_link(
                    sort,
                    direction,
                    'status',
                ),

            'created_sort_direction':
                get_sort_link(
                    sort,
                    direction,
                    'created',
                ),

            'updated_sort_direction':
                get_sort_link(
                    sort,
                    direction,
                    'updated',
                ),
        }
    )


# ============================================================
# EMPLOYEE SALARY CREATE
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.create_salary'
)
def employee_salary_create(request):
    if request.method == 'POST':
        form = EmployeeSalaryForm(
            request.POST
        )

        if form.is_valid():
            salary = (
                form.save(
                    commit=False
                )
            )

            # ------------------------------------------------
            # Every new salary setup requires Admin approval.
            # ------------------------------------------------

            salary.setup_status = (
                'draft'
            )

            salary.setup_approved_by = None
            salary.setup_approved_at = None

            salary.setup_rejected_by = None
            salary.setup_rejected_at = None
            salary.setup_rejection_reason = ''

            salary.created_by = (
                request.user
            )

            salary.updated_by = (
                request.user
            )

            salary.version += 1

            salary.save()

            get_or_create_employee_wallet(
                salary.employee
            )

            create_salary_audit_log(
                action='salary_setup_created',
                created_by=request.user,
                employee_salary=salary,
                new_values={
                    'monthly_salary':
                        salary.monthly_salary,

                    'is_active':
                        salary.is_active,

                    'setup_status':
                        salary.setup_status,
                },
            )

            messages.success(
                request,
                (
                    'Employee salary setup created '
                    'as Draft. Admin approval is '
                    'required before payroll can use it.'
                )
            )

            return redirect(
                'employee_salary_list'
            )

        add_form_errors_to_messages(
            request,
            form,
        )

    else:
        form = (
            EmployeeSalaryForm()
        )

    return render(
        request,
        'backend/salary/employee_salary_form.html',
        {
            'form':
                form,

            'page_title':
                'Create Employee Salary',

            'submit_text':
                'Create Salary',

            'is_update':
                False,
        }
    )


# ============================================================
# EMPLOYEE SALARY UPDATE
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.edit_salary'
)
def employee_salary_update(
    request,
    pk,
):
    salary = get_object_or_404(
        EmployeeSalary.objects
        .select_related(
            'employee',
            'employee__profile',
            'employee__profile__factory',
            'employee__attendance_map',
        ),
        pk=pk,
    )

    if request.method == 'POST':
        old_values = {
            'monthly_salary':
                salary.monthly_salary,

            'is_active':
                salary.is_active,

            'setup_status':
                salary.setup_status,
        }

        form = (
            EmployeeSalaryForm(
                request.POST,
                instance=salary,
                is_update=True,
            )
        )

        if form.is_valid():
            salary_obj = (
                form.save(
                    commit=False
                )
            )

            salary_obj.employee = (
                salary.employee
            )

            # ------------------------------------------------
            # Every modification needs approval again.
            # ------------------------------------------------

            salary_obj.setup_status = (
                'draft'
            )

            salary_obj.setup_approved_by = None
            salary_obj.setup_approved_at = None

            salary_obj.setup_rejected_by = None
            salary_obj.setup_rejected_at = None
            salary_obj.setup_rejection_reason = ''

            salary_obj.updated_by = (
                request.user
            )

            salary_obj.version += 1

            salary_obj.save()

            get_or_create_employee_wallet(
                salary_obj.employee
            )

            create_salary_audit_log(
                action='salary_setup_updated',
                created_by=request.user,
                employee_salary=salary_obj,
                old_values=old_values,
                new_values={
                    'monthly_salary':
                        salary_obj.monthly_salary,

                    'is_active':
                        salary_obj.is_active,

                    'setup_status':
                        salary_obj.setup_status,
                },
            )

            messages.success(
                request,
                (
                    'Employee salary setup updated '
                    'and moved to Draft. '
                    'Admin approval is required again.'
                )
            )

            return redirect(
                'employee_salary_list'
            )

        add_form_errors_to_messages(
            request,
            form,
        )

    else:
        form = (
            EmployeeSalaryForm(
                instance=salary,
                is_update=True,
            )
        )

    return render(
        request,
        'backend/salary/employee_salary_form.html',
        {
            'form':
                form,

            'salary':
                salary,

            'employee_name':
                get_employee_display_name(
                    salary.employee
                ),

            'employee_enrollid':
                get_employee_enrollid(
                    salary.employee
                ),

            'employee_factory':
                get_employee_factory_display(
                    salary.employee
                ),

            'page_title':
                'Update Employee Salary',

            'submit_text':
                'Update Salary',

            'is_update':
                True,
        }
    )


# ============================================================
# SALARY SETUP APPROVE / REJECT
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.approve_salary_setup'
)
def employee_salary_setup_review(
    request,
    pk,
):
    salary = get_object_or_404(
        EmployeeSalary.objects
        .select_related(
            'employee'
        ),
        pk=pk,
    )

    if request.method != 'POST':
        return redirect(
            'employee_salary_list'
        )

    form = (
        EmployeeSalarySetupApprovalForm(
            request.POST
        )
    )

    if not form.is_valid():
        add_form_errors_to_messages(
            request,
            form,
        )

        return redirect(
            'employee_salary_list'
        )

    action = (
        form.cleaned_data[
            'action'
        ]
    )

    reason = (
        form.cleaned_data.get(
            'reason',
            '',
        )
    )

    old_status = (
        salary.setup_status
    )

    if action == 'approve':
        salary.setup_status = (
            'approved'
        )

        salary.setup_approved_by = (
            request.user
        )

        salary.setup_approved_at = (
            timezone.now()
        )

        salary.setup_rejected_by = None
        salary.setup_rejected_at = None
        salary.setup_rejection_reason = ''

        audit_action = (
            'salary_setup_approved'
        )

        message = (
            'Employee salary setup approved.'
        )

    else:
        salary.setup_status = (
            'rejected'
        )

        salary.setup_rejected_by = (
            request.user
        )

        salary.setup_rejected_at = (
            timezone.now()
        )

        salary.setup_rejection_reason = (
            reason
        )

        salary.setup_approved_by = None
        salary.setup_approved_at = None

        audit_action = (
            'salary_setup_rejected'
        )

        message = (
            'Employee salary setup rejected.'
        )

    salary.version += 1

    salary.save(
        update_fields=[
            'setup_status',

            'setup_approved_by',
            'setup_approved_at',

            'setup_rejected_by',
            'setup_rejected_at',
            'setup_rejection_reason',

            'version',
            'updated_at',
        ]
    )

    create_salary_audit_log(
        action=audit_action,
        created_by=request.user,
        employee_salary=salary,
        old_values={
            'setup_status':
                old_status,
        },
        new_values={
            'setup_status':
                salary.setup_status,
        },
        reason=reason,
    )

    messages.success(
        request,
        message,
    )

    return redirect(
        'employee_salary_list'
    )


# ============================================================
# EMPLOYEE SALARY DELETE
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.delete_salary'
)
def employee_salary_delete(
    request,
    pk,
):
    salary = get_object_or_404(
        EmployeeSalary.objects
        .select_related(
            'employee'
        ),
        pk=pk,
    )

    if request.method != 'POST':
        return redirect(
            'employee_salary_list'
        )

    employee_name = (
        get_employee_display_name(
            salary.employee
        )
    )

    has_salary_history = (
        MonthlySalarySheet.objects
        .filter(
            employee=salary.employee
        )
        .exists()
    )

    if has_salary_history:
        messages.error(
            request,
            (
                'Salary setup cannot be permanently '
                'deleted because payroll history exists. '
                'Deactivate the salary setup instead.'
            )
        )

        return redirect(
            'employee_salary_list'
        )

    create_salary_audit_log(
        action='salary_setup_updated',
        created_by=request.user,
        employee_salary=salary,
        old_values={
            'monthly_salary':
                salary.monthly_salary,

            'is_active':
                salary.is_active,

            'setup_status':
                salary.setup_status,
        },
        reason=(
            'Salary setup permanently deleted '
            'before payroll history existed.'
        ),
    )

    salary.delete()

    messages.success(
        request,
        (
            'Salary setup permanently deleted '
            f'for {employee_name}.'
        )
    )

    return redirect(
        'employee_salary_list'
    )


# ============================================================
# EMPLOYEE SALARY BULK ACTION
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.edit_salary'
)
def employee_salary_bulk_action(request):
    if request.method != 'POST':
        return redirect(
            'employee_salary_list'
        )

    action = (
        request.POST
        .get(
            'bulk_action',
            '',
        )
        .strip()
    )

    selected_ids = (
        request.POST.getlist(
            'selected_ids'
        )
    )

    if not selected_ids:
        messages.error(
            request,
            (
                'Please select at least '
                'one salary setup.'
            )
        )

        return redirect(
            'employee_salary_list'
        )

    salaries = (
        EmployeeSalary.objects
        .select_related(
            'employee'
        )
        .filter(
            id__in=selected_ids
        )
    )

    if action in [
        'activate',
        'deactivate',
    ]:
        new_active = (
            action == 'activate'
        )

        updated = 0

        for salary in salaries:
            salary.is_active = (
                new_active
            )

            # Activation/deactivation is also a salary setup
            # modification and therefore requires approval.
            salary.setup_status = (
                'draft'
            )

            salary.setup_approved_by = None
            salary.setup_approved_at = None

            salary.updated_by = (
                request.user
            )

            salary.version += 1

            salary.save(
                update_fields=[
                    'is_active',
                    'setup_status',
                    'setup_approved_by',
                    'setup_approved_at',
                    'updated_by',
                    'version',
                    'updated_at',
                ]
            )

            create_salary_audit_log(
                action='salary_setup_updated',
                created_by=request.user,
                employee_salary=salary,
                new_values={
                    'is_active':
                        salary.is_active,

                    'setup_status':
                        salary.setup_status,
                },
                reason=(
                    'Bulk activation'
                    if new_active
                    else 'Bulk deactivation'
                ),
            )

            updated += 1

        messages.success(
            request,
            (
                f'{updated} salary setup(s) '
                'updated and moved to Draft '
                'for Admin approval.'
            )
        )

    elif action == 'approve':
        if not user_has_salary_permission(
            request.user,
            'approve_salary_setup',
        ):
            return HttpResponseForbidden(
                (
                    'You do not have permission '
                    'to approve salary setups.'
                )
            )

        approved = 0

        for salary in salaries.filter(
            setup_status='draft'
        ):
            salary.setup_status = (
                'approved'
            )

            salary.setup_approved_by = (
                request.user
            )

            salary.setup_approved_at = (
                timezone.now()
            )

            salary.setup_rejected_by = None
            salary.setup_rejected_at = None
            salary.setup_rejection_reason = ''

            salary.version += 1

            salary.save(
                update_fields=[
                    'setup_status',
                    'setup_approved_by',
                    'setup_approved_at',
                    'setup_rejected_by',
                    'setup_rejected_at',
                    'setup_rejection_reason',
                    'version',
                    'updated_at',
                ]
            )

            create_salary_audit_log(
                action='salary_setup_approved',
                created_by=request.user,
                employee_salary=salary,
                new_values={
                    'setup_status':
                        salary.setup_status,
                },
            )

            approved += 1

        messages.success(
            request,
            (
                f'{approved} salary setup(s) '
                'approved successfully.'
            )
        )

    elif action == 'delete':
        if not (
            is_super_admin_user(
                request.user
            )
            or request.user.has_perm(
                'salary_management.delete_salary'
            )
        ):
            return HttpResponseForbidden(
                (
                    'You do not have permission '
                    'to delete salary setups.'
                )
            )

        deletable_ids = []

        blocked = 0

        for salary in salaries:
            if (
                MonthlySalarySheet.objects
                .filter(
                    employee=salary.employee
                )
                .exists()
            ):
                blocked += 1

            else:
                deletable_ids.append(
                    salary.id
                )

        delete_count = (
            EmployeeSalary.objects
            .filter(
                id__in=deletable_ids
            )
            .count()
        )

        EmployeeSalary.objects.filter(
            id__in=deletable_ids
        ).delete()

        messages.success(
            request,
            (
                f'{delete_count} salary setup(s) '
                'deleted. '
                f'{blocked} setup(s) were protected '
                'because payroll history exists.'
            )
        )

    else:
        messages.error(
            request,
            'Invalid bulk action selected.'
        )

    return redirect(
        'employee_salary_list'
    )


# ============================================================
# EMPLOYEE WALLET LIST
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.view_employee_wallet'
)
def employee_wallet_list(request):
    search = (
        request.GET
        .get(
            'search',
            '',
        )
        .strip()
    )

    wallets = (
        EmployeeWallet.objects
        .select_related(
            'employee',
            'employee__profile',
            'employee__attendance_map',
        )
        .order_by(
            'employee__first_name',
            'employee__username',
        )
    )

    if search:
        wallets = wallets.filter(
            Q(
                employee__username__icontains=search
            )
            | Q(
                employee__first_name__icontains=search
            )
            | Q(
                employee__last_name__icontains=search
            )
            | Q(
                employee__email__icontains=search
            )
            | Q(
                employee__profile__enrollid__icontains=search
            )
            | Q(
                employee__profile__machine_name__icontains=search
            )
            | Q(
                employee__attendance_map__machine_name__icontains=search
            )
            | Q(
                employee__attendance_map__enrollid__icontains=search
            )
        )

    paginator = Paginator(
        wallets,
        20,
    )

    page_obj = (
        paginator.get_page(
            request.GET.get(
                'page'
            )
        )
    )

    summary = (
        wallets.aggregate(
            total_balance=Sum(
                'current_balance'
            ),

            total_salary_credit=Sum(
                'total_salary_credit'
            ),

            total_external_deposit=Sum(
                'total_external_deposit'
            ),

            total_paid=Sum(
                'total_paid'
            ),

            total_advance=Sum(
                'total_advance'
            ),
        )
    )

    return render(
        request,
        'backend/salary/wallet_list.html',
        {
            'page_obj':
                page_obj,

            'search':
                search,

            'total_balance':
                (
                    summary[
                        'total_balance'
                    ]
                    or Decimal('0.00')
                ),

            'total_salary_credit':
                (
                    summary[
                        'total_salary_credit'
                    ]
                    or Decimal('0.00')
                ),

            'total_external_deposit':
                (
                    summary[
                        'total_external_deposit'
                    ]
                    or Decimal('0.00')
                ),

            'total_paid':
                (
                    summary[
                        'total_paid'
                    ]
                    or Decimal('0.00')
                ),

            'total_advance':
                (
                    summary[
                        'total_advance'
                    ]
                    or Decimal('0.00')
                ),
        }
    )


# ============================================================
# EMPLOYEE WALLET DETAIL
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.view_employee_wallet'
)
def employee_wallet_detail(
    request,
    employee_id,
):
    employee = get_object_or_404(
        User.objects
        .select_related(
            'profile',
            'profile__factory',
            'attendance_map',
        ),
        id=employee_id,
    )

    wallet = (
        get_or_create_employee_wallet(
            employee
        )
    )

    transactions = (
        EmployeeWalletTransaction.objects
        .select_related(
            'created_by',
            'salary_sheet',
        )
        .filter(
            employee=employee
        )
        .order_by(
            '-created_at'
        )
    )

    paginator = Paginator(
        transactions,
        25,
    )

    page_obj = (
        paginator.get_page(
            request.GET.get(
                'page'
            )
        )
    )

    form = (
        EmployeeWalletTransactionForm(
            employee=employee
        )
    )

    return render(
        request,
        'backend/salary/wallet_detail.html',
        {
            'employee':
                employee,

            'employee_name':
                get_employee_display_name(
                    employee
                ),

            'employee_enrollid':
                get_employee_enrollid(
                    employee
                ),

            'employee_factory':
                get_employee_factory_display(
                    employee
                ),

            'wallet':
                wallet,

            'page_obj':
                page_obj,

            'form':
                form,
        }
    )


# ============================================================
# EMPLOYEE WALLET TRANSACTION CREATE
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.add_wallet_transaction'
)
def employee_wallet_transaction_create(
    request,
    employee_id=None,
):
    employee = None

    if employee_id:
        employee = get_object_or_404(
            User,
            id=employee_id,
        )

    if request.method == 'POST':
        form = (
            EmployeeWalletTransactionForm(
                request.POST,
                employee=employee,
            )
        )

        if form.is_valid():
            selected_employee = (
                form.cleaned_data[
                    'employee'
                ]
            )

            transaction_type = (
                form.cleaned_data[
                    'transaction_type'
                ]
            )

            amount = (
                form.cleaned_data[
                    'amount'
                ]
            )

            comment = (
                form.cleaned_data[
                    'comment'
                ]
            )

            try:
                if (
                    transaction_type
                    == 'external_deposit'
                ):
                    add_external_deposit(
                        employee=selected_employee,
                        amount=amount,
                        comment=comment,
                        created_by=request.user,
                    )

                elif (
                    transaction_type
                    == 'cash_payment'
                ):
                    add_cash_payment(
                        employee=selected_employee,
                        amount=amount,
                        comment=comment,
                        created_by=request.user,
                    )

                elif (
                    transaction_type
                    == 'advance_payment'
                ):
                    add_advance_payment(
                        employee=selected_employee,
                        amount=amount,
                        comment=comment,
                        created_by=request.user,
                    )

                elif transaction_type in [
                    'manual_credit',
                    'correction_credit',
                ]:
                    create_employee_wallet_transaction(
                        employee=selected_employee,
                        transaction_type=transaction_type,
                        direction='credit',
                        amount=amount,
                        comment=comment,
                        created_by=request.user,
                    )

                elif transaction_type in [
                    'manual_debit',
                    'correction_debit',
                ]:
                    create_employee_wallet_transaction(
                        employee=selected_employee,
                        transaction_type=transaction_type,
                        direction='debit',
                        amount=amount,
                        comment=comment,
                        created_by=request.user,
                    )

                else:
                    messages.error(
                        request,
                        (
                            'Invalid wallet '
                            'transaction type.'
                        )
                    )

                    if employee:
                        return redirect(
                            'employee_wallet_detail',
                            employee_id=(
                                employee.id
                            ),
                        )

                    return redirect(
                        'employee_wallet_list'
                    )

                messages.success(
                    request,
                    (
                        'Employee wallet transaction '
                        'saved successfully.'
                    )
                )

            except ValueError as error:
                messages.error(
                    request,
                    str(error),
                )

            if employee:
                return redirect(
                    'employee_wallet_detail',
                    employee_id=(
                        employee.id
                    ),
                )

            return redirect(
                'employee_wallet_detail',
                employee_id=(
                    selected_employee.id
                ),
            )

        add_form_errors_to_messages(
            request,
            form,
        )

    else:
        form = (
            EmployeeWalletTransactionForm(
                employee=employee
            )
        )

    return render(
        request,
        'backend/salary/wallet_transaction_form.html',
        {
            'form':
                form,

            'employee':
                employee,

            'page_title':
                'Add Wallet Transaction',

            'submit_text':
                'Save Transaction',
        }
    )


# ============================================================
# COMPANY WALLET DASHBOARD
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.view_company_wallet'
)
def company_wallet_dashboard(request):
    wallet = (
        get_or_create_company_wallet(
            created_by=request.user
        )
    )

    transactions = (
        CompanyWalletTransaction.objects
        .select_related(
            'employee',
            'created_by',
            'salary_sheet',
            'employee_wallet_transaction',
        )
        .filter(
            company_wallet=wallet
        )
        .order_by(
            '-created_at'
        )
    )

    paginator = Paginator(
        transactions,
        25,
    )

    page_obj = (
        paginator.get_page(
            request.GET.get(
                'page'
            )
        )
    )

    form = (
        CompanyWalletTransactionForm()
    )

    return render(
        request,
        'backend/salary/company_wallet_dashboard.html',
        {
            'wallet':
                wallet,

            'page_obj':
                page_obj,

            'form':
                form,
        }
    )


# ============================================================
# COMPANY WALLET TRANSACTION CREATE
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.add_company_wallet_transaction'
)
def company_wallet_transaction_create(request):
    if request.method == 'POST':
        form = (
            CompanyWalletTransactionForm(
                request.POST
            )
        )

        if form.is_valid():
            transaction_type = (
                form.cleaned_data[
                    'transaction_type'
                ]
            )

            amount = (
                form.cleaned_data[
                    'amount'
                ]
            )

            comment = (
                form.cleaned_data[
                    'comment'
                ]
            )

            if transaction_type in [
                'manual_cash_in',
                'correction_in',
            ]:
                direction = 'in'

            elif transaction_type in [
                'manual_cash_out',
                'correction_out',
            ]:
                direction = 'out'

            else:
                messages.error(
                    request,
                    (
                        'Invalid company wallet '
                        'transaction type.'
                    )
                )

                return redirect(
                    'company_wallet_dashboard'
                )

            try:
                create_company_wallet_transaction(
                    transaction_type=transaction_type,
                    direction=direction,
                    amount=amount,
                    comment=comment,
                    created_by=request.user,
                )

                messages.success(
                    request,
                    (
                        'Company wallet transaction '
                        'saved successfully.'
                    )
                )

            except ValueError as error:
                messages.error(
                    request,
                    str(error),
                )

            return redirect(
                'company_wallet_dashboard'
            )

        add_form_errors_to_messages(
            request,
            form,
        )

    return redirect(
        'company_wallet_dashboard'
    )