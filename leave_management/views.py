from datetime import datetime

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from attendance.decorators import permission_required_custom

from .forms import LeaveApplicationForm
from .models import LeaveApplication, LeaveApplicationDate


# ============================================================
# PERMISSION HELPERS
# ============================================================

def has_super_admin_access(user):
    """
    Return True for Django superusers and users in the
    protected Super Admin role.

    This mirrors permission_required_custom so helper-based
    permission decisions remain consistent with the rest
    of the project.
    """
    return (
        user.is_authenticated
        and (
            user.is_superuser
            or user.groups.filter(
                name='Super Admin'
            ).exists()
        )
    )


def has_leave_permission(
    user,
    permission_codename
):
    """
    Check one Leave Management permission while preserving
    the Super Admin bypass used throughout the project.
    """
    if not user.is_authenticated:
        return False

    if has_super_admin_access(user):
        return True

    return user.has_perm(
        (
            'leave_management.'
            f'{permission_codename}'
        )
    )


def can_view_all_leave_records(user):
    """
    Users with management/review/lock permissions may view
    leave records for all employees.

    A user with only view_leave_management continues to see
    only their own leave records.
    """
    return (
        user.is_authenticated
        and (
            has_super_admin_access(user)
            or user.has_perm(
                'leave_management.approve_leave'
            )
            or user.has_perm(
                'leave_management.reject_leave'
            )
            or user.has_perm(
                'leave_management.edit_leave'
            )
            or user.has_perm(
                'leave_management.delete_leave'
            )
            or user.has_perm(
                'leave_management.lock_leave'
            )
            or user.has_perm(
                'leave_management.unlock_leave'
            )
        )
    )


def can_manage_leave_records(user):
    """
    Return True when the user has a normal Leave Management
    action permission.

    This is intentionally separate from lock/unlock so a role
    that can only lock or unlock records does not automatically
    gain create-for-other-user or edit/delete capabilities.
    """
    return (
        user.is_authenticated
        and (
            has_super_admin_access(user)
            or user.has_perm(
                'leave_management.approve_leave'
            )
            or user.has_perm(
                'leave_management.reject_leave'
            )
            or user.has_perm(
                'leave_management.edit_leave'
            )
            or user.has_perm(
                'leave_management.delete_leave'
            )
        )
    )


def can_review_leave_records(user):
    """
    A user may open the Leave Review screen when they can
    approve or reject leave.

    Individual POST actions are checked separately so:
        approve -> approve_leave
        reject  -> reject_leave
        partial approval -> both when any dates are rejected
    """
    return (
        has_leave_permission(
            user,
            'approve_leave'
        )
        or has_leave_permission(
            user,
            'reject_leave'
        )
    )


def can_lock_leave_records(user):
    """
    Return True when the user can manually lock leave records.
    """
    return has_leave_permission(
        user,
        'lock_leave'
    )


def can_unlock_leave_records(user):
    """
    Return True when the user can unlock finalized/locked
    leave records.
    """
    return has_leave_permission(
        user,
        'unlock_leave'
    )


# ============================================================
# LEAVE LIST
# ============================================================

