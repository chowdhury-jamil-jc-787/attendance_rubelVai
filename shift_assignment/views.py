from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import render, redirect, get_object_or_404
from django.template.loader import render_to_string
from django.http import JsonResponse
from django.utils import timezone

from attendance.decorators import admin_required
from accounts.models import AttendanceUserMap
from shifts.models import Shift
from .models import ShiftAssignment, ShiftAssignmentSuggestion
from .forms import ShiftAssignmentForm, ShiftSuggestionUpdateForm
from .services import sync_shift_assignment_suggestions


@login_required
@admin_required
def shift_assignment_list(request):
    search = request.GET.get('search', '').strip()
    page_number = request.GET.get('page', 1)

    assignments = ShiftAssignment.objects.select_related(
        'employee',
        'employee__user',
        'shift',
        'assigned_by'
    ).all()

    if search:
        assignments = assignments.filter(
            Q(employee__machine_name__icontains=search) |
            Q(employee__user__username__icontains=search) |
            Q(employee__enrollid__icontains=search) |
            Q(shift__name__icontains=search)
        )

    employee_names = AttendanceUserMap.objects.order_by('machine_name').values_list('machine_name', flat=True)
    shift_names = Shift.objects.order_by('name').values_list('name', flat=True)

    paginator = Paginator(assignments, 10)
    page_obj = paginator.get_page(page_number)

    total_assignments = assignments.count()

    context = {
        'page_obj': page_obj,
        'search': search,
        'total_assignments': total_assignments,
        'employee_names': [x for x in employee_names if x],
        'shift_names': list(shift_names),
    }

    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        table_html = render_to_string('backend/shift_assignment_table_partial.html', context, request=request)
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
            'created': result['created'],
            'skipped': result['skipped'],
            'message': result['message']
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
            obj = form.save(commit=False)
            obj.assigned_by = request.user
            obj.save()
            messages.success(request, 'Shift assignment created successfully.')
            return redirect('shift_assignment_list')
        messages.error(request, 'Please fix the errors below.')
    else:
        form = ShiftAssignmentForm()

    return render(request, 'backend/shift_assignment_create.html', {'form': form})


@login_required
@admin_required
def shift_assignment_update(request, assignment_id):
    assignment = get_object_or_404(ShiftAssignment, id=assignment_id)

    if request.method == 'POST':
        form = ShiftAssignmentForm(request.POST, instance=assignment)
        if form.is_valid():
            obj = form.save(commit=False)
            if not obj.assigned_by:
                obj.assigned_by = request.user
            obj.save()
            messages.success(request, 'Shift assignment updated successfully.')
            return redirect('shift_assignment_list')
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

    # Base queryset for ALL counters
    all_suggestions = ShiftAssignmentSuggestion.objects.select_related(
        'employee',
        'employee__user',
        'shift',
        'reviewed_by'
    ).all()

    # Filtered queryset for table
    suggestions = all_suggestions

    if status:
        suggestions = suggestions.filter(status=status)

    if search:
        suggestions = suggestions.filter(
            Q(employee__machine_name__icontains=search) |
            Q(employee__user__username__icontains=search) |
            Q(employee__enrollid__icontains=search) |
            Q(shift__name__icontains=search)
        )

    employee_names = AttendanceUserMap.objects.order_by('machine_name').values_list('machine_name', flat=True)
    shift_names = Shift.objects.order_by('name').values_list('name', flat=True)

    paginator = Paginator(suggestions, 10)
    page_obj = paginator.get_page(page_number)

    today = timezone.localdate()

    total_suggestions = all_suggestions.count()
    pending_count = all_suggestions.filter(status='pending').count()
    conflict_count = all_suggestions.filter(has_conflict=True).count()
    low_confidence_count = all_suggestions.filter(confidence='low').count()
    approved_today = all_suggestions.filter(status='approved', reviewed_at__date=today).count()
    rejected_today = all_suggestions.filter(status='rejected', reviewed_at__date=today).count()

    context = {
        'page_obj': page_obj,
        'search': search,
        'status': status,
        'total_suggestions': total_suggestions,
        'pending_count': pending_count,
        'conflict_count': conflict_count,
        'low_confidence_count': low_confidence_count,
        'approved_today': approved_today,
        'rejected_today': rejected_today,
        'employee_names': [x for x in employee_names if x],
        'shift_names': list(shift_names),
    }

    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        table_html = render_to_string('backend/shift_suggestion_table_partial.html', context, request=request)
        return JsonResponse({
            'table_html': table_html,
            'total_suggestions': total_suggestions,
            'pending_count': pending_count,
            'conflict_count': conflict_count,
            'low_confidence_count': low_confidence_count,
            'approved_today': approved_today,
            'rejected_today': rejected_today,
            'current_page': page_obj.number,
            'showing': len(page_obj),
        })

    return render(request, 'backend/shift_suggestion_list.html', context)


@login_required
@admin_required
def shift_suggestion_update(request, suggestion_id):
    suggestion = get_object_or_404(ShiftAssignmentSuggestion, id=suggestion_id)

    if request.method == 'POST':
        form = ShiftSuggestionUpdateForm(request.POST, instance=suggestion)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.reviewed_by = request.user
            obj.reviewed_at = timezone.now()
            obj.save()
            messages.success(request, 'Suggestion updated successfully.')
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
    suggestion = get_object_or_404(ShiftAssignmentSuggestion, id=suggestion_id)

    if request.method == 'POST':
        existing = ShiftAssignment.objects.filter(
            employee=suggestion.employee,
            shift_date=suggestion.shift_date
        ).first()

        if existing:
            suggestion.status = 'approved'
            suggestion.reviewed_by = request.user
            suggestion.reviewed_at = timezone.now()
            suggestion.detection_note = (suggestion.detection_note or '') + ' | Final assignment already existed.'
            suggestion.save()

            messages.warning(request, 'Suggestion marked approved, but final assignment already existed.')
            return redirect('shift_suggestion_list')

        ShiftAssignment.objects.create(
            employee=suggestion.employee,
            shift=suggestion.shift,
            shift_date=suggestion.shift_date,
            notes=f"Approved from suggestion. First punch: {suggestion.first_punch_date} {suggestion.first_punch_time}, Last punch: {suggestion.last_punch_date} {suggestion.last_punch_time}",
            assigned_by=request.user,
            is_active=True
        )

        suggestion.status = 'approved'
        suggestion.reviewed_by = request.user
        suggestion.reviewed_at = timezone.now()
        suggestion.save()

        messages.success(request, 'Suggestion approved and final shift assignment created.')

    return redirect('shift_suggestion_list')


@login_required
@admin_required
def shift_suggestion_reject(request, suggestion_id):
    suggestion = get_object_or_404(ShiftAssignmentSuggestion, id=suggestion_id)

    if request.method == 'POST':
        suggestion.status = 'rejected'
        suggestion.reviewed_by = request.user
        suggestion.reviewed_at = timezone.now()
        suggestion.save()
        messages.success(request, 'Suggestion rejected successfully.')

    return redirect('shift_suggestion_list')


@login_required
@admin_required
def shift_suggestion_delete(request, suggestion_id):
    suggestion = get_object_or_404(ShiftAssignmentSuggestion, id=suggestion_id)

    if request.method == 'POST':
        suggestion.delete()
        messages.success(request, 'Suggestion deleted successfully.')

    return redirect('shift_suggestion_list')