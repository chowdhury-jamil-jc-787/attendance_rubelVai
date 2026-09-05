from decimal import Decimal
from io import BytesIO

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q, Sum, Count
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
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
    get_salary_attendance_issue_details,
    force_approve_salary_attendance,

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


def get_selected_month_salary_sheets(
    year,
    month,
    salary_ids,
):
    """
    Return the exact selected salary sheets for one payroll month.

    The selected-ID count is preserved so missing / stale IDs are
    reported as skipped instead of silently disappearing.
    """
    unique_ids = list(
        dict.fromkeys(
            salary_ids
            or []
        )
    )

    if not unique_ids:
        return (
            [],
            [],
            0,
        )

    sheets = list(
        MonthlySalarySheet.objects
        .select_related(
            'employee',
            'batch',
        )
        .filter(
            id__in=unique_ids,
            year=year,
            month=month,
        )
        .order_by(
            'id'
        )
    )

    missing_count = (
        len(
            unique_ids
        )
        - len(
            sheets
        )
    )

    return (
        unique_ids,
        sheets,
        missing_count,
    )


def add_bulk_issue_messages(
    request,
    issues,
    *,
    label='Skipped',
    limit=6,
):
    """
    Show useful per-employee reasons without flooding the page with
    hundreds or thousands of notifications.

    The first few exact reasons are shown. The remaining count is
    summarized in one final warning.
    """
    if not issues:
        return

    visible_issues = (
        issues[
            :limit
        ]
    )

    for issue in visible_issues:
        messages.warning(
            request,
            f'{label}: {issue}',
        )

    remaining = (
        len(
            issues
        )
        - len(
            visible_issues
        )
    )

    if remaining > 0:
        messages.warning(
            request,
            (
                f'{remaining} more record(s) were not processed. '
                'Use the Salary Sheets workflow popup to review '
                'the remaining records.'
            ),
        )


def get_attendance_issue_text(
    sheet,
    error=None,
):
    """
    Prefer the actual attendance pending / recalculation reason over a
    generic "not ready" error so Admin can immediately understand what
    needs to be fixed.
    """
    reasons = []

    if (
        sheet.attendance_pending_reason
        and str(
            sheet.attendance_pending_reason
        ).strip()
    ):
        reasons.append(
            str(
                sheet.attendance_pending_reason
            ).strip()
        )

    if (
        sheet.is_recalculation_required
        and sheet.recalculation_reason
    ):
        reasons.append(
            str(
                sheet.recalculation_reason
            ).strip()
        )

    if (
        not reasons
        and error
    ):
        reasons.append(
            str(
                error
            ).strip()
        )

    if not reasons:
        reasons.append(
            (
                'Attendance is not ready for approval. '
                'Recalculate the salary after correcting '
                'attendance or leave data.'
            )
        )

    return ' '.join(
        reasons
    )


def get_calculation_issue_text(
    sheet,
    error=None,
):
    """
    Return the clearest available calculation problem for the list page.
    """
    reasons = []

    if (
        sheet.is_recalculation_required
        and sheet.recalculation_reason
    ):
        reasons.append(
            str(
                sheet.recalculation_reason
            ).strip()
        )

    if (
        sheet.review_message
        and str(
            sheet.review_message
        ).strip()
    ):
        reasons.append(
            str(
                sheet.review_message
            ).strip()
        )

    if (
        not reasons
        and error
    ):
        reasons.append(
            str(
                error
            ).strip()
        )

    if not reasons:
        reasons.append(
            'Salary calculation is not ready for approval.'
        )

    return ' '.join(
        reasons
    )


def sync_batch_after_attendance_review(
    year,
    month,
    approved_by,
):
    """
    Selected-row attendance approval uses the single-sheet service so
    skipped rows can report exact errors. This helper keeps the monthly
    batch phase in sync when all draft attendance is finally approved.
    """
    with transaction.atomic():
        batch = (
            PayrollBatch.objects
            .select_for_update()
            .filter(
                year=year,
                month=month,
            )
            .first()
        )

        if not batch:
            return

        if batch.status in [
            'approved',
            'wallet_posted',
            'closed',
        ]:
            return

        remaining = (
            MonthlySalarySheet.objects
            .filter(
                batch=batch,
                status='draft',
            )
            .exclude(
                attendance_review_status='approved'
            )
            .exists()
        )

        if remaining:
            return

        batch.status = (
            'salary_review'
        )

        batch.attendance_approved_by = (
            approved_by
        )

        batch.attendance_approved_at = (
            timezone.now()
        )

        batch.version += 1

        batch.save(
            update_fields=[
                'status',
                'attendance_approved_by',
                'attendance_approved_at',
                'version',
                'updated_at',
            ]
        )


def sync_batch_after_calculation_review(
    year,
    month,
    approved_by,
):
    """
    Keep the monthly batch phase aligned after selected calculation
    approvals.
    """
    with transaction.atomic():
        batch = (
            PayrollBatch.objects
            .select_for_update()
            .filter(
                year=year,
                month=month,
            )
            .first()
        )

        if not batch:
            return

        if batch.status in [
            'approved',
            'wallet_posted',
            'closed',
        ]:
            return

        remaining = (
            MonthlySalarySheet.objects
            .filter(
                batch=batch,
                status='draft',
            )
            .exclude(
                calculation_review_status='approved'
            )
            .exists()
        )

        if remaining:
            return

        batch.status = (
            'ready_for_approval'
        )

        batch.salary_review_approved_by = (
            approved_by
        )

        batch.salary_review_approved_at = (
            timezone.now()
        )

        batch.version += 1

        batch.save(
            update_fields=[
                'status',
                'salary_review_approved_by',
                'salary_review_approved_at',
                'version',
                'updated_at',
            ]
        )


def parse_workflow_deduction_request(
    request,
):
    """
    Parse the optional deduction decision posted by the unified Salary
    Sheets Final Approval popup.

    Empty decision means "keep each salary's current saved decision".

    No Deduction / Custom Deduction need an audit reason in the service.
    The list workflow supplies a deterministic audit reason when the UI
    does not ask the Admin to type one.
    """
    decision = (
        request.POST
        .get(
            'workflow_deduction_decision',
            '',
        )
        .strip()
        .lower()
    )

    if not decision:
        return (
            None,
            None,
            '',
        )

    if decision not in {
        'system',
        'no_deduction',
        'custom',
    }:
        raise ValueError(
            (
                'Choose Keep Current, System Deduction, '
                'No Deduction, or Custom Deduction.'
            )
        )

    custom_amount = None

    if decision == 'custom':
        raw_amount = (
            request.POST
            .get(
                'workflow_custom_deduction_amount',
                '',
            )
            .strip()
        )

        if not raw_amount:
            raise ValueError(
                (
                    'Custom deduction amount is required '
                    'when Custom Deduction is selected.'
                )
            )

        try:
            custom_amount = Decimal(
                raw_amount
            )

        except Exception as error:
            raise ValueError(
                'Enter a valid custom deduction amount.'
            ) from error

        if (
            not custom_amount.is_finite()
            or custom_amount
            < Decimal('0.00')
        ):
            raise ValueError(
                (
                    'Custom deduction must be a valid '
                    'non-negative amount.'
                )
            )

    reason = (
        request.POST
        .get(
            'workflow_deduction_reason',
            '',
        )
        .strip()
    )

    if (
        decision in [
            'no_deduction',
            'custom',
        ]
        and not reason
    ):
        reason = (
            'Deduction decision selected from the '
            'Salary Sheets final approval workflow.'
        )

    if decision == 'system':
        reason = ''

    return (
        decision,
        custom_amount,
        reason,
    )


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
# SALARY SHEETS AJAX / WORKFLOW HELPERS
# ============================================================

def is_salary_workflow_json_request(request):
    """
    Salary Sheets popup actions post workflow_ajax=1.

    X-Requested-With is also accepted for compatibility with normal
    fetch/AJAX clients. Existing non-AJAX forms keep their current
    redirect + Django messages behaviour.
    """
    ajax_flag = (
        request.POST.get(
            'workflow_ajax',
            '',
        )
        or request.GET.get(
            'workflow_ajax',
            '',
        )
    )

    if str(ajax_flag).strip().lower() in {
        '1',
        'true',
        'yes',
        'on',
    }:
        return True

    return (
        request.headers.get(
            'X-Requested-With',
            '',
        )
        == 'XMLHttpRequest'
    )