@login_required
@permission_required_custom(
    'leave_management.view_leave_management'
)
def leave_list(request):
    search = request.GET.get(
        'search',
        ''
    ).strip()

    page_number = request.GET.get(
        'page',
        1
    )

    date_filter = request.GET.get(
        'date_filter',
        ''
    ).strip().lower()

    start_date_value = request.GET.get(
        'start_date',
        ''
    ).strip()

    end_date_value = request.GET.get(
        'end_date',
        ''
    ).strip()

    allowed_date_filters = {
        '',
        'today',
        'this_month',
        'this_year',
        'date_range',
    }

    if date_filter not in allowed_date_filters:
        date_filter = ''

    can_view_all_leaves = (
        can_view_all_leave_records(
            request.user
        )
    )

    leaves = (
        LeaveApplication.objects
        .select_related(
            'employee',
            'created_by',
            'reviewed_by',
            'locked_by',
            'unlocked_by',
        )
        .prefetch_related(
            'leave_dates'
        )
        .all()
        .order_by(
            '-created_at'
        )
    )

    if not can_view_all_leaves:
        leaves = leaves.filter(
            employee=request.user
        )

    if search:
        leaves = leaves.filter(
            Q(
                employee__username__icontains=search
            )
            |
            Q(
                employee__first_name__icontains=search
            )
            |
            Q(
                employee__last_name__icontains=search
            )
            |
            Q(
                employee__email__icontains=search
            )
            |
            Q(
                reason__icontains=search
            )
            |
            Q(
                status__icontains=search
            )
            |
            Q(
                admin_note__icontains=search
            )
        )

    today = timezone.localdate()

    date_filter_error = ''

    if date_filter == 'today':
        leaves = leaves.filter(
            leave_dates__leave_date=today
        )

    elif date_filter == 'this_month':
        leaves = leaves.filter(
            leave_dates__leave_date__year=today.year,
            leave_dates__leave_date__month=today.month,
        )

    elif date_filter == 'this_year':
        leaves = leaves.filter(
            leave_dates__leave_date__year=today.year
        )

    elif date_filter == 'date_range':
        if (
            not start_date_value
            or not end_date_value
        ):
            date_filter_error = (
                'Please select both start date '
                'and end date.'
            )

        else:
            try:
                parsed_start_date = datetime.strptime(
                    start_date_value,
                    '%Y-%m-%d'
                ).date()

                parsed_end_date = datetime.strptime(
                    end_date_value,
                    '%Y-%m-%d'
                ).date()

                if parsed_start_date > parsed_end_date:
                    date_filter_error = (
                        'Start date cannot be later '
                        'than end date.'
                    )

                else:
                    leaves = leaves.filter(
                        leave_dates__leave_date__range=(
                            parsed_start_date,
                            parsed_end_date,
                        )
                    )

            except ValueError:
                date_filter_error = (
                    'Invalid date format. Please '
                    'select dates from the calendar.'
                )

    leaves = leaves.distinct()

    paginator = Paginator(
        leaves,
        10
    )

    page_obj = paginator.get_page(
        page_number
    )

    query_params = request.GET.copy()

    query_params.pop(
        'page',
        None
    )

    context = {
        'page_obj': page_obj,
        'search': search,
        'date_filter': date_filter,
        'start_date': start_date_value,
        'end_date': end_date_value,
        'date_filter_error': date_filter_error,
        'total_leaves': leaves.count(),
        'can_view_all_leaves': can_view_all_leaves,
        'can_lock_leaves': (
            can_lock_leave_records(
                request.user
            )
        ),
        'can_unlock_leaves': (
            can_unlock_leave_records(
                request.user
            )
        ),
        'can_approve_leaves': (
            has_leave_permission(
                request.user,
                'approve_leave'
            )
        ),
        'can_reject_leaves': (
            has_leave_permission(
                request.user,
                'reject_leave'
            )
        ),
        'query_string': (
            query_params.urlencode()
        ),
    }

    return render(
        request,
        'backend/leaves/leave_list.html',
        context
    )


# ============================================================
# CREATE LEAVE FOR EMPLOYEE
# ============================================================

@login_required
@permission_required_custom(
    'leave_management.create_leave'
)
def leave_create(request):
    if not can_manage_leave_records(
        request.user
    ):
        return redirect(
            'employee_leave_apply'
        )

    if request.method == 'POST':
        form = LeaveApplicationForm(
            request.POST
        )

        if form.is_valid():
            leave_dates = form.cleaned_data[
                'leave_dates'
            ]

            try:
                with transaction.atomic():
                    leave = form.save(
                        commit=False
                    )

                    leave.created_by = (
                        request.user
                    )

                    leave.status = (
                        LeaveApplication
                        .STATUS_PENDING
                    )

                    leave.admin_note = None

                    leave.reviewed_by = None

                    leave.reviewed_at = None

                    leave.is_locked = False

                    leave.locked_by = None

                    leave.locked_at = None

                    leave.unlocked_by = None

                    leave.unlocked_at = None

                    leave.save()

                    for date_string in leave_dates:
                        leave_date = datetime.strptime(
                            date_string,
                            '%Y-%m-%d'
                        ).date()

                        LeaveApplicationDate.objects.create(
                            leave_application=leave,
                            leave_date=leave_date,
                            status=(
                                LeaveApplicationDate
                                .STATUS_PENDING
                            )
                        )

                messages.success(
                    request,
                    (
                        'Leave application '
                        'submitted successfully.'
                    )
                )

                return redirect(
                    'leave_list'
                )

            except ValueError:
                messages.error(
                    request,
                    (
                        'Invalid date format. '
                        'Please select date from '
                        'calendar.'
                    )
                )

            except Exception as error:
                messages.error(
                    request,
                    (
                        'Failed to create leave: '
                        f'{str(error)}'
                    )
                )

        else:
            messages.error(
                request,
                'Please fix the errors below.'
            )

    else:
        form = LeaveApplicationForm()

    return render(
        request,
        'backend/leaves/leave_create.html',
        {
            'form': form,
        }
    )


