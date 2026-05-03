from datetime import datetime

from django.contrib import messages
from django.contrib.auth.models import User
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import render, redirect, get_object_or_404

from attendance.decorators import admin_required, permission_required_custom

from .forms import LeaveApplicationForm
from .models import LeaveApplication, LeaveApplicationDate


@login_required
@permission_required_custom('leave_management.view_leave_management')
def leave_list(request):
    search = request.GET.get('search', '').strip()
    page_number = request.GET.get('page', 1)

    leaves = (
        LeaveApplication.objects
        .select_related('employee', 'created_by')
        .prefetch_related('leave_dates')
        .all()
        .order_by('-created_at')
    )

    if search:
        leaves = leaves.filter(
            Q(employee__username__icontains=search) |
            Q(employee__first_name__icontains=search) |
            Q(employee__last_name__icontains=search) |
            Q(employee__email__icontains=search) |
            Q(reason__icontains=search)
        )

    paginator = Paginator(leaves, 10)
    page_obj = paginator.get_page(page_number)

    context = {
        'page_obj': page_obj,
        'search': search,
        'total_leaves': leaves.count(),
    }

    return render(request, 'backend/leaves/leave_list.html', context)


@login_required
@permission_required_custom('leave_management.create_leave')
def leave_create(request):
    if request.method == 'POST':
        form = LeaveApplicationForm(request.POST)

        if form.is_valid():
            leave_dates = form.cleaned_data['leave_dates']

            try:
                with transaction.atomic():
                    leave = form.save(commit=False)
                    leave.created_by = request.user
                    leave.save()

                    for date_string in leave_dates:
                        leave_date = datetime.strptime(date_string, '%Y-%m-%d').date()

                        LeaveApplicationDate.objects.create(
                            leave_application=leave,
                            leave_date=leave_date
                        )

                messages.success(request, 'Leave created successfully.')
                return redirect('leave_list')

            except ValueError:
                messages.error(request, 'Invalid date format. Please select date from calendar.')
            except Exception as e:
                messages.error(request, f'Failed to create leave: {str(e)}')

        else:
            messages.error(request, 'Please fix the errors below.')
    else:
        form = LeaveApplicationForm()

    return render(request, 'backend/leaves/leave_create.html', {
        'form': form,
    })


@login_required
@permission_required_custom('leave_management.edit_leave')
def leave_update(request, leave_id):
    leave = get_object_or_404(
        LeaveApplication.objects.prefetch_related('leave_dates'),
        id=leave_id
    )

    if request.method == 'POST':
        form = LeaveApplicationForm(request.POST, instance=leave)

        if form.is_valid():
            leave_dates = form.cleaned_data['leave_dates']

            try:
                with transaction.atomic():
                    leave = form.save(commit=False)
                    leave.save()

                    leave.leave_dates.all().delete()

                    for date_string in leave_dates:
                        leave_date = datetime.strptime(date_string, '%Y-%m-%d').date()

                        LeaveApplicationDate.objects.create(
                            leave_application=leave,
                            leave_date=leave_date
                        )

                messages.success(request, 'Leave updated successfully.')
                return redirect('leave_list')

            except ValueError:
                messages.error(request, 'Invalid date format. Please select date from calendar.')
            except Exception as e:
                messages.error(request, f'Failed to update leave: {str(e)}')

        else:
            messages.error(request, 'Please fix the errors below.')
    else:
        initial_dates = ','.join([
            item.leave_date.strftime('%Y-%m-%d')
            for item in leave.leave_dates.all().order_by('leave_date')
        ])

        form = LeaveApplicationForm(
            instance=leave,
            initial={
                'employee': leave.employee,
                'leave_dates': initial_dates,
            }
        )

    return render(request, 'backend/leaves/leave_update.html', {
        'form': form,
        'leave': leave,
        'selected_employee': leave.employee,
    })


@login_required
@permission_required_custom('leave_management.view_leave_management')
def leave_detail(request, leave_id):
    leave = get_object_or_404(
        LeaveApplication.objects
        .select_related('employee', 'created_by')
        .prefetch_related('leave_dates'),
        id=leave_id
    )

    return render(request, 'backend/leaves/leave_detail.html', {
        'leave': leave,
    })


@login_required
@permission_required_custom('leave_management.delete_leave')
def leave_delete(request, leave_id):
    leave = get_object_or_404(LeaveApplication, id=leave_id)

    if request.method == 'POST':
        employee_name = leave.employee.get_full_name() or leave.employee.username
        leave.delete()
        messages.success(request, f'Leave for "{employee_name}" deleted successfully.')

    return redirect('leave_list')


@login_required
@permission_required_custom('leave_management.view_leave_management')
def leave_user_search_ajax(request):
    search = request.GET.get('q', '').strip()

    users = User.objects.filter(is_active=True).order_by('username')

    if search:
        users = users.filter(
            Q(username__icontains=search) |
            Q(first_name__icontains=search) |
            Q(last_name__icontains=search) |
            Q(email__icontains=search)
        )

    users = users[:20]

    data = []

    for user in users:
        display_name = user.get_full_name() or user.username

        data.append({
            'id': user.id,
            'username': user.username,
            'name': display_name,
            'email': user.email or '',
            'label': f'{display_name} ({user.username})',
        })

    return JsonResponse({
        'success': True,
        'users': data,
    })