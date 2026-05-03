from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils import timezone

from attendance.decorators import admin_required
from accounts.models import AttendanceUserMap
from shifts.models import Shift

from .forms import ShiftAssignmentForm, ShiftSuggestionUpdateForm
from .models import ShiftAssignment, ShiftAssignmentSuggestion
from .services import sync_shift_assignment_suggestions


@login_required
@admin_required
def shift_assignment_list(request):
    search = request.GET.get('search', '').strip()
    page_number = request.GET.get('page', 1)

    assignments = (
        ShiftAssignment.objects
        .select_related(
            'employee',
            'employee__user',
            'employee__user__profile',
            'shift',
            'assigned_by',
        )
        .all()
        .order_by('-shift_date', 'employee__enrollid')
    )

    if search:
        assignments = assignments.filter(
            Q(employee__machine_name__icontains=search) |
            Q(employee__user__username__icontains=search) |
            Q(employee__user__first_name__icontains=search) |
            Q(employee__user__last_name__icontains=search) |
            Q(employee__enrollid__icontains=search) |
            Q(shift__name__icontains=search) |
            Q(notes__icontains=search)
        )

    total_assignments = assignments.count()

    paginator = Paginator(assignments, 10)
    page_obj = paginator.get_page(page_number)

    employee_names = (
        AttendanceUserMap.objects
        .select_related('user')
        .order_by('machine_name', 'enrollid')
        .values_list('machine_name', flat=True)
    )

    shift_names = (
        Shift.objects
        .order_by('name')
        .values_list('name', flat=True)
    )

    context = {
        'page_obj': page_obj,
        'search': search,
        'total_assignments': total_assignments,
        'employee_names': employee_names,
        'shift_names': shift_names,
    }

    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        table_html = render_to_string(
            'backend/shift_assignment_table_partial.html',
            context,
            request=request
        )

        return JsonResponse({
            'table_html': table_html,
            'total_assignments': total_assignments,
            'current_page': page_obj.number,
            'showing': len(page_obj),
        })

    return render(request, 'backend/shift_assignment_list.html', context)


@login_required
@admin_required
def shift_assignment_sync_ajax(request):
    if request.method != 'POST':
        return JsonResponse({
            'success': False,
            'message': 'Invalid request method.'
        }, status=400)

    try:
        result = sync_shift_assignment_suggestions()

        return JsonResponse({
            'success': True,
            'created': result.get('created', 0),
            'skipped': result.get('skipped', 0),
            'eligible_employees': result.get('eligible_employees', 0),
            'message': result.get('message', 'Shift suggestion sync completed successfully.')
        })

    except Exception as e:
        return JsonResponse({
            'success': False,
            'message': str(e)
        }, status=500)


@login_required
@admin_required
def shift_assignment_create(request):
    if request.method == 'POST':
        form = ShiftAssignmentForm(request.POST)

        if form.is_valid():
            try:
                obj = form.save(commit=False)
                obj.assigned_by = request.user
                obj.save()

                messages.success(request, 'Shift assignment created successfully.')
                return redirect('shift_assignment_list')

            except IntegrityError:
                messages.error(
                    request,
                    'This employee already has a shift assignment for this date.'
                )

        else:
            messages.error(request, 'Please fix the errors below.')
    else:
        form = ShiftAssignmentForm()

    return render(request, 'backend/shift_assignment_create.html', {
        'form': form,
    })


@login_required
@admin_required
def shift_assignment_update(request, assignment_id):
    assignment = get_object_or_404(
        ShiftAssignment.objects.select_related(
            'employee',
            'employee__user',
            'shift',
            'assigned_by',
        ),
        id=assignment_id
    )

    if request.method == 'POST':
        form = ShiftAssignmentForm(request.POST, instance=assignment)

        if form.is_valid():
            try:
                obj = form.save(commit=False)

                if not obj.assigned_by:
                    obj.assigned_by = request.user

                obj.save()

                messages.success(request, 'Shift assignment updated successfully.')
                return redirect('shift_assignment_list')

            except IntegrityError:
                messages.error(
                    request,
                    'This employee already has a shift assignment for this date.'
                )

        else:
            messages.error(request, 'Please fix the errors below.')
    else:
        form = ShiftAssignmentForm(instance=assignment)

    return render(request, 'backend/shift_assignment_update.html', {
        'form': form,
        'assignment': assignment,
    })