def get_form_error_list(form):
    """
    JSON-safe form errors for the unified Salary Sheets popup.
    """
    errors = []

    for field, field_errors in form.errors.items():
        label = (
            field
            .replace(
                '_',
                ' ',
            )
            .title()
        )

        for error in field_errors:
            if field == '__all__':
                errors.append(
                    str(error)
                )
            else:
                errors.append(
                    f'{label}: {error}'
                )

    return errors


def salary_workflow_json_error(
    message,
    *,
    status=400,
    errors=None,
    **extra,
):
    payload = {
        'ok': False,
        'message': str(message),
        'errors': (
            errors
            if errors is not None
            else [str(message)]
        ),
    }

    payload.update(
        extra
    )

    return JsonResponse(
        payload,
        status=status,
    )


def get_salary_sheet_state_payload(sheet):
    """
    Compact state returned after popup workflow actions.

    This lets the Salary Sheets JavaScript update its selected-row
    workflow state without guessing what the backend actually saved.
    """
    return {
        'id': sheet.id,
        'employee_id': sheet.employee_id,
        'employee': (
            get_employee_display_name(
                sheet.employee
            )
        ),
        'status': sheet.status,
        'attendance_review_status': (
            sheet.attendance_review_status
        ),
        'attendance_pending_reason': (
            sheet.attendance_pending_reason
            or ''
        ),
        'calculation_review_status': (
            sheet.calculation_review_status
        ),
        'calculation_exception_reason': (
            sheet.calculation_exception_reason
            or ''
        ),
        'review_message': (
            sheet.review_message
            or ''
        ),
        'is_recalculation_required': bool(
            sheet.is_recalculation_required
        ),
        'recalculation_reason': (
            sheet.recalculation_reason
            or ''
        ),
        'deduction_decision': (
            sheet.deduction_decision
            or 'system'
        ),
        'custom_deduction_amount': (
            str(
                sheet.custom_deduction_amount
            )
            if (
                sheet.custom_deduction_amount
                is not None
            )
            else ''
        ),
        'system_total_deduction': str(
            sheet.system_total_deduction
        ),
        'effective_deduction': str(
            sheet.effective_deduction
        ),
        'total_deduction': str(
            sheet.total_deduction
        ),
        'base_salary': str(
            sheet.base_salary
        ),
        'bonus_amount': str(
            sheet.bonus_amount
        ),
        'final_salary': str(
            sheet.final_salary
        ),
        'wallet_status': (
            sheet.wallet_status
        ),
        'is_wallet_credited': bool(
            sheet.is_wallet_credited
        ),
    }


def get_salary_sheet_states(
    year,
    month,
    salary_ids=None,
):
    queryset = (
        MonthlySalarySheet.objects
        .select_related(
            'employee',
        )
        .filter(
            year=year,
            month=month,
        )
        .order_by(
            'id'
        )
    )

    if salary_ids:
        queryset = queryset.filter(
            id__in=salary_ids
        )

    return [
        get_salary_sheet_state_payload(
            sheet
        )
        for sheet in queryset
    ]


def get_salary_attendance_workflow_payload(
    sheet,
    user,
):
    """
    Exact attendance blocking information for one salary row.

    Raw punch/leave/shift data is inspected by the service. The view
    only adds permission/action information needed by the popup.
    """
    sheet = (
        MonthlySalarySheet.objects
        .select_related(
            'employee',
            'batch',
        )
        .get(
            id=sheet.id
        )
    )

    details = (
        get_salary_attendance_issue_details(
            sheet
        )
    )

    force_allowed = (
        bool(
            getattr(
                user,
                'is_superuser',
                False,
            )
        )
        and sheet.status != 'approved'
        and sheet.attendance_review_status != 'approved'
        and details.get(
            'can_force_approve',
            False,
        )
    )

    recalculate_allowed = (
        can_edit_salary_sheet(
            user,
            sheet,
        )
    )

    details[
        'can_force_approve'
    ] = force_allowed

    details[
        'can_recalculate'
    ] = recalculate_allowed

    details[
        'raw_attendance_edit_available'
    ] = False

    details[
        'raw_attendance_edit_message'
    ] = (
        'The salary workflow can identify the exact missing punch '
        'date, but raw attendance editing requires the Attendance '
        'module write workflow. No raw punch is fabricated here.'
    )

    details[
        'salary_state'
    ] = get_salary_sheet_state_payload(
        sheet
    )

    if (
        sheet.attendance_review_status
        == 'approved'
    ):
        details[
            'next_step'
        ] = 'calculation'
    else:
        details[
            'next_step'
        ] = 'attendance'

    return details


# ============================================================
# SALARY LIST FILTER
# ============================================================

