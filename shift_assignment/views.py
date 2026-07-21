from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils import timezone

from accounts.models import AttendanceUserMap
from attendance.decorators import admin_required
from shifts.models import Shift

from .forms import (
    ShiftAssignmentForm,
    ShiftSuggestionUpdateForm,
)
from .models import (
    ShiftAssignment,
    ShiftAssignmentSuggestion,
)
from .services import sync_shift_assignment_suggestions


def _is_ajax_request(request):
    return (
        request.headers.get('x-requested-with')
        == 'XMLHttpRequest'
    )


def _get_assignment_queryset():
    return (
        ShiftAssignment.objects
        .select_related(
            'employee',
            'employee__user',
            'employee__user__profile',
            'employee__user__profile__shift',
            'shift',
            'assigned_by',
        )
    )


def _get_suggestion_queryset():
    return (
        ShiftAssignmentSuggestion.objects
        .select_related(
            'employee',
            'employee__user',
            'employee__user__profile',
            'employee__user__profile__shift',
            'shift',
            'reviewed_by',
        )
    )


def _get_employee_display_name(employee):
    if not employee:
        return 'Unknown employee'

    user = employee.user

    if user:
        return (
            user.get_full_name()
            or employee.machine_name
            or user.username
        )

    return (
        employee.machine_name
        or f'Employee {employee.enrollid}'
    )


def _get_default_shift(employee):
    if not employee or not employee.user_id:
        return None

    try:
        return employee.user.profile.shift
    except Exception:
        return None


def _get_default_shift_display(employee):
    if not employee or not employee.user_id:
        return None

    try:
        profile = employee.user.profile
    except Exception:
        return None

    if profile.shift_id:
        return str(profile.shift)

    if profile.shift_category:
        return profile.get_shift_category_display()

    return None


def _add_form_errors_to_messages(request, form):
    errors = []

    for field_name, field_errors in form.errors.items():
        if field_name == '__all__':
            label = ''
        else:
            field = form.fields.get(field_name)

            label = (
                field.label
                if field
                else field_name.replace('_', ' ').title()
            )

        for error in field_errors:
            if label:
                errors.append(f'{label}: {error}')
            else:
                errors.append(str(error))

    if errors:
        messages.error(
            request,
            ' '.join(errors),
        )
    else:
        messages.error(
            request,
            'Please fix the errors below.',
        )


@login_required
@admin_required
def shift_assignment_list(request):
    search = request.GET.get(
        'search',
        '',
    ).strip()

    page_number = request.GET.get(
        'page',
        1,
    )

    assignments = (
        _get_assignment_queryset()
        .all()
        .order_by(
            '-shift_date',
            'employee__enrollid',
        )
    )

    if search:
        assignments = assignments.filter(
            Q(
                employee__machine_name__icontains=search
            )
            | Q(
                employee__user__username__icontains=search
            )
            | Q(
                employee__user__first_name__icontains=search
            )
            | Q(
                employee__user__last_name__icontains=search
            )
            | Q(
                employee__enrollid__icontains=search
            )
            | Q(
                shift__name__icontains=search
            )
            | Q(
                shift__category__icontains=search
            )
            | Q(
                notes__icontains=search
            )
            | Q(
                assigned_by__username__icontains=search
            )
        )

    total_assignments = assignments.count()

    paginator = Paginator(
        assignments,
        10,
    )

    page_obj = paginator.get_page(
        page_number,
    )

    employee_names = (
        AttendanceUserMap.objects
        .select_related('user')
        .filter(
            user__isnull=False,
        )
        .order_by(
            'machine_name',
            'enrollid',
        )
        .values_list(
            'machine_name',
            flat=True,
        )
    )

    shift_names = (
        Shift.objects
        .filter(
            is_active=True,
        )
        .order_by(
            'name',
            'category',
        )
        .values_list(
            'name',
            flat=True,
        )
    )

    context = {
        'page_obj': page_obj,
        'search': search,
        'total_assignments': total_assignments,
        'employee_names': employee_names,
        'shift_names': shift_names,
    }

    if _is_ajax_request(request):
        table_html = render_to_string(
            'backend/shift_assignment_table_partial.html',
            context,
            request=request,
        )

        return JsonResponse({
            'success': True,
            'table_html': table_html,
            'total_assignments': total_assignments,
            'current_page': page_obj.number,
            'showing': len(page_obj),
            'has_next': page_obj.has_next(),
            'has_previous': page_obj.has_previous(),
        })

    return render(
        request,
        'backend/shift_assignment_list.html',
        context,
    )