# ============================================================
# EMPLOYEE SELF LEAVE APPLICATION
# ============================================================

@login_required
@permission_required_custom(
    'leave_management.create_leave'
)
def employee_leave_apply(request):
    if request.method == 'POST':
        post_data = request.POST.copy()

        post_data[
            'employee'
        ] = request.user.id

        form = LeaveApplicationForm(
            post_data
        )

        if form.is_valid():
            leave_dates = form.cleaned_data[
                'leave_dates'
            ]

            try:
                with transaction.atomic():
                    leave = form.save(
                        commit=False
                    )

                    leave.employee = (
                        request.user
                    )

                    leave.created_by = (
                        request.user
                    )

                    leave.status = (
                        LeaveApplication
                        .STATUS_PENDING
                    )

                    leave.admin_note = None

                    leave.reviewed_by = None

                    leave.reviewed_at = None

                    leave.is_locked = False

                    leave.locked_by = None

                    leave.locked_at = None

                    leave.unlocked_by = None

                    leave.unlocked_at = None

                    leave.save()

                    for date_string in leave_dates:
                        leave_date = datetime.strptime(
                            date_string,
                            '%Y-%m-%d'
                        ).date()

                        LeaveApplicationDate.objects.create(
                            leave_application=leave,
                            leave_date=leave_date,
                            status=(
                                LeaveApplicationDate
                                .STATUS_PENDING
                            )
                        )

                messages.success(
                    request,
                    (
                        'Leave application submitted '
                        'successfully. Please wait for '
                        'admin approval.'
                    )
                )

                return redirect(
                    'leave_detail',
                    leave_id=leave.id
                )

            except ValueError:
                messages.error(
                    request,
                    (
                        'Invalid date format. '
                        'Please select date from '
                        'calendar.'
                    )
                )

            except Exception as error:
                messages.error(
                    request,
                    (
                        'Failed to submit leave '
                        'application: '
                        f'{str(error)}'
                    )
                )

        else:
            messages.error(
                request,
                'Please fix the errors below.'
            )

    else:
        form = LeaveApplicationForm(
            initial={
                'employee': request.user,
            }
        )

    return render(
        request,
        (
            'backend/leaves/'
            'employee_leave_apply.html'
        ),
        {
            'form': form,
        }
    )


# ============================================================
# UPDATE LEAVE
# ============================================================