@login_required
@admin_required
def shift_assignment_delete(request, assignment_id):
    assignment = get_object_or_404(ShiftAssignment, id=assignment_id)

    if request.method == 'POST':
        assignment.delete()
        messages.success(request, 'Shift assignment deleted successfully.')

    return redirect('shift_assignment_list')


@login_required
@admin_required
def shift_suggestion_list(request):
    search = request.GET.get('search', '').strip()
    status = request.GET.get('status', 'pending').strip()
    page_number = request.GET.get('page', 1)

    all_suggestions = (
        ShiftAssignmentSuggestion.objects
        .select_related(
            'employee',
            'employee__user',
            'employee__user__profile',
            'shift',
            'reviewed_by',
        )
        .all()
        .order_by('-shift_date', 'employee__enrollid')
    )

    suggestions = all_suggestions

    if status:
        suggestions = suggestions.filter(status=status)

    if search:
        suggestions = suggestions.filter(
            Q(employee__machine_name__icontains=search) |
            Q(employee__user__username__icontains=search) |
            Q(employee__user__first_name__icontains=search) |
            Q(employee__user__last_name__icontains=search) |
            Q(employee__enrollid__icontains=search) |
            Q(shift__name__icontains=search) |
            Q(detection_note__icontains=search) |
            Q(conflict_reason__icontains=search)
        )

    total_suggestions = suggestions.count()
    pending_count = all_suggestions.filter(status='pending').count()
    approved_count = all_suggestions.filter(status='approved').count()
    rejected_count = all_suggestions.filter(status='rejected').count()
    conflict_count = all_suggestions.filter(has_conflict=True).count()

    paginator = Paginator(suggestions, 10)
    page_obj = paginator.get_page(page_number)

    employee_names = (
        AttendanceUserMap.objects
        .order_by('machine_name', 'enrollid')
        .values_list('machine_name', flat=True)
    )

    shift_names = (
        Shift.objects
        .order_by('name')
        .values_list('name', flat=True)
    )

    context = {
        'page_obj': page_obj,
        'search': search,
        'status': status,
        'total_suggestions': total_suggestions,
        'pending_count': pending_count,
        'approved_count': approved_count,
        'rejected_count': rejected_count,
        'conflict_count': conflict_count,
        'employee_names': employee_names,
        'shift_names': shift_names,
        'status_choices': ShiftAssignmentSuggestion.STATUS_CHOICES,
    }

    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        table_html = render_to_string(
            'backend/shift_suggestion_table_partial.html',
            context,
            request=request
        )

        return JsonResponse({
            'table_html': table_html,
            'total_suggestions': total_suggestions,
            'current_page': page_obj.number,
            'showing': len(page_obj),
            'pending_count': pending_count,
            'approved_count': approved_count,
            'rejected_count': rejected_count,
            'conflict_count': conflict_count,
        })

    return render(request, 'backend/shift_suggestion_list.html', context)


@login_required
@admin_required
def shift_suggestion_update(request, suggestion_id):
    suggestion = get_object_or_404(
        ShiftAssignmentSuggestion.objects.select_related(
            'employee',
            'employee__user',
            'shift',
            'reviewed_by',
        ),
        id=suggestion_id
    )

    if request.method == 'POST':
        form = ShiftSuggestionUpdateForm(request.POST, instance=suggestion)

        if form.is_valid():
            obj = form.save(commit=False)

            if obj.status in ['approved', 'rejected'] and not obj.reviewed_by:
                obj.reviewed_by = request.user
                obj.reviewed_at = timezone.now()

            obj.save()

            messages.success(request, 'Shift suggestion updated successfully.')
            return redirect('shift_suggestion_list')

        messages.error(request, 'Please fix the errors below.')
    else:
        form = ShiftSuggestionUpdateForm(instance=suggestion)

    return render(request, 'backend/shift_suggestion_update.html', {
        'form': form,
        'suggestion': suggestion,
    })