@login_required
@admin_required
def shift_assignment_sync_ajax(request):
    if request.method != 'POST':
        return JsonResponse(
            {
                'success': False,
                'message': 'Invalid request method.',
            },
            status=405,
        )

    try:
        start_date = request.POST.get(
            'start_date'
        )

        end_date = request.POST.get(
            'end_date'
        )

        parsed_start_date = None
        parsed_end_date = None

        if start_date:
            try:
                parsed_start_date = timezone.datetime.strptime(
                    start_date,
                    '%Y-%m-%d',
                ).date()
            except ValueError:
                return JsonResponse(
                    {
                        'success': False,
                        'message': (
                            'Invalid start date format. '
                            'Use YYYY-MM-DD.'
                        ),
                    },
                    status=400,
                )

        if end_date:
            try:
                parsed_end_date = timezone.datetime.strptime(
                    end_date,
                    '%Y-%m-%d',
                ).date()
            except ValueError:
                return JsonResponse(
                    {
                        'success': False,
                        'message': (
                            'Invalid end date format. '
                            'Use YYYY-MM-DD.'
                        ),
                    },
                    status=400,
                )

        result = (
            sync_shift_assignment_suggestions(
                start_date=parsed_start_date,
                end_date=parsed_end_date,
            )
            or {}
        )

        return JsonResponse({
            'success': True,
            'created': result.get(
                'created',
                0,
            ),
            'updated': result.get(
                'updated',
                0,
            ),
            'skipped': result.get(
                'skipped',
                0,
            ),
            'eligible_employees': result.get(
                'eligible_employees',
                0,
            ),
            'matched_default': result.get(
                'matched_default',
                0,
            ),
            'assignment_exists': result.get(
                'assignment_exists',
                0,
            ),
            'insufficient_match': result.get(
                'insufficient_match',
                0,
            ),
            'start_date': result.get(
                'start_date',
            ),
            'end_date': result.get(
                'end_date',
            ),
            'message': result.get(
                'message',
                (
                    'Shift suggestion sync '
                    'completed successfully.'
                ),
            ),
        })

    except Exception as error:
        return JsonResponse(
            {
                'success': False,
                'message': (
                    'Shift suggestion sync failed: '
                    f'{error}'
                ),
            },
            status=500,
        )