@login_required
@permission_required_custom(
    'leave_management.edit_leave'
)
def leave_update(
    request,
    leave_id
):
    if not can_manage_leave_records(
        request.user
    ):
        messages.error(
            request,
            (
                'You are not allowed to edit '
                'leave records.'
            )
        )

        return redirect(
            'leave_list'
        )

    leave = get_object_or_404(
        LeaveApplication.objects
        .select_related(
            'employee',
            'locked_by',
            'unlocked_by',
        )
        .prefetch_related(
            'leave_dates'
        ),
        id=leave_id
    )

    if leave.is_locked:
        messages.error(
            request,
            (
                'This leave application is locked '
                'and cannot be edited. A user with '
                'the unlock leave permission must '
                'unlock it first.'
            )
        )

        return redirect(
            'leave_list'
        )

    original_employee_id = (
        leave.employee_id
    )

    if request.method == 'POST':
        # --------------------------------------------------------
        # SECURITY:
        # Never trust employee coming from the browser.
        #
        # The Update Leave page intentionally does not allow
        # changing the employee. A hidden input can still be
        # modified manually, so force the existing database
        # employee before validating the form.
        # --------------------------------------------------------

        post_data = request.POST.copy()

        post_data[
            'employee'
        ] = original_employee_id

        form = LeaveApplicationForm(
            post_data,
            instance=leave
        )

        if form.is_valid():
            leave_dates = form.cleaned_data[
                'leave_dates'
            ]

            updated_reason = (
                form.cleaned_data.get(
                    'reason'
                )
            )

            try:
                with transaction.atomic():
                    # ------------------------------------------------
                    # Lock the row while updating it.
                    #
                    # This prevents a stale Edit page from overwriting
                    # a leave that another request has reviewed or
                    # locked after the page was initially opened.
                    # ------------------------------------------------

                    locked_leave = (
                        LeaveApplication.objects
                        .select_for_update()
                        .select_related(
                            'employee',
                            'locked_by',
                            'unlocked_by',
                        )
                        .get(
                            id=leave.id
                        )
                    )

                    if locked_leave.is_locked:
                        messages.error(
                            request,
                            (
                                'This leave application '
                                'was locked while you were '
                                'editing it and cannot be '
                                'updated. Unlock it first '
                                'before making changes.'
                            )
                        )

                        return redirect(
                            'leave_list'
                        )

                    # ------------------------------------------------
                    # SECURITY:
                    # Keep the original employee permanently attached
                    # to this leave application during an update.
                    # ------------------------------------------------

                    locked_leave.employee_id = (
                        original_employee_id
                    )

                    locked_leave.reason = (
                        updated_reason
                    )

                    # ------------------------------------------------
                    # Editing an unlocked leave returns the workflow
                    # to Pending exactly as before.
                    # ------------------------------------------------

                    locked_leave.status = (
                        LeaveApplication
                        .STATUS_PENDING
                    )

                    locked_leave.admin_note = None

                    locked_leave.reviewed_by = None

                    locked_leave.reviewed_at = None

                    locked_leave.is_locked = False

                    locked_leave.locked_by = None

                    locked_leave.locked_at = None

                    locked_leave.unlocked_by = None

                    locked_leave.unlocked_at = None

                    locked_leave.save()

                    locked_leave.leave_dates.all().delete()

                    for date_string in leave_dates:
                        leave_date = datetime.strptime(
                            date_string,
                            '%Y-%m-%d'
                        ).date()

                        LeaveApplicationDate.objects.create(
                            leave_application=locked_leave,
                            leave_date=leave_date,
                            status=(
                                LeaveApplicationDate
                                .STATUS_PENDING
                            )
                        )

                    leave = locked_leave

                messages.success(
                    request,
                    'Leave updated successfully.'
                )

                return redirect(
                    'leave_list'
                )

            except LeaveApplication.DoesNotExist:
                messages.error(
                    request,
                    (
                        'The leave application no '
                        'longer exists.'
                    )
                )

                return redirect(
                    'leave_list'
                )

            except ValueError:
                messages.error(
                    request,
                    (
                        'Invalid date format. '
                        'Please select date from '
                        'calendar.'
                    )
                )

            except Exception as error:
                messages.error(
                    request,
                    (
                        'Failed to update leave: '
                        f'{str(error)}'
                    )
                )

        else:
            messages.error(
                request,
                'Please fix the errors below.'
            )

    else:
        initial_dates = ','.join([
            item.leave_date.strftime(
                '%Y-%m-%d'
            )
            for item in (
                leave.leave_dates
                .all()
                .order_by(
                    'leave_date'
                )
            )
        ])

        form = LeaveApplicationForm(
            instance=leave,
            initial={
                'employee': leave.employee,
                'leave_dates': initial_dates,
            }
        )

    return render(
        request,
        'backend/leaves/leave_update.html',
        {
            'form': form,
            'leave': leave,
            'selected_employee': (
                leave.employee
            ),
            'can_lock_leave': (
                can_lock_leave_records(
                    request.user
                )
            ),
            'can_unlock_leave': (
                can_unlock_leave_records(
                    request.user
                )
            ),
        }
    )


# ============================================================
# LEAVE DETAIL
# ============================================================