@login_required
@admin_required
def shift_suggestion_approve(request, suggestion_id):
    suggestion = get_object_or_404(
        ShiftAssignmentSuggestion.objects.select_related(
            'employee',
            'employee__user',
            'shift',
        ),
        id=suggestion_id
    )

    if request.method != 'POST':
        return redirect('shift_suggestion_list')

    if suggestion.status == 'approved':
        messages.info(request, 'This suggestion is already approved.')
        return redirect('shift_suggestion_list')

    if suggestion.status == 'rejected':
        messages.error(request, 'Rejected suggestion cannot be approved.')
        return redirect('shift_suggestion_list')

    try:
        with transaction.atomic():
            assignment, created = ShiftAssignment.objects.get_or_create(
                employee=suggestion.employee,
                shift_date=suggestion.shift_date,
                defaults={
                    'shift': suggestion.shift,
                    'notes': suggestion.detection_note,
                    'assigned_by': request.user,
                    'is_active': True,
                }
            )

            if not created:
                suggestion.has_conflict = True
                suggestion.conflict_reason = (
                    'This employee already has a shift assignment for this date.'
                )
                suggestion.save(update_fields=[
                    'has_conflict',
                    'conflict_reason',
                    'updated_at',
                ])

                messages.error(
                    request,
                    'This employee already has a shift assignment for this date.'
                )
                return redirect('shift_suggestion_list')

            suggestion.status = 'approved'
            suggestion.reviewed_by = request.user
            suggestion.reviewed_at = timezone.now()
            suggestion.has_conflict = False
            suggestion.conflict_reason = None
            suggestion.save(update_fields=[
                'status',
                'reviewed_by',
                'reviewed_at',
                'has_conflict',
                'conflict_reason',
                'updated_at',
            ])

        messages.success(request, 'Shift suggestion approved and assignment created successfully.')

    except IntegrityError:
        suggestion.has_conflict = True
        suggestion.conflict_reason = 'Duplicate assignment conflict.'
        suggestion.save(update_fields=[
            'has_conflict',
            'conflict_reason',
            'updated_at',
        ])

        messages.error(
            request,
            'This employee already has a shift assignment for this date.'
        )

    except Exception as e:
        messages.error(request, f'Failed to approve suggestion: {str(e)}')

    return redirect('shift_suggestion_list')


@login_required
@admin_required
def shift_suggestion_reject(request, suggestion_id):
    suggestion = get_object_or_404(
        ShiftAssignmentSuggestion,
        id=suggestion_id
    )

    if request.method == 'POST':
        if suggestion.status == 'approved':
            messages.error(request, 'Approved suggestion cannot be rejected.')
            return redirect('shift_suggestion_list')

        suggestion.status = 'rejected'
        suggestion.reviewed_by = request.user
        suggestion.reviewed_at = timezone.now()
        suggestion.save(update_fields=[
            'status',
            'reviewed_by',
            'reviewed_at',
            'updated_at',
        ])

        messages.success(request, 'Shift suggestion rejected successfully.')

    return redirect('shift_suggestion_list')


@login_required
@admin_required
def shift_suggestion_delete(request, suggestion_id):
    suggestion = get_object_or_404(
        ShiftAssignmentSuggestion,
        id=suggestion_id
    )

    if request.method == 'POST':
        suggestion.delete()
        messages.success(request, 'Shift suggestion deleted successfully.')

    return redirect('shift_suggestion_list')