@login_required
@admin_required
def shift_assignment_create(request):
    """
    Create a temporary one-day Shift override.

    This does not modify the employee's permanent Profile.shift.
    """

    if request.method == 'POST':
        form = ShiftAssignmentForm(
            request.POST,
        )

        if form.is_valid():
            employee = form.cleaned_data[
                'employee'
            ]

            shift = form.cleaned_data[
                'shift'
            ]

            shift_date = form.cleaned_data[
                'shift_date'
            ]

            notes = (
                form.cleaned_data.get(
                    'notes'
                )
                or ''
            ).strip()

            is_active = form.cleaned_data.get(
                'is_active',
                False,
            )

            try:
                with transaction.atomic():
                    existing_assignment = (
                        ShiftAssignment.objects
                        .select_for_update()
                        .filter(
                            employee=employee,
                            shift_date=shift_date,
                        )
                        .first()
                    )

                    if existing_assignment:
                        form.add_error(
                            'shift_date',
                            (
                                f'{_get_employee_display_name(employee)} '
                                'already has a Shift assignment for '
                                f'{shift_date.strftime("%d %B %Y")}. '
                                'Please edit the existing assignment.'
                            ),
                        )

                        messages.error(
                            request,
                            (
                                'A Shift assignment already exists '
                                'for this employee and date.'
                            ),
                        )
                    else:
                        assignment = form.save(
                            commit=False,
                        )

                        assignment.employee = employee
                        assignment.shift = shift
                        assignment.shift_date = shift_date
                        assignment.notes = notes or None
                        assignment.is_active = is_active
                        assignment.assigned_by = request.user

                        assignment.save()

                        messages.success(
                            request,
                            (
                                f'{shift} was assigned to '
                                f'{_get_employee_display_name(employee)} '
                                f'for {shift_date.strftime("%d %B %Y")}. '
                                'The employee default Shift was not changed.'
                            ),
                        )

                        return redirect(
                            'shift_assignment_list'
                        )

            except ValidationError as error:
                if hasattr(
                    error,
                    'message_dict',
                ):
                    for (
                        field_name,
                        field_errors,
                    ) in error.message_dict.items():
                        target_field = (
                            field_name
                            if field_name in form.fields
                            else None
                        )

                        for field_error in field_errors:
                            form.add_error(
                                target_field,
                                field_error,
                            )
                else:
                    form.add_error(
                        None,
                        error,
                    )

                messages.error(
                    request,
                    (
                        'The Shift assignment could '
                        'not be created.'
                    ),
                )

            except IntegrityError:
                form.add_error(
                    'shift_date',
                    (
                        'This employee already has a '
                        'Shift assignment for this date.'
                    ),
                )

                messages.error(
                    request,
                    (
                        'This employee already has a '
                        'Shift assignment for this date.'
                    ),
                )

            except Exception as error:
                form.add_error(
                    None,
                    str(error),
                )

                messages.error(
                    request,
                    (
                        'An unexpected error occurred while '
                        'creating the Shift assignment.'
                    ),
                )

        else:
            _add_form_errors_to_messages(
                request,
                form,
            )

    else:
        initial = {}

        employee_id = request.GET.get(
            'employee'
        )

        shift_id = request.GET.get(
            'shift'
        )

        shift_date = request.GET.get(
            'shift_date'
        )

        if (
            employee_id
            and str(employee_id).isdigit()
        ):
            initial['employee'] = employee_id

        if (
            shift_id
            and str(shift_id).isdigit()
        ):
            initial['shift'] = shift_id

        if shift_date:
            initial['shift_date'] = shift_date

        initial['is_active'] = True

        form = ShiftAssignmentForm(
            initial=initial,
        )

    context = {
        'form': form,
        'page_title': (
            'Create Temporary Shift Assignment'
        ),
        'submit_text': 'Assign Shift',
        'is_update': False,
    }

    return render(
        request,
        'backend/shift_assignment_create.html',
        context,
    )