@login_required
@permission_required_custom(
    'leave_management.view_leave_management'
)
def leave_detail(
    request,
    leave_id
):
    leave = get_object_or_404(
        LeaveApplication.objects
        .select_related(
            'employee',
            'created_by',
            'reviewed_by',
            'locked_by',
            'unlocked_by',
        )
        .prefetch_related(
            'leave_dates'
        ),
        id=leave_id
    )

    can_view_all_leaves = (
        can_view_all_leave_records(
            request.user
        )
    )

    if (
        not can_view_all_leaves
        and leave.employee != request.user
    ):
        messages.error(
            request,
            (
                'You are not allowed to view '
                'this leave record.'
            )
        )

        return redirect(
            'leave_list'
        )

    return render(
        request,
        'backend/leaves/leave_detail.html',
        {
            'leave': leave,
            'can_view_all_leaves': (
                can_view_all_leaves
            ),
            'can_lock_leave': (
                can_lock_leave_records(
                    request.user
                )
            ),
            'can_unlock_leave': (
                can_unlock_leave_records(
                    request.user
                )
            ),
            'can_approve_leave': (
                has_leave_permission(
                    request.user,
                    'approve_leave'
                )
            ),
            'can_reject_leave': (
                has_leave_permission(
                    request.user,
                    'reject_leave'
                )
            ),
        }
    )


# ============================================================
# REVIEW / APPROVE / REJECT LEAVE
# ============================================================

