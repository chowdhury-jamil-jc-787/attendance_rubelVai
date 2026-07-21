from datetime import datetime

from django.contrib import messages
from django.contrib.auth.models import User
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone

from attendance.decorators import permission_required_custom

from .forms import LeaveApplicationForm
from .models import LeaveApplication, LeaveApplicationDate


def can_view_all_leave_records(user):
    return (
        user.is_authenticated and (
            user.is_superuser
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


def can_manage_leave_records(user):
    return (
        user.is_authenticated and (
            user.is_superuser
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
            'reviewed_by'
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

    parsed_start_date = None
    parsed_end_date = None
    date_filter_error = ''

    if date_filter == 'today':
        leaves = leaves.filter(
            leave_dates__leave_date=today
        )

    elif date_filter == 'this_month':
        leaves = leaves.filter(
            leave_dates__leave_date__year=(
                today.year
            ),
            leave_dates__leave_date__month=(
                today.month
            ),
        )

    elif date_filter == 'this_year':
        leaves = leaves.filter(
            leave_dates__leave_date__year=(
                today.year
            )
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
                parsed_start_date = (
                    datetime.strptime(
                        start_date_value,
                        '%Y-%m-%d'
                    ).date()
                )

                parsed_end_date = (
                    datetime.strptime(
                        end_date_value,
                        '%Y-%m-%d'
                    ).date()
                )

                if (
                    parsed_start_date
                    > parsed_end_date
                ):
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
        'date_filter_error': (
            date_filter_error
        ),

        'total_leaves': leaves.count(),

        'can_view_all_leaves': (
            can_view_all_leaves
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
            leave_dates = (
                form.cleaned_data[
                    'leave_dates'
                ]
            )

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

                    leave.save()

                    for date_string in leave_dates:
                        leave_date = (
                            datetime.strptime(
                                date_string,
                                '%Y-%m-%d'
                            ).date()
                        )

                        (
                            LeaveApplicationDate
                            .objects
                            .create(
                                leave_application=leave,
                                leave_date=leave_date,
                                status=(
                                    LeaveApplicationDate
                                    .STATUS_PENDING
                                )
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


@login_required
@permission_required_custom(
    'leave_management.create_leave'
)
def employee_leave_apply(request):
    if request.method == 'POST':
        post_data = request.POST.copy()

        post_data['employee'] = (
            request.user.id
        )

        form = LeaveApplicationForm(
            post_data
        )

        if form.is_valid():
            leave_dates = (
                form.cleaned_data[
                    'leave_dates'
                ]
            )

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

                    leave.save()

                    for date_string in leave_dates:
                        leave_date = (
                            datetime.strptime(
                                date_string,
                                '%Y-%m-%d'
                            ).date()
                        )

                        (
                            LeaveApplicationDate
                            .objects
                            .create(
                                leave_application=leave,
                                leave_date=leave_date,
                                status=(
                                    LeaveApplicationDate
                                    .STATUS_PENDING
                                )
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
        (
            LeaveApplication.objects
            .prefetch_related(
                'leave_dates'
            )
        ),
        id=leave_id
    )

    if request.method == 'POST':
        form = LeaveApplicationForm(
            request.POST,
            instance=leave
        )

        if form.is_valid():
            leave_dates = (
                form.cleaned_data[
                    'leave_dates'
                ]
            )

            try:
                with transaction.atomic():
                    leave = form.save(
                        commit=False
                    )

                    leave.status = (
                        LeaveApplication
                        .STATUS_PENDING
                    )

                    leave.admin_note = None
                    leave.reviewed_by = None
                    leave.reviewed_at = None

                    leave.save()

                    leave.leave_dates.all().delete()

                    for date_string in leave_dates:
                        leave_date = (
                            datetime.strptime(
                                date_string,
                                '%Y-%m-%d'
                            ).date()
                        )

                        (
                            LeaveApplicationDate
                            .objects
                            .create(
                                leave_application=leave,
                                leave_date=leave_date,
                                status=(
                                    LeaveApplicationDate
                                    .STATUS_PENDING
                                )
                            )
                        )

                messages.success(
                    request,
                    'Leave updated successfully.'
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
                'leave_dates': (
                    initial_dates
                ),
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
        }
    )


@login_required
@permission_required_custom(
    'leave_management.view_leave_management'
)
def leave_detail(
    request,
    leave_id
):
    leave = get_object_or_404(
        (
            LeaveApplication.objects
            .select_related(
                'employee',
                'created_by',
                'reviewed_by'
            )
            .prefetch_related(
                'leave_dates'
            )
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
        }
    )


@login_required
@permission_required_custom(
    'leave_management.approve_leave'
)
def leave_review(
    request,
    leave_id
):
    if not can_manage_leave_records(
        request.user
    ):
        messages.error(
            request,
            (
                'You are not allowed to review '
                'leave records.'
            )
        )

        return redirect(
            'leave_list'
        )

    leave = get_object_or_404(
        (
            LeaveApplication.objects
            .select_related(
                'employee',
                'created_by',
                'reviewed_by'
            )
            .prefetch_related(
                'leave_dates'
            )
        ),
        id=leave_id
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

        try:
            with transaction.atomic():
                leave.admin_note = (
                    admin_note
                )

                leave.reviewed_by = (
                    request.user
                )

                leave.reviewed_at = (
                    timezone.now()
                )

                leave.save(
                    update_fields=[
                        'admin_note',
                        'reviewed_by',
                        'reviewed_at',
                        'updated_at',
                    ]
                )

                leave_dates = (
                    leave.leave_dates.all()
                )

                if action == 'approve_all':
                    leave_dates.update(
                        status=(
                            LeaveApplicationDate
                            .STATUS_APPROVED
                        ),
                        admin_note=admin_note
                    )

                elif action == 'reject_all':
                    leave_dates.update(
                        status=(
                            LeaveApplicationDate
                            .STATUS_REJECTED
                        ),
                        admin_note=admin_note
                    )

                elif (
                    action
                    == 'approve_selected'
                ):
                    if not approved_date_ids:
                        messages.error(
                            request,
                            (
                                'Please select at '
                                'least one leave date '
                                'to approve.'
                            )
                        )

                        return redirect(
                            'leave_review',
                            leave_id=leave.id
                        )

                    leave_dates.update(
                        status=(
                            LeaveApplicationDate
                            .STATUS_REJECTED
                        ),
                        admin_note=admin_note
                    )

                    (
                        leave_dates
                        .filter(
                            id__in=(
                                approved_date_ids
                            )
                        )
                        .update(
                            status=(
                                LeaveApplicationDate
                                .STATUS_APPROVED
                            ),
                            admin_note=admin_note
                        )
                    )

                else:
                    messages.error(
                        request,
                        (
                            'Invalid review '
                            'action.'
                        )
                    )

                    return redirect(
                        'leave_review',
                        leave_id=leave.id
                    )

                leave.update_status_from_dates()

            messages.success(
                request,
                (
                    'Leave application reviewed '
                    'successfully.'
                )
            )

            return redirect(
                'leave_detail',
                leave_id=leave.id
            )

        except Exception as error:
            messages.error(
                request,
                (
                    'Failed to review leave: '
                    f'{str(error)}'
                )
            )

    return render(
        request,
        'backend/leaves/leave_review.html',
        {
            'leave': leave,
        }
    )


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

    if request.method == 'POST':
        employee_name = (
            leave.employee.get_full_name()
            or leave.employee.username
        )

        leave.delete()

        messages.success(
            request,
            (
                f'Leave for "{employee_name}" '
                'deleted successfully.'
            )
        )

    return redirect(
        'leave_list'
    )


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