@login_required
@admin_required
def shift_assignment_update(
    request,
    assignment_id,
):
    """
    Update an existing one-day Shift override.

    Updating this assignment does not modify Profile.shift.
    """

    assignment = get_object_or_404(
        _get_assignment_queryset(),
        id=assignment_id,
    )

    original_employee = assignment.employee
    original_shift = assignment.shift
    original_shift_date = assignment.shift_date

    if request.method == 'POST':
        form = ShiftAssignmentForm(
            request.POST,
            instance=assignment,
        )

        if form.is_valid():
            employee = form.cleaned_data[
                'employee'
            ]

            shift = form.cleaned_data[
                'shift'
            ]

            shift_date = form.cleaned_data[
                'shift_date'
            ]

            notes = (
                form.cleaned_data.get(
                    'notes'
                )
                or ''
            ).strip()

            is_active = form.cleaned_data.get(
                'is_active',
                False,
            )

            try:
                with transaction.atomic():
                    locked_assignment = (
                        ShiftAssignment.objects
                        .select_for_update()
                        .get(
                            id=assignment.id,
                        )
                    )

                    conflicting_assignment = (
                        ShiftAssignment.objects
                        .select_for_update()
                        .filter(
                            employee=employee,
                            shift_date=shift_date,
                        )
                        .exclude(
                            id=locked_assignment.id,
                        )
                        .first()
                    )

                    if conflicting_assignment:
                        form.add_error(
                            'shift_date',
                            (
                                f'{_get_employee_display_name(employee)} '
                                'already has another Shift assignment '
                                f'for {shift_date.strftime("%d %B %Y")}.'
                            ),
                        )

                        messages.error(
                            request,
                            (
                                'Another Shift assignment already '
                                'exists for this employee and date.'
                            ),
                        )
                    else:
                        locked_assignment.employee = employee
                        locked_assignment.shift = shift
                        locked_assignment.shift_date = shift_date
                        locked_assignment.notes = notes or None
                        locked_assignment.is_active = is_active
                        locked_assignment.assigned_by = request.user

                        locked_assignment.save()

                        changes = []

                        if (
                            original_employee.id
                            != employee.id
                        ):
                            changes.append(
                                'employee'
                            )

                        if (
                            original_shift.id
                            != shift.id
                        ):
                            changes.append(
                                'Shift'
                            )

                        if (
                            original_shift_date
                            != shift_date
                        ):
                            changes.append(
                                'date'
                            )

                        change_text = (
                            ', '.join(changes)
                            if changes
                            else 'assignment details'
                        )

                        messages.success(
                            request,
                            (
                                f'The {change_text} were updated '
                                f'for {_get_employee_display_name(employee)}. '
                                'The employee default Shift was not changed.'
                            ),
                        )

                        return redirect(
                            'shift_assignment_list'
                        )

            except ShiftAssignment.DoesNotExist:
                messages.error(
                    request,
                    'This Shift assignment no longer exists.',
                )

                return redirect(
                    'shift_assignment_list'
                )

            except ValidationError as error:
                if hasattr(
                    error,
                    'message_dict',
                ):
                    for (
                        field_name,
                        field_errors,
                    ) in error.message_dict.items():
                        target_field = (
                            field_name
                            if field_name in form.fields
                            else None
                        )

                        for field_error in field_errors:
                            form.add_error(
                                target_field,
                                field_error,
                            )
                else:
                    form.add_error(
                        None,
                        error,
                    )

                messages.error(
                    request,
                    (
                        'The Shift assignment could '
                        'not be updated.'
                    ),
                )

            except IntegrityError:
                form.add_error(
                    'shift_date',
                    (
                        'Another Shift assignment already exists '
                        'for this employee and date.'
                    ),
                )

                messages.error(
                    request,
                    (
                        'Another Shift assignment already exists '
                        'for this employee and date.'
                    ),
                )

            except Exception as error:
                form.add_error(
                    None,
                    str(error),
                )

                messages.error(
                    request,
                    (
                        'An unexpected error occurred while '
                        'updating the Shift assignment.'
                    ),
                )

        else:
            _add_form_errors_to_messages(
                request,
                form,
            )

    else:
        form = ShiftAssignmentForm(
            instance=assignment,
        )

    context = {
        'form': form,
        'assignment': assignment,
        'page_title': (
            'Update Temporary Shift Assignment'
        ),
        'submit_text': 'Update Assignment',
        'is_update': True,
        'employee_default_shift': (
            _get_default_shift_display(
                assignment.employee
            )
        ),
    }

    return render(
        request,
        'backend/shift_assignment_update.html',
        context,
    )


@login_required
@admin_required
def shift_assignment_delete(
    request,
    assignment_id,
):
    assignment = get_object_or_404(
        _get_assignment_queryset(),
        id=assignment_id,
    )

    if request.method != 'POST':
        messages.error(
            request,
            'Invalid request method.',
        )

        return redirect(
            'shift_assignment_list'
        )

    employee_name = _get_employee_display_name(
        assignment.employee
    )

    shift_name = str(
        assignment.shift
    )

    shift_date = assignment.shift_date

    try:
        with transaction.atomic():
            assignment.delete()

        messages.success(
            request,
            (
                f'{shift_name} assignment for '
                f'{employee_name} on '
                f'{shift_date.strftime("%d %B %Y")} '
                'was deleted successfully.'
            ),
        )

    except Exception as error:
        messages.error(
            request,
            (
                'Failed to delete the Shift assignment: '
                f'{error}'
            ),
        )

    return redirect(
        'shift_assignment_list'
    )