@login_required
def leave_review(
    request,
    leave_id
):
    """
    Leave review permission rules:

    GET:
        approve_leave OR reject_leave

    POST approve_all:
        approve_leave

    POST reject_all:
        reject_leave

    POST approve_selected:
        approve_leave

        When some dates remain unapproved and therefore become
        rejected, reject_leave is also required.
    """
    if not can_review_leave_records(
        request.user
    ):
        messages.error(
            request,
            (
                'You do not have permission to '
                'review leave records.'
            )
        )

        return redirect(
            'leave_list'
        )

    can_approve_leave = (
        has_leave_permission(
            request.user,
            'approve_leave'
        )
    )

    can_reject_leave = (
        has_leave_permission(
            request.user,
            'reject_leave'
        )
    )

    leave = get_object_or_404(
        LeaveApplication.objects
        .select_related(
            'employee',
            'created_by',
            'reviewed_by',
            'locked_by',
            'unlocked_by',
        )
        .prefetch_related(
            'leave_dates'
        ),
        id=leave_id
    )

    if leave.is_locked:
        messages.error(
            request,
            (
                'This leave application is locked '
                'and cannot be reviewed again. '
                'Unlock it first to review it again.'
            )
        )

        return redirect(
            'leave_list'
        )

    if request.method == 'POST':
        action = request.POST.get(
            'action',
            ''
        ).strip()

        admin_note = request.POST.get(
            'admin_note',
            ''
        ).strip()

        approved_date_ids = (
            request.POST.getlist(
                'approved_dates'
            )
        )

        allowed_actions = {
            'approve_selected',
            'approve_all',
            'reject_all',
        }

        if action not in allowed_actions:
            messages.error(
                request,
                (
                    'Invalid review action. '
                    'Please try again.'
                )
            )

            return redirect(
                'leave_review',
                leave_id=leave.id
            )

        # --------------------------------------------------------
        # Action-level permission checks
        # --------------------------------------------------------

        if (
            action == 'approve_all'
            and not can_approve_leave
        ):
            messages.error(
                request,
                (
                    'You do not have permission '
                    'to approve leave.'
                )
            )

            return redirect(
                'leave_review',
                leave_id=leave.id
            )

        if (
            action == 'reject_all'
            and not can_reject_leave
        ):
            messages.error(
                request,
                (
                    'You do not have permission '
                    'to reject leave.'
                )
            )

            return redirect(
                'leave_review',
                leave_id=leave.id
            )

        if (
            action == 'approve_selected'
            and not can_approve_leave
        ):
            messages.error(
                request,
                (
                    'You do not have permission '
                    'to approve leave dates.'
                )
            )

            return redirect(
                'leave_review',
                leave_id=leave.id
            )

        if (
            action == 'approve_selected'
            and not approved_date_ids
        ):
            messages.error(
                request,
                (
                    'Please select at least one '
                    'leave date to approve.'
                )
            )

            return redirect(
                'leave_review',
                leave_id=leave.id
            )

        try:
            with transaction.atomic():
                locked_leave = (
                    LeaveApplication.objects
                    .select_for_update()
                    .select_related(
                        'employee'
                    )
                    .get(
                        id=leave.id
                    )
                )

                if locked_leave.is_locked:
                    messages.error(
                        request,
                        (
                            'This leave application '
                            'has already been reviewed '
                            'and locked.'
                        )
                    )

                    return redirect(
                        'leave_list'
                    )

                leave_dates = (
                    LeaveApplicationDate.objects
                    .select_for_update()
                    .filter(
                        leave_application=(
                            locked_leave
                        )
                    )
                    .order_by(
                        'leave_date'
                    )
                )

                total_date_count = (
                    leave_dates.count()
                )

                if total_date_count == 0:
                    messages.error(
                        request,
                        (
                            'This leave application '
                            'does not contain any '
                            'leave dates.'
                        )
                    )

                    return redirect(
                        'leave_review',
                        leave_id=(
                            locked_leave.id
                        )
                    )

                # =================================================
                # APPROVE ALL
                # =================================================

                if action == 'approve_all':
                    leave_dates.update(
                        status=(
                            LeaveApplicationDate
                            .STATUS_APPROVED
                        ),
                        admin_note=admin_note
                    )

                    final_status = (
                        LeaveApplication
                        .STATUS_APPROVED
                    )

                    success_message = (
                        'All leave dates were approved. '
                        'The leave application has been '
                        'locked successfully.'
                    )

                # =================================================
                # REJECT ALL
                # =================================================

                elif action == 'reject_all':
                    leave_dates.update(
                        status=(
                            LeaveApplicationDate
                            .STATUS_REJECTED
                        ),
                        admin_note=admin_note
                    )

                    final_status = (
                        LeaveApplication
                        .STATUS_REJECTED
                    )

                    success_message = (
                        'All leave dates were rejected. '
                        'The leave application has been '
                        'locked successfully.'
                    )

                # =================================================
                # PARTIAL / SELECTED APPROVAL
                # =================================================

                else:
                    valid_approved_date_ids = set(
                        leave_dates.filter(
                            id__in=(
                                approved_date_ids
                            )
                        ).values_list(
                            'id',
                            flat=True
                        )
                    )

                    if not valid_approved_date_ids:
                        messages.error(
                            request,
                            (
                                'The selected leave '
                                'dates are invalid.'
                            )
                        )

                        return redirect(
                            'leave_review',
                            leave_id=(
                                locked_leave.id
                            )
                        )

                    approved_date_count = len(
                        valid_approved_date_ids
                    )

                    remaining_date_count = (
                        total_date_count
                        - approved_date_count
                    )

                    # Partial approval rejects the dates that were
                    # not selected. Therefore reject_leave is also
                    # required when any date remains unapproved.
                    if (
                        remaining_date_count > 0
                        and not can_reject_leave
                    ):
                        messages.error(
                            request,
                            (
                                'Partial approval would '
                                'reject the remaining leave '
                                'dates. You also need the '
                                'reject leave permission to '
                                'perform this action.'
                            )
                        )

                        return redirect(
                            'leave_review',
                            leave_id=(
                                locked_leave.id
                            )
                        )

                    if (
                        approved_date_count
                        == total_date_count
                    ):
                        leave_dates.update(
                            status=(
                                LeaveApplicationDate
                                .STATUS_APPROVED
                            ),
                            admin_note=admin_note
                        )

                        final_status = (
                            LeaveApplication
                            .STATUS_APPROVED
                        )

                        success_message = (
                            'All leave dates were approved. '
                            'The leave application has been '
                            'locked successfully.'
                        )

                    else:
                        leave_dates.update(
                            status=(
                                LeaveApplicationDate
                                .STATUS_REJECTED
                            ),
                            admin_note=admin_note
                        )

                        leave_dates.filter(
                            id__in=(
                                valid_approved_date_ids
                            )
                        ).update(
                            status=(
                                LeaveApplicationDate
                                .STATUS_APPROVED
                            ),
                            admin_note=admin_note
                        )

                        final_status = (
                            LeaveApplication
                            .STATUS_PARTIALLY_APPROVED
                        )

                        success_message = (
                            'The selected leave dates were '
                            'approved and the remaining dates '
                            'were rejected. The leave '
                            'application has been locked '
                            'successfully.'
                        )

                reviewed_at = timezone.now()

                locked_leave.status = (
                    final_status
                )

                locked_leave.admin_note = (
                    admin_note
                )

                locked_leave.reviewed_by = (
                    request.user
                )

                locked_leave.reviewed_at = (
                    reviewed_at
                )

                locked_leave.is_locked = True

                locked_leave.locked_by = (
                    request.user
                )

                locked_leave.locked_at = (
                    reviewed_at
                )

                locked_leave.unlocked_by = None

                locked_leave.unlocked_at = None

                locked_leave.save(
                    update_fields=[
                        'status',
                        'admin_note',
                        'reviewed_by',
                        'reviewed_at',
                        'is_locked',
                        'locked_by',
                        'locked_at',
                        'unlocked_by',
                        'unlocked_at',
                        'updated_at',
                    ]
                )

            messages.success(
                request,
                success_message
            )

            return redirect(
                'leave_list'
            )

        except LeaveApplication.DoesNotExist:
            messages.error(
                request,
                (
                    'The leave application no '
                    'longer exists.'
                )
            )

            return redirect(
                'leave_list'
            )

        except Exception as error:
            messages.error(
                request,
                (
                    'Failed to review leave: '
                    f'{str(error)}'
                )
            )

            return redirect(
                'leave_review',
                leave_id=leave.id
            )

    return render(
        request,
        'backend/leaves/leave_review.html',
        {
            'leave': leave,
            'can_lock_leave': (
                can_lock_leave_records(
                    request.user
                )
            ),
            'can_unlock_leave': (
                can_unlock_leave_records(
                    request.user
                )
            ),
            'can_approve_leave': (
                can_approve_leave
            ),
            'can_reject_leave': (
                can_reject_leave
            ),
        }
    )