def get_problem_employee_query():
    """
    One shared definition for Salary Sheets rows that need attention.

    Normal workflow states such as Attendance Ready or Calculation Ready
    are not problems. A row is a Problem Employee only when there is a
    real correction/review blocker or warning message.
    """
    return (
        Q(status='draft')
        & (
            Q(attendance_review_status='rejected')
            | (
                Q(attendance_pending_reason__isnull=False)
                & ~Q(attendance_pending_reason='')
            )
            | Q(
                calculation_review_status__in=[
                    'exception',
                    'rejected',
                    'recalculation_required',
                ]
            )
            | Q(is_recalculation_required=True)
            | (
                Q(review_message__isnull=False)
                & ~Q(review_message='')
            )
        )
    )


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

    factory = (
        request.GET
        .get(
            'factory',
            '',
        )
        .strip()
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
    # FACTORY FILTER
    # --------------------------------------------------------

    if factory:
        try:
            selected_factory_id = int(
                factory
            )

        except (
            TypeError,
            ValueError,
        ):
            factory = ''

        else:
            if Factory.objects.filter(
                id=selected_factory_id
            ).exists():
                sheets = sheets.filter(
                    employee__profile__factory_id=(
                        selected_factory_id
                    )
                )

            else:
                factory = ''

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

    elif review == 'problem':
        sheets = sheets.filter(
            get_problem_employee_query()
        )

    elif review == 'ok':
        sheets = sheets.exclude(
            get_problem_employee_query()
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

        'factory':
            factory,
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

    factory_choices = (
        get_factory_options()
    )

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

    if filters['factory']:
        all_salary_sheets = (
            all_salary_sheets
            .filter(
                employee__profile__factory_id=(
                    int(
                        filters['factory']
                    )
                )
            )
        )


    month_total_sheets = (
        all_salary_sheets.count()
    )

    problem_employee_count = (
        all_salary_sheets
        .filter(
            get_problem_employee_query()
        )
        .count()
    )

    all_ok_employee_count = max(
        month_total_sheets
        - problem_employee_count,
        0,
    )

    month_approved_count = (
        all_salary_sheets
        .filter(
            status='approved'
        )
        .count()
    )

    salary_pdf_ready = bool(
        month_total_sheets
        and month_approved_count
        == month_total_sheets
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

            'selected_factory':
                filters[
                    'factory'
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

            'factory_choices':
                factory_choices,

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

            'problem_employee_count':
                problem_employee_count,

            'all_ok_employee_count':
                all_ok_employee_count,

            'month_approved_count':
                month_approved_count,

            'salary_pdf_ready':
                salary_pdf_ready,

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
                month_total_sheets,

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

            # Force Attendance is intentionally stricter than normal
            # attendance approval. The service requires Django
            # is_superuser so the UI must expose it under the same rule.
            'can_force_attendance':
                bool(
                    request.user.is_superuser
                ),

            'can_recalculate_salary':
                (
                    is_super_admin_user(
                        request.user
                    )
                    or request.user.has_perm(
                        'salary_management.edit_salary'
                    )
                    or request.user.has_perm(
                        'salary_management.create_salary'
                    )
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
# APPROVED MONTH SALARY PDF
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.view_salary_management'
)
def salary_export_pdf(request):
    """
    Download the complete salary report for one month.

    Server-side safety rule:
    PDF generation is allowed only after every generated salary sheet
    in the requested month is finally approved.
    """
    try:
        year = int(
            request.GET.get(
                'year',
                '',
            )
        )

        month = int(
            request.GET.get(
                'month',
                '',
            )
        )

    except (TypeError, ValueError):
        return HttpResponse(
            'Valid payroll year and month are required.',
            status=400,
        )

    if (
        year < 2000
        or year > 2100
        or month < 1
        or month > 12
    ):
        return HttpResponse(
            'Valid payroll year and month are required.',
            status=400,
        )

    factory_value = (
        request.GET
        .get(
            'factory',
            '',
        )
        .strip()
    )

    selected_factory = None

    if factory_value:
        try:
            factory_id = int(
                factory_value
            )

        except (
            TypeError,
            ValueError,
        ):
            return HttpResponse(
                'Valid factory is required.',
                status=400,
            )

        selected_factory = (
            Factory.objects
            .filter(
                id=factory_id
            )
            .first()
        )

        if not selected_factory:
            return HttpResponse(
                'Selected factory was not found.',
                status=404,
            )

    sheets_queryset = (
        MonthlySalarySheet.objects
        .select_related(
            'employee',
            'employee__profile',
            'employee__profile__factory',
            'employee__profile__department',
            'employee__attendance_map',
        )
        .filter(
            year=year,
            month=month,
        )
        .order_by(
            'employee__first_name',
            'employee__username',
        )
    )

    if selected_factory:
        sheets_queryset = (
            sheets_queryset
            .filter(
                employee__profile__factory=(
                    selected_factory
                )
            )
        )

    sheets = list(
        sheets_queryset
    )

    if not sheets:
        if selected_factory:
            return HttpResponse(
                (
                    'No generated salary records were found for '
                    'this factory in this month.'
                ),
                status=404,
            )

        return HttpResponse(
            'No generated salary records were found for this month.',
            status=404,
        )

    not_approved = [
        sheet
        for sheet in sheets
        if sheet.status != 'approved'
    ]

    if not_approved:
        return HttpResponse(
            (
                'PDF is available only after every generated salary '
                'record for this month is finally approved.'
            ),
            status=409,
        )

    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib.units import inch
        from reportlab.platypus import (
            SimpleDocTemplate,
            Table,
            TableStyle,
            Paragraph,
            Spacer,
        )
    except Exception:
        return HttpResponse(
            (
                'PDF export requires reportlab. '
                'Install it using: pip install reportlab'
            ),
            status=500,
        )

    buffer = BytesIO()

    document = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        rightMargin=0.22 * inch,
        leftMargin=0.22 * inch,
        topMargin=0.3 * inch,
        bottomMargin=0.3 * inch,
    )

    styles = getSampleStyleSheet()

    month_name = get_salary_month_name(
        month
    )

    report_title = (
        f'{month_name} {year} Approved Salary Report'
    )

    if selected_factory:
        report_title = (
            f'{report_title} - {selected_factory}'
        )

    title = Paragraph(
        report_title,
        styles['Title'],
    )

    total_base = sum(
        (
            sheet.approved_base_salary
            if sheet.approved_base_salary is not None
            else sheet.base_salary
        )
        for sheet in sheets
    )

    total_system_deduction = sum(
        sheet.system_total_deduction
        for sheet in sheets
    )

    total_deduction = sum(
        (
            sheet.approved_total_deduction
            if sheet.approved_total_deduction is not None
            else sheet.total_deduction
        )
        for sheet in sheets
    )

    total_bonus = sum(
        (
            sheet.approved_bonus_amount
            if sheet.approved_bonus_amount is not None
            else sheet.bonus_amount
        )
        for sheet in sheets
    )

    total_final = sum(
        (
            sheet.approved_final_salary
            if sheet.approved_final_salary is not None
            else sheet.final_salary
        )
        for sheet in sheets
    )

    factory_text = (
        f'Factory: {selected_factory} &nbsp;&nbsp; '
        if selected_factory
        else ''
    )

    subtitle = Paragraph(
        (
            f'{factory_text}'
            f'Employees: {len(sheets)} &nbsp;&nbsp; '
            f'Base: {total_base:.2f} &nbsp;&nbsp; '
            f'Deduction: {total_deduction:.2f} &nbsp;&nbsp; '
            f'Bonus: {total_bonus:.2f} &nbsp;&nbsp; '
            f'Final: {total_final:.2f}'
        ),
        styles['Normal'],
    )

    table_data = [[
        'SL',
        'Employee',
        'Enroll',
        'Department',
        'Base',
        'System Ded.',
        'Final Ded.',
        'Bonus',
        'Final Salary',
        'Attendance',
        'Calculation',
        'Wallet',
        'Sign',
    ]]

    for serial_no, sheet in enumerate(
        sheets,
        start=1,
    ):
        employee = sheet.employee

        profile = getattr(
            employee,
            'profile',
            None,
        )

        department = (
            getattr(
                profile,
                'department',
                None,
            )
            if profile
            else None
        )

        department_name = (
            getattr(
                department,
                'department_name',
                None,
            )
            or '-'
        )

        table_data.append([
            serial_no,
            get_employee_display_name(
                employee
            ),
            get_employee_enrollid(
                employee
            ) or '-',
            department_name,
            f'{sheet.base_salary:.2f}',
            f'{sheet.system_total_deduction:.2f}',
            f'{sheet.total_deduction:.2f}',
            f'{sheet.bonus_amount:.2f}',
            f'{sheet.final_salary:.2f}',
            sheet.get_attendance_review_status_display(),
            sheet.get_calculation_review_status_display(),
            sheet.get_wallet_status_display(),
            '',
        ])

    total_row_index = len(
        table_data
    )

    table_data.append([
        '',
        'TOTAL',
        '',
        '',
        f'{total_base:.2f}',
        f'{total_system_deduction:.2f}',
        f'{total_deduction:.2f}',
        f'{total_bonus:.2f}',
        f'{total_final:.2f}',
        '',
        '',
        '',
        '',
    ])

    table = Table(
        table_data,
        repeatRows=1,
        colWidths=[
            .32 * inch,
            1.35 * inch,
            .52 * inch,
            1.10 * inch,
            .72 * inch,
            .78 * inch,
            .72 * inch,
            .62 * inch,
            .80 * inch,
            .82 * inch,
            .82 * inch,
            .68 * inch,
            .95 * inch,
        ],
    )

    table.setStyle(
        TableStyle([
            (
                'BACKGROUND',
                (0, 0),
                (-1, 0),
                colors.HexColor('#1F2937'),
            ),
            (
                'TEXTCOLOR',
                (0, 0),
                (-1, 0),
                colors.white,
            ),
            (
                'FONTNAME',
                (0, 0),
                (-1, 0),
                'Helvetica-Bold',
            ),
            (
                'FONTSIZE',
                (0, 0),
                (-1, 0),
                8,
            ),
            (
                'FONTSIZE',
                (0, 1),
                (-1, -1),
                7,
            ),
            (
                'ALIGN',
                (0, 0),
                (-1, 0),
                'CENTER',
            ),
            (
                'VALIGN',
                (0, 0),
                (-1, -1),
                'MIDDLE',
            ),
            (
                'TOPPADDING',
                (0, 0),
                (-1, 0),
                5,
            ),
            (
                'BOTTOMPADDING',
                (0, 0),
                (-1, 0),
                5,
            ),
            (
                'ALIGN',
                (0, 1),
                (0, -1),
                'CENTER',
            ),
            (
                'ALIGN',
                (1, 1),
                (1, -1),
                'LEFT',
            ),
            (
                'ALIGN',
                (2, 1),
                (2, -1),
                'CENTER',
            ),
            (
                'ALIGN',
                (3, 1),
                (3, -1),
                'LEFT',
            ),
            (
                'ALIGN',
                (4, 1),
                (8, -1),
                'RIGHT',
            ),
            (
                'ALIGN',
                (9, 1),
                (12, -1),
                'CENTER',
            ),
            (
                'GRID',
                (0, 0),
                (-1, -1),
                .25,
                colors.HexColor('#D1D5DB'),
            ),
            (
                'ROWBACKGROUNDS',
                (0, 1),
                (-1, total_row_index - 1),
                [
                    colors.white,
                    colors.HexColor('#F9FAFB'),
                ],
            ),
            (
                'BACKGROUND',
                (0, total_row_index),
                (-1, total_row_index),
                colors.HexColor('#F3F4F6'),
            ),
            (
                'FONTNAME',
                (0, total_row_index),
                (-1, total_row_index),
                'Helvetica-Bold',
            ),
            (
                'LINEABOVE',
                (0, total_row_index),
                (-1, total_row_index),
                .75,
                colors.HexColor('#9CA3AF'),
            ),
        ])
    )

    document.build([
        title,
        Spacer(1, .08 * inch),
        subtitle,
        Spacer(1, .16 * inch),
        table,
    ])

    pdf = buffer.getvalue()
    buffer.close()

    if selected_factory:
        filename = (
            f'salary_report_{year}_{month:02d}'
            f'_factory_{selected_factory.id}.pdf'
        )

    else:
        filename = (
            f'salary_report_{year}_{month:02d}.pdf'
        )

    response = HttpResponse(
        pdf,
        content_type='application/pdf',
    )

    response['Content-Disposition'] = (
        f'attachment; filename="{filename}"'
    )

    return response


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
    """
    Existing detail-page attendance review plus Salary Sheets popup
    support.

    GET ?workflow_ajax=1
        Return the exact blocking attendance issues for this salary.

    POST workflow_action=recalculate
        Refresh the salary from current attendance/leave/shift data.
        This does not fabricate or edit raw attendance.

    POST workflow_action=force_approve
        Superuser-only emergency Attendance Approval. The service
        recalculates first when the snapshot is stale, records the
        original problem in audit history, then moves the salary to
        Calculation Review.

    Existing detail-page approve/reject POST remains unchanged.
    """
    sheet = get_object_or_404(
        MonthlySalarySheet.objects
        .select_related(
            'employee',
            'batch',
        ),
        id=salary_id,
    )

    wants_json = (
        is_salary_workflow_json_request(
            request
        )
    )

    # --------------------------------------------------------
    # POPUP ISSUE DETAILS
    # --------------------------------------------------------

    if request.method == 'GET':
        if wants_json:
            try:
                details = (
                    get_salary_attendance_workflow_payload(
                        sheet=sheet,
                        user=request.user,
                    )
                )

            except ValueError as error:
                return salary_workflow_json_error(
                    str(error)
                )

            return JsonResponse({
                'ok': True,
                'message': (
                    'Attendance workflow details loaded.'
                ),
                'attendance': details,
            })

        return redirect(
            'salary_detail',
            salary_id=sheet.id,
        )

    # --------------------------------------------------------
    # SALARY SHEETS POPUP ACTIONS
    # --------------------------------------------------------

    workflow_action = (
        request.POST.get(
            'workflow_action',
            '',
        )
        .strip()
        .lower()
    )

    if workflow_action:
        if workflow_action == 'recalculate':
            if not can_edit_salary_sheet(
                request.user,
                sheet,
            ):
                return salary_workflow_json_error(
                    (
                        'This salary cannot be recalculated. '
                        'Approved/closed salaries must use the '
                        'appropriate Unlock/Reopen workflow first.'
                    ),
                    status=403,
                )

            try:
                refreshed_sheet, refresh_status = (
                    generate_salary_for_employee(
                        employee=sheet.employee,
                        year=sheet.year,
                        month=sheet.month,
                        generated_by=request.user,
                        batch=sheet.batch,
                    )
                )

                if refreshed_sheet is None:
                    raise ValueError(
                        (
                            'Salary could not be recalculated: '
                            f'{refresh_status}.'
                        )
                    )

                details = (
                    get_salary_attendance_workflow_payload(
                        sheet=refreshed_sheet,
                        user=request.user,
                    )
                )

            except ValueError as error:
                return salary_workflow_json_error(
                    str(error)
                )

            return JsonResponse({
                'ok': True,
                'message': (
                    'Salary recalculated from the latest '
                    'attendance, leave and shift data.'
                ),
                'attendance': details,
                'state': details[
                    'salary_state'
                ],
            })

        if workflow_action == 'force_approve':
            if not request.user.is_superuser:
                return salary_workflow_json_error(
                    (
                        'Only Super Admin can use '
                        'Force Attendance Approval.'
                    ),
                    status=403,
                )

            reason = (
                request.POST.get(
                    'force_reason',
                    '',
                )
                .strip()
            )

            if not reason:
                return salary_workflow_json_error(
                    (
                        'Force Attendance Approval reason '
                        'is required.'
                    ),
                    errors=[
                        (
                            'Reason is required. Enter why the '
                            'current attendance snapshot can be '
                            'accepted before continuing.'
                        )
                    ],
                )

            try:
                updated_sheet = (
                    force_approve_salary_attendance(
                        sheet=sheet,
                        approved_by=request.user,
                        reason=reason,
                    )
                )

                sync_batch_after_attendance_review(
                    year=updated_sheet.year,
                    month=updated_sheet.month,
                    approved_by=request.user,
                )

                details = (
                    get_salary_attendance_workflow_payload(
                        sheet=updated_sheet,
                        user=request.user,
                    )
                )

            except (
                ValueError,
                MonthlySalarySheet.DoesNotExist,
            ) as error:
                return salary_workflow_json_error(
                    str(error)
                )

            return JsonResponse({
                'ok': True,
                'message': (
                    'Attendance force approved. '
                    'Calculation Review is now the next step.'
                ),
                'attendance': details,
                'state': details[
                    'salary_state'
                ],
            })

        if workflow_action == 'approve':
            try:
                updated_sheet = (
                    approve_salary_attendance(
                        sheet=sheet,
                        approved_by=request.user,
                    )
                )

                sync_batch_after_attendance_review(
                    year=updated_sheet.year,
                    month=updated_sheet.month,
                    approved_by=request.user,
                )

                details = (
                    get_salary_attendance_workflow_payload(
                        sheet=updated_sheet,
                        user=request.user,
                    )
                )

            except ValueError as error:
                try:
                    details = (
                        get_salary_attendance_workflow_payload(
                            sheet=sheet,
                            user=request.user,
                        )
                    )
                except Exception:
                    details = None

                return salary_workflow_json_error(
                    str(error),
                    attendance=details,
                )

            return JsonResponse({
                'ok': True,
                'message': (
                    'Attendance approved. '
                    'Calculation Review is now the next step.'
                ),
                'attendance': details,
                'state': details[
                    'salary_state'
                ],
            })

        return salary_workflow_json_error(
            'Invalid attendance workflow action.'
        )

    # --------------------------------------------------------
    # EXISTING DETAIL-PAGE FORM
    # --------------------------------------------------------

    form = (
        SalaryAttendanceReviewForm(
            request.POST,
            salary_sheet=sheet,
        )
    )

    if not form.is_valid():
        if wants_json:
            errors = (
                get_form_error_list(
                    form
                )
            )

            return salary_workflow_json_error(
                (
                    errors[0]
                    if errors
                    else 'Attendance review could not be processed.'
                ),
                errors=errors,
            )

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

            success_message = (
                'Attendance approved. '
                'Salary calculation is now '
                'ready for Admin review.'
            )

        else:
            reject_salary_attendance(
                sheet=sheet,
                rejected_by=request.user,
                reason=reason,
            )

            success_message = (
                'Attendance rejected successfully.'
            )

    except ValueError as error:
        if wants_json:
            return salary_workflow_json_error(
                str(error)
            )

        messages.error(
            request,
            str(error),
        )

    else:
        if wants_json:
            sheet.refresh_from_db()

            return JsonResponse({
                'ok': True,
                'message': success_message,
                'state': (
                    get_salary_sheet_state_payload(
                        sheet
                    )
                ),
            })

        messages.success(
            request,
            success_message,
        )

    return redirect(
        'salary_detail',
        salary_id=sheet.id,
    )


# ============================================================
# BULK ATTENDANCE APPROVAL / POPUP ATTENDANCE FIX FLOW
# ============================================================

@login_required
@permission_required_custom(
    'salary_management.approve_salary_attendance'
)
def salary_bulk_attendance_approve(
    request,
):
    """
    Salary Sheets attendance step.

    Normal action (default):
        approve selected Attendance Ready salaries.

    workflow_action=recalculate:
        refresh selected draft salaries from the latest attendance,
        leave and shift data. This is what the popup uses after an
        underlying attendance problem has been fixed.

    workflow_action=force_approve:
        Superuser-only emergency acceptance of the current generated
        attendance snapshot. A reason is mandatory. The service never
        fabricates raw punches and moves each accepted salary to the
        Calculation step.

    workflow_ajax=1:
        return JSON with exact per-employee issues instead of redirecting
        and hiding the reason in page messages.
    """
    if request.method != 'POST':
        return redirect(
            'salary_list'
        )

    wants_json = (
        is_salary_workflow_json_request(
            request
        )
    )

    form = (
        SalaryBulkAttendanceApprovalForm(
            request.POST
        )
    )

    if not form.is_valid():
        errors = (
            get_form_error_list(
                form
            )
        )

        if wants_json:
            return salary_workflow_json_error(
                (
                    errors[0]
                    if errors
                    else 'Attendance workflow request is invalid.'
                ),
                errors=errors,
            )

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

    workflow_action = (
        request.POST.get(
            'workflow_action',
            'approve',
        )
        .strip()
        .lower()
        or 'approve'
    )

    if workflow_action not in {
        'approve',
        'recalculate',
        'force_approve',
    }:
        if wants_json:
            return salary_workflow_json_error(
                'Invalid Attendance workflow action.'
            )

        messages.error(
            request,
            'Invalid Attendance workflow action.',
        )

        return redirect_salary_month(
            year,
            month,
        )

    if (
        workflow_action in {
            'recalculate',
            'force_approve',
        }
        and not salary_ids
    ):
        message = (
            'Select at least one salary for this Attendance action.'
        )

        if wants_json:
            return salary_workflow_json_error(
                message
            )

        messages.error(
            request,
            message,
        )

        return redirect_salary_month(
            year,
            month,
        )

    issues = []

    # --------------------------------------------------------
    # SELECTED ROWS
    # --------------------------------------------------------

    if salary_ids:
        (
            unique_salary_ids,
            selected_sheets,
            missing_count,
        ) = (
            get_selected_month_salary_sheets(
                year=year,
                month=month,
                salary_ids=salary_ids,
            )
        )

        processed = 0
        skipped = (
            missing_count
        )

        if missing_count:
            issues.append(
                (
                    f'{missing_count} selected record(s) '
                    'no longer exist in this payroll month.'
                )
            )

        # ----------------------------------------------------
        # RECALCULATE / REFRESH
        # ----------------------------------------------------

        if workflow_action == 'recalculate':
            for sheet in selected_sheets:
                if not can_edit_salary_sheet(
                    request.user,
                    sheet,
                ):
                    skipped += 1

                    issues.append(
                        (
                            f'{get_employee_display_name(sheet.employee)}: '
                            'Salary cannot be recalculated while it is '
                            'approved or the payroll month is closed.'
                        )
                    )

                    continue

                try:
                    refreshed_sheet, refresh_status = (
                        generate_salary_for_employee(
                            employee=sheet.employee,
                            year=sheet.year,
                            month=sheet.month,
                            generated_by=request.user,
                            batch=sheet.batch,
                        )
                    )

                    if refreshed_sheet is None:
                        raise ValueError(
                            refresh_status
                            or 'Salary could not be recalculated.'
                        )

                except ValueError as error:
                    skipped += 1

                    issues.append(
                        (
                            f'{get_employee_display_name(sheet.employee)}: '
                            f'{str(error)}'
                        )
                    )

                else:
                    processed += 1

            summary_text = (
                'Attendance refresh complete. '
                f'Recalculated: {processed}, '
                f'Skipped: {skipped}.'
            )

            if wants_json:
                return JsonResponse({
                    'ok': True,
                    'action': 'recalculate',
                    'message': summary_text,
                    'processed': processed,
                    'approved': 0,
                    'skipped': skipped,
                    'issues': issues,
                    'states': (
                        get_salary_sheet_states(
                            year,
                            month,
                            unique_salary_ids,
                        )
                    ),
                })

            if processed:
                messages.success(
                    request,
                    summary_text,
                )
            else:
                messages.warning(
                    request,
                    summary_text,
                )

            add_bulk_issue_messages(
                request,
                issues,
                label='Salary not recalculated',
            )

            return redirect_salary_month(
                year,
                month,
            )

        # ----------------------------------------------------
        # FORCE ATTENDANCE APPROVAL
        # ----------------------------------------------------

        if workflow_action == 'force_approve':
            if not request.user.is_superuser:
                message = (
                    'Only Super Admin can use '
                    'Force Attendance Approval.'
                )

                if wants_json:
                    return salary_workflow_json_error(
                        message,
                        status=403,
                    )

                return HttpResponseForbidden(
                    message
                )

            force_reason = (
                request.POST.get(
                    'force_reason',
                    '',
                )
                .strip()
            )

            if not force_reason:
                message = (
                    'Force Attendance Approval reason is required.'
                )

                if wants_json:
                    return salary_workflow_json_error(
                        message,
                        errors=[
                            (
                                'Reason is required. Explain why the '
                                'current attendance snapshot can be '
                                'accepted.'
                            )
                        ],
                    )

                messages.error(
                    request,
                    message,
                )

                return redirect_salary_month(
                    year,
                    month,
                )

            for sheet in selected_sheets:
                if sheet.status == 'approved':
                    skipped += 1

                    issues.append(
                        (
                            f'{get_employee_display_name(sheet.employee)}: '
                            'Salary is already approved.'
                        )
                    )

                    continue

                if sheet.attendance_review_status == 'approved':
                    skipped += 1

                    issues.append(
                        (
                            f'{get_employee_display_name(sheet.employee)}: '
                            'Attendance is already approved.'
                        )
                    )

                    continue

                try:
                    force_approve_salary_attendance(
                        sheet=sheet,
                        approved_by=request.user,
                        reason=force_reason,
                    )

                except (
                    ValueError,
                    MonthlySalarySheet.DoesNotExist,
                ) as error:
                    skipped += 1

                    issues.append(
                        (
                            f'{get_employee_display_name(sheet.employee)}: '
                            f'{str(error)}'
                        )
                    )

                else:
                    processed += 1

            sync_batch_after_attendance_review(
                year=year,
                month=month,
                approved_by=request.user,
            )

            summary_text = (
                'Force Attendance Approval complete. '
                f'Approved: {processed}, '
                f'Skipped: {skipped}. '
                'Approved records can now continue to Calculation Review.'
            )

            if wants_json:
                return JsonResponse({
                    'ok': True,
                    'action': 'force_approve',
                    'message': summary_text,
                    'approved': processed,
                    'skipped': skipped,
                    'issues': issues,
                    'states': (
                        get_salary_sheet_states(
                            year,
                            month,
                            unique_salary_ids,
                        )
                    ),
                })

            if processed:
                messages.success(
                    request,
                    summary_text,
                )
            else:
                messages.warning(
                    request,
                    summary_text,
                )

            add_bulk_issue_messages(
                request,
                issues,
                label='Attendance not force approved',
            )

            return redirect_salary_month(
                year,
                month,
            )

        # ----------------------------------------------------
        # NORMAL ATTENDANCE APPROVAL
        # ----------------------------------------------------

        approved = 0
        skipped = (
            missing_count
        )

        for sheet in selected_sheets:
            try:
                approve_salary_attendance(
                    sheet=sheet,
                    approved_by=request.user,
                )

            except ValueError as error:
                skipped += 1

                issues.append(
                    (
                        f'{get_employee_display_name(sheet.employee)}: '
                        f'{get_attendance_issue_text(sheet, error)}'
                    )
                )

            else:
                approved += 1

        sync_batch_after_attendance_review(
            year=year,
            month=month,
            approved_by=request.user,
        )

        result = {
            'approved': approved,
            'skipped': skipped,
        }

        if wants_json:
            return JsonResponse({
                'ok': True,
                'action': 'approve',
                'message': (
                    'Attendance review complete. '
                    f'Approved: {approved}, '
                    f'Skipped: {skipped}.'
                ),
                'approved': approved,
                'skipped': skipped,
                'issues': issues,
                'states': (
                    get_salary_sheet_states(
                        year,
                        month,
                        unique_salary_ids,
                    )
                ),
            })

    else:
        # Backward-compatible month-level operation.
        result = (
            approve_ready_attendance_for_month(
                year=year,
                month=month,
                approved_by=request.user,
                salary_ids=None,
            )
        )

        if wants_json:
            return JsonResponse({
                'ok': True,
                'action': 'approve',
                'message': (
                    'Attendance review complete. '
                    f"Approved: {result['approved']}, "
                    f"Skipped: {result['skipped']}."
                ),
                'approved': result[
                    'approved'
                ],
                'skipped': result[
                    'skipped'
                ],
                'issues': [],
                'states': [],
            })

    summary_text = (
        'Attendance review complete. '
        f"Approved: {result['approved']}, "
        f"Skipped: {result['skipped']}."
    )

    if (
        result['approved'] == 0
        and result['skipped'] > 0
    ):
        messages.warning(
            request,
            summary_text,
        )

    else:
        messages.success(
            request,
            summary_text,
        )

    add_bulk_issue_messages(
        request,
        issues,
        label='Attendance not approved',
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
    """
    Approve selected salary calculations with exact skipped reasons.

    Ready and Exception rows are both allowed to reach the single-sheet
    service. The service remains the final source of truth.

    workflow_ajax=1 returns JSON so the unified Salary Sheets popup can
    show the exact conflict and remain open for the next corrective step.
    """
    if request.method != 'POST':
        return redirect(
            'salary_list'
        )

    wants_json = (
        is_salary_workflow_json_request(
            request
        )
    )

    form = (
        SalaryBulkCalculationApprovalForm(
            request.POST
        )
    )

    if not form.is_valid():
        errors = (
            get_form_error_list(
                form
            )
        )

        if wants_json:
            return salary_workflow_json_error(
                (
                    errors[0]
                    if errors
                    else 'Calculation workflow request is invalid.'
                ),
                errors=errors,
            )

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

    issues = []
    state_ids = []

    if salary_ids:
        (
            unique_salary_ids,
            selected_sheets,
            missing_count,
        ) = (
            get_selected_month_salary_sheets(
                year=year,
                month=month,
                salary_ids=salary_ids,
            )
        )

        state_ids = (
            unique_salary_ids
        )

        approved = 0
        skipped = (
            missing_count
        )

        if missing_count:
            issues.append(
                (
                    f'{missing_count} selected record(s) '
                    'no longer exist in this payroll month.'
                )
            )

        for sheet in selected_sheets:
            try:
                approve_salary_calculation(
                    sheet=sheet,
                    approved_by=request.user,
                )

            except ValueError as error:
                skipped += 1

                issues.append(
                    (
                        f'{get_employee_display_name(sheet.employee)}: '
                        f'{get_calculation_issue_text(sheet, error)}'
                    )
                )

            else:
                approved += 1

        sync_batch_after_calculation_review(
            year=year,
            month=month,
            approved_by=request.user,
        )

        result = {
            'approved': approved,
            'skipped': skipped,
        }

    else:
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

    summary_text = (
        'Salary calculation review complete. '
        f"Approved: {result['approved']}, "
        f"Skipped: {result['skipped']}."
    )

    if wants_json:
        return JsonResponse({
            'ok': True,
            'message': summary_text,
            'approved': result[
                'approved'
            ],
            'skipped': result[
                'skipped'
            ],
            'issues': issues,
            'states': (
                get_salary_sheet_states(
                    year,
                    month,
                    state_ids,
                )
                if state_ids
                else []
            ),
        })

    if (
        result['approved'] == 0
        and result['skipped'] > 0
    ):
        messages.warning(
            request,
            summary_text,
        )

    else:
        messages.success(
            request,
            summary_text,
        )

    add_bulk_issue_messages(
        request,
        issues,
        label='Calculation not approved',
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
    Normal Admin final approval for selected employees.

    The unified Salary Sheets popup can optionally choose one deduction
    decision immediately before final approval:

        blank / Keep Current
            Keep each salary's saved decision.

        system
            Use system deduction.

        no_deduction
            Use zero effective deduction.

        custom
            Apply the supplied custom deduction amount.

    Deduction decision + final approval + automatic employee-wallet
    credit are one per-employee transaction.

    workflow_ajax=1 returns exact skipped errors and the fresh saved row
    state so the popup never silently fails.
    """
    if request.method != 'POST':
        return redirect(
            'salary_list'
        )

    wants_json = (
        is_salary_workflow_json_request(
            request
        )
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
        message = (
            'Final salary approval confirmation is required.'
        )

        if wants_json:
            return salary_workflow_json_error(
                message
            )

        messages.error(
            request,
            message,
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
        message = (
            'Valid payroll year and month are required.'
        )

        if wants_json:
            return salary_workflow_json_error(
                message
            )

        messages.error(
            request,
            message,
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
        message = (
            'Valid payroll year and month are required.'
        )

        if wants_json:
            return salary_workflow_json_error(
                message
            )

        messages.error(
            request,
            message,
        )

        return redirect(
            'salary_list'
        )

    final_approval_comment = (
        request.POST
        .get(
            'workflow_final_comment',
            '',
        )
        .strip()
    )

    salary_ids = (
        parse_salary_ids(
            request
        )
    )

    if not salary_ids:
        message = (
            'Select at least one salary to final approve.'
        )

        if wants_json:
            return salary_workflow_json_error(
                message
            )

        messages.error(
            request,
            message,
        )

        return redirect_salary_month(
            year,
            month,
        )

    try:
        (
            deduction_decision,
            custom_deduction_amount,
            deduction_reason,
        ) = (
            parse_workflow_deduction_request(
                request
            )
        )

    except ValueError as error:
        if wants_json:
            return salary_workflow_json_error(
                str(error)
            )

        messages.error(
            request,
            str(error),
        )

        return redirect_salary_month(
            year,
            month,
        )

    (
        unique_salary_ids,
        selected_sheets,
        missing_count,
    ) = (
        get_selected_month_salary_sheets(
            year=year,
            month=month,
            salary_ids=salary_ids,
        )
    )

    approved = 0
    skipped = (
        missing_count
    )

    issues = []

    if missing_count:
        issues.append(
            (
                f'{missing_count} selected record(s) '
                'no longer exist in this payroll month.'
            )
        )

    for sheet in selected_sheets:
        try:
            if sheet.status == 'approved':
                raise ValueError(
                    'Salary is already approved.'
                )

            with transaction.atomic():
                working_sheet = (
                    sheet
                )

                if deduction_decision:
                    working_sheet = (
                        apply_salary_deduction_decision(
                            sheet=working_sheet,
                            decision=deduction_decision,
                            decided_by=request.user,
                            custom_amount=(
                                custom_deduction_amount
                            ),
                            reason=deduction_reason,
                        )
                    )

                approve_salary_sheet(
                    sheet=working_sheet,
                    approved_by=request.user,
                    final_comment=(
                        final_approval_comment
                    ),
                )

        except ValueError as error:
            skipped += 1

            issues.append(
                (
                    f'{get_employee_display_name(sheet.employee)}: '
                    f'{str(error)}'
                )
            )

        else:
            approved += 1

    summary_text = (
        'Final salary approval complete. '
        f'Approved: {approved}, '
        f'Skipped: {skipped}. '
        'Approved salaries were credited to employee wallets automatically.'
    )

    if wants_json:
        return JsonResponse({
            'ok': True,
            'message': summary_text,
            'approved': approved,
            'skipped': skipped,
            'issues': issues,
            'states': (
                get_salary_sheet_states(
                    year,
                    month,
                    unique_salary_ids,
                )
            ),
        })

    if (
        approved == 0
        and skipped > 0
    ):
        messages.warning(
            request,
            summary_text,
        )

    else:
        messages.success(
            request,
            summary_text,
        )

    add_bulk_issue_messages(
        request,
        issues,
        label='Final approval not completed',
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
    Emergency Super Admin final approval.

    Selected mode:
        Force only the selected salary sheets.

    Force All mode:
        Force all draft salary sheets in the selected month.

    A mandatory force reason and explicit deduction decision are
    required. Force approval recalculates, final approves, audits and
    automatically credits the employee wallet inside one transaction.

    workflow_ajax=1 returns validation/errors as JSON so the custom
    popup can display the problem immediately instead of silently
    redirecting back to the same page.
    """
    if request.method != 'POST':
        return redirect(
            'salary_list'
        )

    wants_json = (
        is_salary_workflow_json_request(
            request
        )
    )

    if not is_super_admin_user(
        request.user
    ):
        message = (
            'Only Super Admin can use '
            'Force Final Approve.'
        )

        if wants_json:
            return salary_workflow_json_error(
                message,
                status=403,
            )

        return HttpResponseForbidden(
            message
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
        message = (
            'Force final approval confirmation is required.'
        )

        if wants_json:
            return salary_workflow_json_error(
                message
            )

        messages.error(
            request,
            message,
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
        message = (
            'Valid payroll year and month are required.'
        )

        if wants_json:
            return salary_workflow_json_error(
                message
            )

        messages.error(
            request,
            message,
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
        message = (
            'Valid payroll year and month are required.'
        )

        if wants_json:
            return salary_workflow_json_error(
                message
            )

        messages.error(
            request,
            message,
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
        message = (
            'A reason is required for '
            'Super Admin force approval.'
        )

        if wants_json:
            return salary_workflow_json_error(
                message,
                errors=[
                    (
                        'Reason is required. Enter the Super Admin '
                        'force approval reason before continuing.'
                    )
                ],
            )

        messages.error(
            request,
            message,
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
        message = (
            'Choose System Deduction, '
            'No Deduction, or Custom Deduction '
            'before force approval.'
        )

        if wants_json:
            return salary_workflow_json_error(
                message
            )

        messages.error(
            request,
            message,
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
        message = (
            'Select at least one salary, '
            'or use Force All for the month.'
        )

        if wants_json:
            return salary_workflow_json_error(
                message
            )

        messages.error(
            request,
            message,
        )

        return redirect_salary_month(
            year,
            month,
        )

    if (
        force_all
        and not salary_ids
        and deduction_decision == 'custom'
    ):
        message = (
            'Force All cannot use one Custom Deduction '
            'amount for every employee. Use System '
            'Deduction or No Deduction, or select the '
            'specific salary record(s) that need a '
            'Custom Deduction.'
        )

        if wants_json:
            return salary_workflow_json_error(
                message
            )

        messages.error(
            request,
            message,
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
            message = (
                'Custom deduction amount is required '
                'when Custom Deduction is selected.'
            )

            if wants_json:
                return salary_workflow_json_error(
                    message
                )

            messages.error(
                request,
                message,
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
            message = (
                'Enter a valid custom deduction amount.'
            )

            if wants_json:
                return salary_workflow_json_error(
                    message
                )

            messages.error(
                request,
                message,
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
            message = (
                'Custom deduction must be a valid '
                'non-negative amount.'
            )

            if wants_json:
                return salary_workflow_json_error(
                    message
                )

            messages.error(
                request,
                message,
            )

            return redirect_salary_month(
                year,
                month,
            )

    missing_selected_count = 0

    if salary_ids:
        (
            unique_salary_ids,
            selected_sheets,
            missing_selected_count,
        ) = (
            get_selected_month_salary_sheets(
                year=year,
                month=month,
                salary_ids=salary_ids,
            )
        )

    else:
        unique_salary_ids = []

        selected_sheets = list(
            MonthlySalarySheet.objects
            .select_related(
                'employee',
                'batch',
            )
            .filter(
                year=year,
                month=month,
                status='draft',
            )
            .order_by(
                'id'
            )
        )

    if not selected_sheets:
        message = (
            'No draft salary sheets were found '
            'for force approval.'
        )

        if wants_json:
            return JsonResponse({
                'ok': True,
                'message': message,
                'approved': 0,
                'skipped': 0,
                'issues': [],
                'states': [],
                'force_all': force_all,
                'reload_recommended': False,
            })

        messages.warning(
            request,
            message,
        )

        return redirect_salary_month(
            year,
            month,
        )

    approved = 0
    skipped = (
        missing_selected_count
    )

    issues = []

    if missing_selected_count:
        issues.append(
            (
                f'{missing_selected_count} selected record(s) '
                'no longer exist in this payroll month.'
            )
        )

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
        ) as error:
            skipped += 1

            issues.append(
                (
                    f'{get_employee_display_name(sheet.employee)}: '
                    f'{str(error)}'
                )
            )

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

    summary_text = (
        'Super Admin force final approval complete. '
        f'Approved: {approved}, '
        f'Skipped: {skipped}. '
        f'Deduction: '
        f'{decision_labels[deduction_decision]}. '
        'Approved salaries were credited to '
        'employee wallets automatically.'
    )

    if wants_json:
        return JsonResponse({
            'ok': True,
            'message': summary_text,
            'approved': approved,
            'skipped': skipped,
            'issues': issues,
            'states': (
                get_salary_sheet_states(
                    year,
                    month,
                    unique_salary_ids,
                )
                if unique_salary_ids
                else []
            ),
            'force_all': force_all,
            'reload_recommended': bool(
                force_all
            ),
        })

    if (
        approved == 0
        and skipped > 0
    ):
        messages.warning(
            request,
            summary_text,
        )

    else:
        messages.success(
            request,
            summary_text,
        )

    add_bulk_issue_messages(
        request,
        issues,
        label='Force approval not completed',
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
        # Current approve_salary_sheet() performs final approval and
        # automatic employee-wallet credit as one atomic service action.
        approve_salary_sheet(
            sheet=sheet,
            approved_by=request.user,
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
        updated_batch = (
            approve_payroll_batch(
                batch=batch,
                approved_by=request.user,
            )
        )

        messages.success(
            request,
            (
                f'{get_salary_month_name(updated_batch.month)} '
                f'{updated_batch.year} payroll approved. '
                f'{updated_batch.approved_employee_count} '
                'salary sheet(s) locked. '
                'Approved salary wallet credits are automatic.'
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
# BULK SALARY UNLOCK
# ============================================================

@login_required
def salary_bulk_unlock(
    request,
):
    """
    Unlock many approved salary sheets from the Salary Sheets page.

    Modes:

        selected_ids / salary_ids
            Unlock selected approved salaries.

        unlock_all=1
            Unlock all approved salaries in the selected month.

    unlock_salary_sheet() remains the source of truth and safely
    reverses an existing salary wallet credit before returning the
    salary to the correction/recalculation workflow.

    workflow_ajax=1 keeps every validation/error inside the Salary
    Sheets custom popup.
    """
    if request.method != 'POST':
        return redirect(
            'salary_list'
        )

    wants_json = (
        is_salary_workflow_json_request(
            request
        )
    )

    if not (
        is_super_admin_user(
            request.user
        )
        or request.user.has_perm(
            'salary_management.unlock_salary'
        )
    ):
        message = (
            'Only authorized Admin can '
            'unlock approved salary.'
        )

        if wants_json:
            return salary_workflow_json_error(
                message,
                status=403,
            )

        return HttpResponseForbidden(
            message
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
        message = (
            'Valid payroll year and month are required.'
        )

        if wants_json:
            return salary_workflow_json_error(
                message
            )

        messages.error(
            request,
            message,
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
        message = (
            'Valid payroll year and month are required.'
        )

        if wants_json:
            return salary_workflow_json_error(
                message
            )

        messages.error(
            request,
            message,
        )

        return redirect(
            'salary_list'
        )

    reason = (
        request.POST
        .get(
            'unlock_reason',
            '',
        )
        .strip()
    )

    if not reason:
        message = (
            'Unlock reason is required.'
        )

        if wants_json:
            return salary_workflow_json_error(
                message,
                errors=[
                    (
                        'Reason is required. Enter why the approved '
                        'salary must be unlocked before continuing.'
                    )
                ],
            )

        messages.error(
            request,
            message,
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

    unlock_all = (
        request.POST.get(
            'unlock_all',
            '',
        )
        == '1'
    )

    if (
        not salary_ids
        and not unlock_all
    ):
        message = (
            'Select at least one approved salary '
            'or use Unlock All Approved.'
        )

        if wants_json:
            return salary_workflow_json_error(
                message
            )

        messages.error(
            request,
            message,
        )

        return redirect_salary_month(
            year,
            month,
        )

    missing_count = 0

    if salary_ids:
        (
            unique_salary_ids,
            selected_sheets,
            missing_count,
        ) = (
            get_selected_month_salary_sheets(
                year=year,
                month=month,
                salary_ids=salary_ids,
            )
        )

    else:
        unique_salary_ids = []

        selected_sheets = list(
            MonthlySalarySheet.objects
            .select_related(
                'employee',
                'batch',
            )
            .filter(
                year=year,
                month=month,
                status='approved',
            )
            .order_by(
                'id'
            )
        )

    unlocked = 0
    skipped = (
        missing_count
    )

    issues = []

    if missing_count:
        issues.append(
            (
                f'{missing_count} selected record(s) '
                'no longer exist in this payroll month.'
            )
        )

    for sheet in selected_sheets:
        if sheet.status != 'approved':
            skipped += 1

            issues.append(
                (
                    f'{get_employee_display_name(sheet.employee)}: '
                    'Salary is not approved.'
                )
            )

            continue

        try:
            unlock_salary_sheet(
                sheet=sheet,
                unlocked_by=request.user,
                reason=reason,
            )

        except ValueError as error:
            skipped += 1

            issues.append(
                (
                    f'{get_employee_display_name(sheet.employee)}: '
                    f'{str(error)}'
                )
            )

        else:
            unlocked += 1

    summary_text = (
        'Salary unlock complete. '
        f'Unlocked: {unlocked}, '
        f'Skipped: {skipped}. '
        'Existing salary wallet credits were reversed safely '
        'by the unlock workflow.'
    )

    if wants_json:
        return JsonResponse({
            'ok': True,
            'message': summary_text,
            'unlocked': unlocked,
            'skipped': skipped,
            'issues': issues,
            'states': (
                get_salary_sheet_states(
                    year,
                    month,
                    unique_salary_ids,
                )
                if unique_salary_ids
                else []
            ),
            'unlock_all': unlock_all,
            'reload_recommended': bool(
                unlock_all
            ),
        })

    if (
        unlocked == 0
        and skipped > 0
    ):
        messages.warning(
            request,
            summary_text,
        )

    else:
        messages.success(
            request,
            summary_text,
        )

    add_bulk_issue_messages(
        request,
        issues,
        label='Salary not unlocked',
    )

    return redirect_salary_month(
        year,
        month,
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
    """
    Company wallet dashboard with server-side Year + Month filtering.

    Behaviour:
    - Latest transaction month is selected by default.
    - Year and Month filters query only the selected period.
    - Existing Django pagination remains only as the backend chunk source
      for the HTML infinite-scroll loader; no visible Previous/Next pager
      is required.
    - Company-wallet inflow/credit rows are exposed as "Receive".
    - Company-wallet outflow/debit rows are exposed as "Payment".
    """
    wallet = (
        get_or_create_company_wallet(
            created_by=request.user
        )
    )

    base_transactions = (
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
    )

    latest_created_at = (
        base_transactions
        .order_by(
            '-created_at'
        )
        .values_list(
            'created_at',
            flat=True,
        )
        .first()
    )

    today = (
        timezone.localdate()
    )

    if latest_created_at:
        if timezone.is_aware(
            latest_created_at
        ):
            latest_created_at = (
                timezone.localtime(
                    latest_created_at
                )
            )

        latest_year = (
            latest_created_at.year
        )

        latest_month = (
            latest_created_at.month
        )

    else:
        latest_year = (
            today.year
        )

        latest_month = (
            today.month
        )

    # --------------------------------------------------------
    # AVAILABLE YEARS + COUNTS
    # --------------------------------------------------------

    year_rows = list(
        base_transactions
        .order_by()
        .values(
            'created_at__year'
        )
        .annotate(
            transaction_count=Count(
                'id'
            )
        )
        .order_by(
            '-created_at__year'
        )
    )

    available_years = [
        row[
            'created_at__year'
        ]
        for row in year_rows
    ]

    if not available_years:
        available_years = [
            latest_year
        ]

    # --------------------------------------------------------
    # SELECTED YEAR
    # --------------------------------------------------------

    raw_year = (
        request.GET
        .get(
            'year',
            '',
        )
        .strip()
    )

    try:
        selected_year = (
            int(raw_year)
            if raw_year
            else latest_year
        )

    except (
        TypeError,
        ValueError,
    ):
        selected_year = (
            latest_year
        )

    if (
        selected_year
        not in available_years
    ):
        selected_year = (
            latest_year
            if latest_year in available_years
            else available_years[0]
        )

    # --------------------------------------------------------
    # AVAILABLE MONTHS + COUNTS FOR SELECTED YEAR
    # --------------------------------------------------------

    month_rows = list(
        base_transactions
        .filter(
            created_at__year=selected_year
        )
        .order_by()
        .values(
            'created_at__month'
        )
        .annotate(
            transaction_count=Count(
                'id'
            )
        )
        .order_by(
            '-created_at__month'
        )
    )

    available_month_numbers = [
        row[
            'created_at__month'
        ]
        for row in month_rows
    ]

    if available_month_numbers:
        latest_month_for_selected_year = (
            available_month_numbers[0]
        )

    else:
        latest_month_for_selected_year = (
            latest_month
            if selected_year == latest_year
            else today.month
        )

    # --------------------------------------------------------
    # SELECTED MONTH
    # --------------------------------------------------------

    raw_month = (
        request.GET
        .get(
            'month',
            '',
        )
        .strip()
    )

    try:
        selected_month = (
            int(raw_month)
            if raw_month
            else latest_month_for_selected_year
        )

    except (
        TypeError,
        ValueError,
    ):
        selected_month = (
            latest_month_for_selected_year
        )

    if (
        selected_month < 1
        or selected_month > 12
    ):
        selected_month = (
            latest_month_for_selected_year
        )

    if (
        available_month_numbers
        and selected_month
        not in available_month_numbers
    ):
        selected_month = (
            latest_month_for_selected_year
        )

    # --------------------------------------------------------
    # FILTER ONLY THE SELECTED PERIOD
    # --------------------------------------------------------

    transactions = (
        base_transactions
        .filter(
            created_at__year=selected_year,
            created_at__month=selected_month,
        )
        .order_by(
            '-created_at',
            '-id',
        )
    )

    # --------------------------------------------------------
    # INFINITE-SCROLL BACKEND CHUNKS
    #
    # Pagination remains server-side only. The template can request
    # page=2, page=3, ... as the user scrolls without showing
    # Previous/Next controls.
    # --------------------------------------------------------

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

    # --------------------------------------------------------
    # DISPLAY ACTION
    #
    # Company wallet:
    #     in / credit  -> Receive
    #     out / debit  -> Payment
    #
    # This is display-only and does not change stored direction/type.
    # --------------------------------------------------------

    for item in page_obj.object_list:
        direction = (
            str(
                item.direction
                or ''
            )
            .strip()
            .lower()
        )

        if direction in {
            'in',
            'credit',
        }:
            item.wallet_action_label = (
                'Receive'
            )

        elif direction in {
            'out',
            'debit',
        }:
            item.wallet_action_label = (
                'Payment'
            )

        else:
            item.wallet_action_label = (
                str(
                    item.direction
                    or '-'
                )
                .replace(
                    '_',
                    ' ',
                )
                .title()
            )

    # --------------------------------------------------------
    # CUSTOM FILTER OPTIONS
    # --------------------------------------------------------

    if year_rows:
        year_options = [
            {
                'value':
                    row[
                        'created_at__year'
                    ],

                'label':
                    str(
                        row[
                            'created_at__year'
                        ]
                    ),

                'transaction_count':
                    row[
                        'transaction_count'
                    ],
            }
            for row in year_rows
        ]

    else:
        year_options = [
            {
                'value':
                    selected_year,

                'label':
                    str(
                        selected_year
                    ),

                'transaction_count':
                    0,
            }
        ]

    if month_rows:
        month_options = [
            {
                'value':
                    row[
                        'created_at__month'
                    ],

                'label':
                    get_salary_month_name(
                        row[
                            'created_at__month'
                        ]
                    ),

                'transaction_count':
                    row[
                        'transaction_count'
                    ],
            }
            for row in month_rows
        ]

    else:
        month_options = [
            {
                'value':
                    selected_month,

                'label':
                    get_salary_month_name(
                        selected_month
                    ),

                'transaction_count':
                    0,
            }
        ]

    # Keep the selected period in the query used by infinite-scroll.
    query_without_page = (
        request.GET.copy()
    )

    query_without_page.pop(
        'page',
        None,
    )

    query_without_page[
        'year'
    ] = str(
        selected_year
    )

    query_without_page[
        'month'
    ] = str(
        selected_month
    )

    query_string = (
        query_without_page
        .urlencode()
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

            # ------------------------------------------------
            # PERIOD FILTER
            # ------------------------------------------------

            'selected_year':
                selected_year,

            'selected_month':
                selected_month,

            'selected_month_name':
                get_salary_month_name(
                    selected_month
                ),

            'latest_year':
                latest_year,

            'latest_month':
                latest_month,

            'latest_month_name':
                get_salary_month_name(
                    latest_month
                ),

            'year_options':
                year_options,

            'month_options':
                month_options,

            'period_transaction_count':
                paginator.count,

            'query_string':
                query_string,

            'has_company_transactions':
                bool(
                    latest_created_at
                ),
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