@login_required
@admin_required
def shift_suggestion_list(request):
    search = request.GET.get(
        'search',
        '',
    ).strip()

    status = request.GET.get(
        'status',
        'pending',
    ).strip()

    page_number = request.GET.get(
        'page',
        1,
    )

    all_suggestions = (
        _get_suggestion_queryset()
        .all()
        .order_by(
            '-shift_date',
            'employee__enrollid',
        )
    )

    suggestions = all_suggestions

    valid_statuses = {
        value
        for value, label
        in ShiftAssignmentSuggestion.STATUS_CHOICES
    }

    if status in valid_statuses:
        suggestions = suggestions.filter(
            status=status,
        )
    elif status:
        status = ''

    if search:
        suggestions = suggestions.filter(
            Q(
                employee__machine_name__icontains=search
            )
            | Q(
                employee__user__username__icontains=search
            )
            | Q(
                employee__user__first_name__icontains=search
            )
            | Q(
                employee__user__last_name__icontains=search
            )
            | Q(
                employee__enrollid__icontains=search
            )
            | Q(
                employee__user__profile__shift__name__icontains=search
            )
            | Q(
                shift__name__icontains=search
            )
            | Q(
                shift__category__icontains=search
            )
            | Q(
                detection_note__icontains=search
            )
            | Q(
                conflict_reason__icontains=search
            )
        )

    total_suggestions = suggestions.count()

    pending_count = (
        all_suggestions
        .filter(status='pending')
        .count()
    )

    approved_count = (
        all_suggestions
        .filter(status='approved')
        .count()
    )

    rejected_count = (
        all_suggestions
        .filter(status='rejected')
        .count()
    )

    conflict_count = (
        all_suggestions
        .filter(has_conflict=True)
        .count()
    )

    paginator = Paginator(
        suggestions,
        10,
    )

    page_obj = paginator.get_page(
        page_number,
    )

    employee_names = (
        AttendanceUserMap.objects
        .select_related('user')
        .filter(
            user__isnull=False,
        )
        .order_by(
            'machine_name',
            'enrollid',
        )
        .values_list(
            'machine_name',
            flat=True,
        )
    )

    shift_names = (
        Shift.objects
        .filter(
            is_active=True,
        )
        .order_by(
            'name',
            'category',
        )
        .values_list(
            'name',
            flat=True,
        )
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
        'status_choices': (
            ShiftAssignmentSuggestion.STATUS_CHOICES
        ),
    }

    if _is_ajax_request(request):
        table_html = render_to_string(
            'backend/shift_suggestion_table_partial.html',
            context,
            request=request,
        )

        return JsonResponse({
            'success': True,
            'table_html': table_html,
            'total_suggestions': total_suggestions,
            'current_page': page_obj.number,
            'showing': len(page_obj),
            'pending_count': pending_count,
            'approved_count': approved_count,
            'rejected_count': rejected_count,
            'conflict_count': conflict_count,
            'has_next': page_obj.has_next(),
            'has_previous': page_obj.has_previous(),
        })

    return render(
        request,
        'backend/shift_suggestion_list.html',
        context,
    )