# ============================================================
# MANUAL LOCK LEAVE
# ============================================================

@login_required
@permission_required_custom(
    'leave_management.lock_leave'
)
def leave_lock(
    request,
    leave_id
):
    leave = get_object_or_404(
        LeaveApplication,
        id=leave_id
    )

    if request.method != 'POST':
        messages.error(
            request,
            (
                'Invalid lock request. Please '
                'use the lock button.'
            )
        )

        return redirect(
            'leave_list'
        )

    try:
        with transaction.atomic():
            locked_leave = (
                LeaveApplication.objects
                .select_for_update()
                .get(
                    id=leave.id
                )
            )

            if locked_leave.is_locked:
                messages.info(
                    request,
                    (
                        'This leave application is '
                        'already locked.'
                    )
                )

                return redirect(
                    'leave_list'
                )

            current_time = timezone.now()

            locked_leave.is_locked = True

            locked_leave.locked_by = (
                request.user
            )

            locked_leave.locked_at = (
                current_time
            )

            locked_leave.unlocked_by = None

            locked_leave.unlocked_at = None

            locked_leave.save(
                update_fields=[
                    'is_locked',
                    'locked_by',
                    'locked_at',
                    'unlocked_by',
                    'unlocked_at',
                    'updated_at',
                ]
            )

        messages.success(
            request,
            (
                'Leave application locked '
                'successfully.'
            )
        )

    except LeaveApplication.DoesNotExist:
        messages.error(
            request,
            (
                'The leave application no '
                'longer exists.'
            )
        )

    except Exception as error:
        messages.error(
            request,
            (
                'Failed to lock leave: '
                f'{str(error)}'
            )
        )

    return redirect(
        'leave_list'
    )


# ============================================================
# UNLOCK LEAVE
# ============================================================