@login_required
@admin_required
def shift_suggestion_update(
    request,
    suggestion_id,
):
    suggestion = get_object_or_404(
        _get_suggestion_queryset(),
        id=suggestion_id,
    )

    if request.method == 'POST':
        previous_status = suggestion.status

        form = ShiftSuggestionUpdateForm(
            request.POST,
            instance=suggestion,
        )

        if form.is_valid():
            try:
                with transaction.atomic():
                    obj = form.save(
                        commit=False,
                    )

                    if obj.status in [
                        'approved',
                        'rejected',
                    ]:
                        obj.reviewed_by = request.user
                        obj.reviewed_at = timezone.now()

                    elif (
                        previous_status
                        in ['approved', 'rejected']
                        and obj.status == 'pending'
                    ):
                        obj.reviewed_by = None
                        obj.reviewed_at = None

                    obj.save()

                messages.success(
                    request,
                    (
                        'Shift suggestion updated '
                        'successfully.'
                    ),
                )

                return redirect(
                    'shift_suggestion_list'
                )

            except ValidationError as error:
                form.add_error(
                    None,
                    error,
                )

            except Exception as error:
                form.add_error(
                    None,
                    str(error),
                )

        _add_form_errors_to_messages(
            request,
            form,
        )

    else:
        form = ShiftSuggestionUpdateForm(
            instance=suggestion,
        )

    return render(
        request,
        'backend/shift_suggestion_update.html',
        {
            'form': form,
            'suggestion': suggestion,
            'default_shift': (
                _get_default_shift_display(
                    suggestion.employee
                )
            ),
        },
    )


@login_required
@admin_required
def shift_suggestion_approve(
    request,
    suggestion_id,
):
    suggestion = get_object_or_404(
        _get_suggestion_queryset(),
        id=suggestion_id,
    )

    if request.method != 'POST':
        messages.error(
            request,
            'Invalid request method.',
        )

        return redirect(
            'shift_suggestion_list'
        )

    if suggestion.status == 'approved':
        messages.info(
            request,
            'This suggestion is already approved.',
        )

        return redirect(
            'shift_suggestion_list'
        )

    if suggestion.status == 'rejected':
        messages.error(
            request,
            (
                'A rejected suggestion cannot '
                'be approved.'
            ),
        )

        return redirect(
            'shift_suggestion_list'
        )

    if not suggestion.shift.is_active:
        messages.error(
            request,
            (
                'The suggested Shift is inactive '
                'and cannot be assigned.'
            ),
        )

        return redirect(
            'shift_suggestion_list'
        )

    try:
        with transaction.atomic():
            locked_suggestion = (
                ShiftAssignmentSuggestion.objects
                .select_for_update()
                .select_related(
                    'employee',
                    'employee__user',
                    'employee__user__profile',
                    'employee__user__profile__shift',
                    'shift',
                )
                .get(
                    id=suggestion.id,
                )
            )

            if locked_suggestion.status == 'approved':
                messages.info(
                    request,
                    (
                        'This suggestion was already '
                        'approved.'
                    ),
                )

                return redirect(
                    'shift_suggestion_list'
                )

            if locked_suggestion.status == 'rejected':
                messages.error(
                    request,
                    (
                        'A rejected suggestion cannot '
                        'be approved.'
                    ),
                )

                return redirect(
                    'shift_suggestion_list'
                )

            existing_assignment = (
                ShiftAssignment.objects
                .select_for_update()
                .filter(
                    employee=locked_suggestion.employee,
                    shift_date=locked_suggestion.shift_date,
                )
                .select_related('shift')
                .first()
            )

            if existing_assignment:
                locked_suggestion.has_conflict = True
                locked_suggestion.conflict_reason = (
                    'This employee already has '
                    f'{existing_assignment.shift} assigned '
                    'for this date.'
                )

                locked_suggestion.save(
                    update_fields=[
                        'has_conflict',
                        'conflict_reason',
                        'updated_at',
                    ]
                )

                messages.error(
                    request,
                    (
                        'This employee already has a '
                        'one-day Shift assignment for this date. '
                        'Edit the existing assignment instead.'
                    ),
                )

                return redirect(
                    'shift_suggestion_list'
                )

            default_shift = _get_default_shift(
                locked_suggestion.employee
            )

            assignment_note_parts = [
                'Created from approved Shift suggestion.',
            ]

            if default_shift:
                assignment_note_parts.append(
                    f'Default Shift: {default_shift}.'
                )

            assignment_note_parts.append(
                f'Suggested Shift: {locked_suggestion.shift}.'
            )

            if locked_suggestion.detection_note:
                assignment_note_parts.append(
                    locked_suggestion.detection_note
                )

            assignment_notes = ' '.join(
                assignment_note_parts
            )

            ShiftAssignment.objects.create(
                employee=locked_suggestion.employee,
                shift=locked_suggestion.shift,
                shift_date=locked_suggestion.shift_date,
                notes=assignment_notes[:255],
                assigned_by=request.user,
                is_active=True,
            )

            locked_suggestion.status = 'approved'
            locked_suggestion.reviewed_by = request.user
            locked_suggestion.reviewed_at = timezone.now()
            locked_suggestion.has_conflict = False
            locked_suggestion.conflict_reason = None

            locked_suggestion.save(
                update_fields=[
                    'status',
                    'reviewed_by',
                    'reviewed_at',
                    'has_conflict',
                    'conflict_reason',
                    'updated_at',
                ]
            )

        messages.success(
            request,
            (
                f'{locked_suggestion.shift} was approved '
                f'for {_get_employee_display_name(locked_suggestion.employee)} '
                f'on {locked_suggestion.shift_date.strftime("%d %B %Y")}. '
                'A one-day Shift assignment was created. '
                'The permanent default Shift was not changed.'
            ),
        )

    except (
        IntegrityError,
        ValidationError,
    ) as error:
        ShiftAssignmentSuggestion.objects.filter(
            id=suggestion.id,
        ).update(
            has_conflict=True,
            conflict_reason=(
                'A Shift assignment already exists '
                'for this employee and date.'
            ),
            updated_at=timezone.now(),
        )

        messages.error(
            request,
            (
                'This employee already has a '
                'Shift assignment for this date. '
                f'{error}'
            ),
        )

    except Exception as error:
        messages.error(
            request,
            (
                'Failed to approve the suggestion: '
                f'{error}'
            ),
        )

    return redirect(
        'shift_suggestion_list'
    )


@login_required
@admin_required
def shift_suggestion_reject(
    request,
    suggestion_id,
):
    suggestion = get_object_or_404(
        ShiftAssignmentSuggestion,
        id=suggestion_id,
    )

    if request.method != 'POST':
        messages.error(
            request,
            'Invalid request method.',
        )

        return redirect(
            'shift_suggestion_list'
        )

    if suggestion.status == 'approved':
        messages.error(
            request,
            (
                'An approved suggestion cannot '
                'be rejected.'
            ),
        )

        return redirect(
            'shift_suggestion_list'
        )

    suggestion.status = 'rejected'
    suggestion.reviewed_by = request.user
    suggestion.reviewed_at = timezone.now()
    suggestion.has_conflict = False
    suggestion.conflict_reason = None

    suggestion.save(
        update_fields=[
            'status',
            'reviewed_by',
            'reviewed_at',
            'has_conflict',
            'conflict_reason',
            'updated_at',
        ]
    )

    messages.success(
        request,
        (
            'Shift suggestion rejected '
            'successfully.'
        ),
    )

    return redirect(
        'shift_suggestion_list'
    )


@login_required
@admin_required
def shift_suggestion_delete(
    request,
    suggestion_id,
):
    suggestion = get_object_or_404(
        ShiftAssignmentSuggestion,
        id=suggestion_id,
    )

    if request.method != 'POST':
        messages.error(
            request,
            'Invalid request method.',
        )

        return redirect(
            'shift_suggestion_list'
        )

    try:
        suggestion.delete()

        messages.success(
            request,
            (
                'Shift suggestion deleted '
                'successfully.'
            ),
        )

    except Exception as error:
        messages.error(
            request,
            (
                'Failed to delete the Shift suggestion: '
                f'{error}'
            ),
        )

    return redirect(
        'shift_suggestion_list'
    )