@login_required
@permission_required_custom(
    'leave_management.unlock_leave'
)
def leave_unlock(
    request,
    leave_id
):
    leave = get_object_or_404(
        LeaveApplication,
        id=leave_id
    )

    if request.method != 'POST':
        messages.error(
            request,
            (
                'Invalid unlock request. Please '
                'use the unlock button.'
            )
        )

        return redirect(
            'leave_list'
        )

    try:
        with transaction.atomic():
            locked_leave = (
                LeaveApplication.objects
                .select_for_update()
                .get(
                    id=leave.id
                )
            )

            if not locked_leave.is_locked:
                messages.info(
                    request,
                    (
                        'This leave application is '
                        'already unlocked.'
                    )
                )

                return redirect(
                    'leave_list'
                )

            current_time = timezone.now()

            locked_leave.is_locked = False

            locked_leave.unlocked_by = (
                request.user
            )

            locked_leave.unlocked_at = (
                current_time
            )

            locked_leave.save(
                update_fields=[
                    'is_locked',
                    'unlocked_by',
                    'unlocked_at',
                    'updated_at',
                ]
            )

        messages.success(
            request,
            (
                'Leave application unlocked '
                'successfully.'
            )
        )

    except LeaveApplication.DoesNotExist:
        messages.error(
            request,
            (
                'The leave application no '
                'longer exists.'
            )
        )

    except Exception as error:
        messages.error(
            request,
            (
                'Failed to unlock leave: '
                f'{str(error)}'
            )
        )

    return redirect(
        'leave_list'
    )


# ============================================================
# DELETE LEAVE
# ============================================================

@login_required
@permission_required_custom(
    'leave_management.delete_leave'
)
def leave_delete(
    request,
    leave_id
):
    if not can_manage_leave_records(
        request.user
    ):
        messages.error(
            request,
            (
                'You are not allowed to delete '
                'leave records.'
            )
        )

        return redirect(
            'leave_list'
        )

    leave = get_object_or_404(
        LeaveApplication,
        id=leave_id
    )

    if leave.is_locked:
        messages.error(
            request,
            (
                'This leave application is locked '
                'and cannot be deleted. A user with '
                'the unlock leave permission must '
                'unlock it first.'
            )
        )

        return redirect(
            'leave_list'
        )

    if request.method != 'POST':
        messages.error(
            request,
            (
                'Invalid delete request. Please '
                'use the delete button.'
            )
        )

        return redirect(
            'leave_list'
        )

    employee_name = (
        leave.employee.get_full_name()
        or leave.employee.username
    )

    try:
        with transaction.atomic():
            locked_leave = (
                LeaveApplication.objects
                .select_for_update()
                .select_related(
                    'employee'
                )
                .get(
                    id=leave.id
                )
            )

            if locked_leave.is_locked:
                messages.error(
                    request,
                    (
                        'This leave application was '
                        'locked and cannot be deleted.'
                    )
                )

                return redirect(
                    'leave_list'
                )

            locked_leave.delete()

        messages.success(
            request,
            (
                f'Leave for "{employee_name}" '
                'deleted successfully.'
            )
        )

    except LeaveApplication.DoesNotExist:
        messages.error(
            request,
            (
                'The leave application no '
                'longer exists.'
            )
        )

    except Exception as error:
        messages.error(
            request,
            (
                'Failed to delete leave: '
                f'{str(error)}'
            )
        )

    return redirect(
        'leave_list'
    )


# ============================================================
# LEAVE USER SEARCH AJAX
# ============================================================

@login_required
@permission_required_custom(
    'leave_management.view_leave_management'
)
def leave_user_search_ajax(request):
    if not can_manage_leave_records(
        request.user
    ):
        return JsonResponse({
            'success': False,
            'users': [],
            'message': (
                'You are not allowed to '
                'search users.'
            )
        })

    search = request.GET.get(
        'q',
        ''
    ).strip()

    users = (
        User.objects
        .filter(
            is_active=True
        )
        .order_by(
            'username'
        )
    )

    if search:
        users = users.filter(
            Q(
                username__icontains=search
            )
            |
            Q(
                first_name__icontains=search
            )
            |
            Q(
                last_name__icontains=search
            )
            |
            Q(
                email__icontains=search
            )
        )

    users = users[:20]

    data = []

    for user in users:
        display_name = (
            user.get_full_name()
            or user.username
        )

        data.append({
            'id': user.id,
            'username': user.username,
            'name': display_name,
            'email': user.email or '',
            'label': (
                f'{display_name} '
                f'({user.username})'
            ),
        })

    return JsonResponse({
        'success': True,
        'users': data,
    })