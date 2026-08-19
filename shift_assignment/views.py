from datetime import datetime

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import (
    get_object_or_404,
    redirect,
    render,
)
from django.template.loader import render_to_string
from django.utils import timezone

from accounts.models import AttendanceUserMap
from attendance.decorators import permission_required_custom
from shifts.models import Shift

from .forms import (
    ShiftAssignmentForm,
    ShiftSuggestionUpdateForm,
)
from .models import (
    ShiftAssignment,
    ShiftAssignmentSuggestion,
)
from .services import (
    sync_shift_assignment_suggestions,
)


def _is_ajax_request(request):
    return (
        request.headers.get(
            "x-requested-with",
            "",
        ).lower()
        == "xmlhttprequest"
    )


def _get_assignment_queryset():
    return (
        ShiftAssignment.objects
        .select_related(
            "employee",
            "employee__user",
            "employee__user__profile",
            "employee__user__profile__shift",
            "shift",
            "assigned_by",
        )
    )


def _get_suggestion_queryset():
    return (
        ShiftAssignmentSuggestion.objects
        .select_related(
            "employee",
            "employee__user",
            "employee__user__profile",
            "employee__user__profile__shift",
            "shift",
            "reviewed_by",
        )
    )


def _get_employee_display_name(employee):
    if not employee:
        return "Unknown employee"

    user = getattr(
        employee,
        "user",
        None,
    )

    if user:
        return (
            user.get_full_name()
            or employee.machine_name
            or user.username
        )

    return (
        employee.machine_name
        or f"Employee {employee.enrollid}"
    )


def _get_default_shift(employee):
    """
    Return the employee permanent/default Profile.shift.

    This intentionally ignores date-specific ShiftAssignment records.
    """
    if not employee:
        return None

    default_shift = getattr(
        employee,
        "default_shift",
        None,
    )

    if default_shift:
        return default_shift

    user = getattr(
        employee,
        "user",
        None,
    )

    if not user:
        return None

    profile = getattr(
        user,
        "profile",
        None,
    )

    if not profile:
        return None

    return getattr(
        profile,
        "shift",
        None,
    )


def _get_default_shift_display(employee):
    default_shift = _get_default_shift(
        employee
    )

    if default_shift:
        return default_shift.name

    if not employee:
        return "Not assigned"

    user = getattr(
        employee,
        "user",
        None,
    )

    profile = getattr(
        user,
        "profile",
        None,
    )

    if (
        profile
        and getattr(
            profile,
            "shift_category",
            None,
        )
    ):
        try:
            return (
                profile
                .get_shift_category_display()
            )
        except Exception:
            return (
                str(profile.shift_category)
                .replace("_", " ")
                .title()
            )

    return "Not assigned"


def _get_effective_shift(
    employee,
    shift_date,
):
    """
    Resolve the effective Shift using the required priority:

    1. Active date-specific ShiftAssignment.
    2. Profile.shift permanent/default Shift.
    3. None.
    """
    if not employee:
        return None

    effective_shift_method = getattr(
        employee,
        "get_effective_shift",
        None,
    )

    if callable(effective_shift_method):
        return effective_shift_method(
            shift_date
        )

    assignment = (
        ShiftAssignment.objects
        .select_related("shift")
        .filter(
            employee=employee,
            shift_date=shift_date,
            is_active=True,
        )
        .first()
    )

    if assignment:
        return assignment.shift

    return _get_default_shift(
        employee
    )


def _add_form_errors_to_messages(
    request,
    form,
):
    errors = []

    for (
        field_name,
        field_errors,
    ) in form.errors.items():
        if field_name == "__all__":
            label = ""
        else:
            field = form.fields.get(
                field_name
            )

            label = (
                field.label
                if field
                else field_name
                .replace("_", " ")
                .title()
            )

        for error in field_errors:
            if label:
                errors.append(
                    f"{label}: {error}"
                )
            else:
                errors.append(
                    str(error)
                )

    if errors:
        messages.error(
            request,
            " ".join(errors),
        )
    else:
        messages.error(
            request,
            "Please fix the errors below.",
        )


def _apply_validation_error_to_form(
    form,
    error,
):
    if hasattr(
        error,
        "message_dict",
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

        return

    if hasattr(
        error,
        "messages",
    ):
        for message in error.messages:
            form.add_error(
                None,
                message,
            )

        return

    form.add_error(
        None,
        str(error),
    )


def _mark_pending_suggestions_obsolete(
    employee,
    shift_date,
    reason=None,
    exclude_suggestion_id=None,
):
    """
    Mark pending suggestions obsolete when an active date-specific
    ShiftAssignment exists.

    ShiftAssignment is the final source of truth for that employee/date.
    """
    if not employee or not shift_date:
        return 0

    obsolete_reason = (
        reason
        or (
            "A date-specific Shift assignment already "
            "exists for this employee and date."
        )
    )

    suggestions = (
        ShiftAssignmentSuggestion.objects
        .filter(
            employee=employee,
            shift_date=shift_date,
            status=(
                ShiftAssignmentSuggestion
                .STATUS_PENDING
            ),
        )
    )

    if exclude_suggestion_id:
        suggestions = suggestions.exclude(
            id=exclude_suggestion_id
        )

    return suggestions.update(
        status=(
            ShiftAssignmentSuggestion
            .STATUS_OBSOLETE
        ),
        has_conflict=True,
        conflict_reason=obsolete_reason,
        reviewed_by=None,
        reviewed_at=None,
        updated_at=timezone.now(),
    )


def _parse_optional_date(
    raw_value,
    field_label,
):
    if not raw_value:
        return None, None

    try:
        parsed_date = datetime.strptime(
            raw_value,
            "%Y-%m-%d",
        ).date()

        return parsed_date, None

    except ValueError:
        return (
            None,
            (
                f"Invalid {field_label} format. "
                "Use YYYY-MM-DD."
            ),
        )


def _build_assignment_list_context(
    request,
):
    search = request.GET.get(
        "search",
        "",
    ).strip()

    page_number = request.GET.get(
        "page",
        1,
    )

    assignments = (
        _get_assignment_queryset()
        .all()
        .order_by(
            "-shift_date",
            "employee__enrollid",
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
                employee__device_id__icontains=search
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

    total_assignments = (
        assignments.count()
    )

    paginator = Paginator(
        assignments,
        10,
    )

    page_obj = paginator.get_page(
        page_number
    )

    employee_names = (
        AttendanceUserMap.objects
        .select_related(
            "user",
        )
        .filter(
            user__isnull=False,
        )
        .order_by(
            "machine_name",
            "enrollid",
        )
        .values_list(
            "machine_name",
            flat=True,
        )
    )

    shift_names = (
        Shift.objects
        .filter(
            is_active=True,
        )
        .order_by(
            "name",
            "category",
        )
        .values_list(
            "name",
            flat=True,
        )
    )

    return {
        "page_obj": page_obj,
        "search": search,
        "total_assignments": (
            total_assignments
        ),
        "employee_names": employee_names,
        "shift_names": shift_names,
    }


@login_required
@permission_required_custom(
    "shift_assignment.view_shift_assignment_management"
)
def shift_assignment_list(request):
    context = (
        _build_assignment_list_context(
            request
        )
    )

    page_obj = context["page_obj"]

    if _is_ajax_request(request):
        table_html = render_to_string(
            (
                "backend/"
                "shift_assignment_table_partial.html"
            ),
            context,
            request=request,
        )

        return JsonResponse({
            "success": True,
            "table_html": table_html,
            "total_assignments": (
                context["total_assignments"]
            ),
            "current_page": page_obj.number,
            "total_pages": (
                page_obj.paginator.num_pages
            ),
            "showing": len(page_obj),
            "has_next": (
                page_obj.has_next()
            ),
            "has_previous": (
                page_obj.has_previous()
            ),
            "next_page_number": (
                page_obj.next_page_number()
                if page_obj.has_next()
                else None
            ),
            "previous_page_number": (
                page_obj.previous_page_number()
                if page_obj.has_previous()
                else None
            ),
        })

    return render(
        request,
        "backend/shift_assignment_list.html",
        context,
    )


@login_required
@permission_required_custom(
    "shift_assignment.sync_shift_suggestion_management"
)
def shift_assignment_sync_ajax(request):
    """
    Generate attendance-based temporary Shift suggestions.

    Existing active date-specific ShiftAssignment records always take
    priority over generated suggestions.
    """
    if request.method != "POST":
        return JsonResponse(
            {
                "success": False,
                "message": (
                    "Invalid request method."
                ),
            },
            status=405,
        )

    raw_start_date = request.POST.get(
        "start_date",
        "",
    ).strip()

    raw_end_date = request.POST.get(
        "end_date",
        "",
    ).strip()

    (
        parsed_start_date,
        start_date_error,
    ) = _parse_optional_date(
        raw_start_date,
        "start date",
    )

    if start_date_error:
        return JsonResponse(
            {
                "success": False,
                "message": start_date_error,
            },
            status=400,
        )

    (
        parsed_end_date,
        end_date_error,
    ) = _parse_optional_date(
        raw_end_date,
        "end date",
    )

    if end_date_error:
        return JsonResponse(
            {
                "success": False,
                "message": end_date_error,
            },
            status=400,
        )

    if (
        parsed_start_date
        and parsed_end_date
        and parsed_start_date
        > parsed_end_date
    ):
        return JsonResponse(
            {
                "success": False,
                "message": (
                    "The start date cannot be later "
                    "than the end date."
                ),
            },
            status=400,
        )

    try:
        result = (
            sync_shift_assignment_suggestions(
                start_date=parsed_start_date,
                end_date=parsed_end_date,
            )
            or {}
        )

        return JsonResponse({
            "success": True,
            "created": result.get(
                "created",
                0,
            ),
            "updated": result.get(
                "updated",
                0,
            ),
            "skipped": result.get(
                "skipped",
                0,
            ),
            "eligible_employees": (
                result.get(
                    "eligible_employees",
                    0,
                )
            ),
            "matched_default": result.get(
                "matched_default",
                0,
            ),
            "assignment_exists": (
                result.get(
                    "assignment_exists",
                    0,
                )
            ),
            "insufficient_match": (
                result.get(
                    "insufficient_match",
                    0,
                )
            ),
            "ambiguous_match": result.get(
                "ambiguous_match",
                0,
            ),
            "first_punch_only": result.get(
                "first_punch_only",
                0,
            ),
            "approved_suggestions_skipped": (
                result.get(
                    (
                        "approved_"
                        "suggestions_skipped"
                    ),
                    0,
                )
            ),
            "rejected_suggestions_skipped": (
                result.get(
                    (
                        "rejected_"
                        "suggestions_skipped"
                    ),
                    0,
                )
            ),
            "start_date": result.get(
                "start_date",
            ),
            "end_date": result.get(
                "end_date",
            ),
            "message": result.get(
                "message",
                (
                    "Shift suggestion sync "
                    "completed successfully."
                ),
            ),
        })

    except Exception as error:
        return JsonResponse(
            {
                "success": False,
                "message": (
                    "Shift suggestion sync failed: "
                    f"{error}"
                ),
            },
            status=500,
        )


@login_required
@permission_required_custom(
    "shift_assignment.create_shift_assignment_management"
)
def shift_assignment_create(request):
    """
    Create a temporary one-day Shift override.

    The employee permanent Profile.shift is not changed.
    """
    if request.method == "POST":
        form = ShiftAssignmentForm(
            request.POST,
        )

        if form.is_valid():
            employee = (
                form.cleaned_data[
                    "employee"
                ]
            )

            shift = form.cleaned_data[
                "shift"
            ]

            shift_date = (
                form.cleaned_data[
                    "shift_date"
                ]
            )

            notes = str(
                form.cleaned_data.get(
                    "notes",
                    "",
                )
                or ""
            ).strip()

            is_active = (
                form.cleaned_data.get(
                    "is_active",
                    False,
                )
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
                            "shift_date",
                            (
                                f"{_get_employee_display_name(employee)} "
                                "already has a Shift assignment for "
                                f'{shift_date.strftime("%d %B %Y")}. '
                                "Please edit the existing assignment."
                            ),
                        )

                        messages.error(
                            request,
                            (
                                "A Shift assignment already "
                                "exists for this employee "
                                "and date."
                            ),
                        )
                    else:
                        assignment = form.save(
                            commit=False,
                        )

                        assignment.employee = (
                            employee
                        )

                        assignment.shift = shift

                        assignment.shift_date = (
                            shift_date
                        )

                        assignment.notes = (
                            notes or None
                        )

                        assignment.is_active = (
                            is_active
                        )

                        assignment.assigned_by = (
                            request.user
                        )

                        assignment.save()

                        if assignment.is_active:
                            _mark_pending_suggestions_obsolete(
                                employee=employee,
                                shift_date=shift_date,
                                reason=(
                                    "A manual date-specific "
                                    "Shift assignment was "
                                    "created."
                                ),
                            )

                        messages.success(
                            request,
                            (
                                f"{shift.name} was assigned to "
                                f"{_get_employee_display_name(employee)} "
                                f'for {shift_date.strftime("%d %B %Y")}. '
                                "The permanent/default Shift "
                                "was not changed."
                            ),
                        )

                        return redirect(
                            "shift_assignment_list"
                        )

            except ValidationError as error:
                _apply_validation_error_to_form(
                    form,
                    error,
                )

                messages.error(
                    request,
                    (
                        "The Shift assignment could "
                        "not be created."
                    ),
                )

            except IntegrityError:
                form.add_error(
                    "shift_date",
                    (
                        "This employee already has a "
                        "Shift assignment for this date."
                    ),
                )

                messages.error(
                    request,
                    (
                        "This employee already has a "
                        "Shift assignment for this date."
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
                        "An unexpected error occurred "
                        "while creating the Shift "
                        "assignment."
                    ),
                )

        else:
            _add_form_errors_to_messages(
                request,
                form,
            )

    else:
        initial = {
            "is_active": True,
        }

        employee_id = request.GET.get(
            "employee",
            "",
        ).strip()

        shift_id = request.GET.get(
            "shift",
            "",
        ).strip()

        shift_date = request.GET.get(
            "shift_date",
            "",
        ).strip()

        if employee_id.isdigit():
            initial["employee"] = (
                employee_id
            )

        if shift_id.isdigit():
            initial["shift"] = shift_id

        if shift_date:
            initial["shift_date"] = (
                shift_date
            )

        form = ShiftAssignmentForm(
            initial=initial,
        )

    context = {
        "form": form,
        "page_title": (
            "Create Temporary Shift Assignment"
        ),
        "submit_text": "Assign Shift",
        "is_update": False,
    }

    return render(
        request,
        "backend/shift_assignment_create.html",
        context,
    )


@login_required
@permission_required_custom(
    "shift_assignment.edit_shift_assignment_management"
)
def shift_assignment_update(
    request,
    assignment_id,
):
    """
    Update an existing one-day Shift override.

    Profile.shift remains unchanged.
    """
    assignment = get_object_or_404(
        _get_assignment_queryset(),
        id=assignment_id,
    )

    original_employee_id = (
        assignment.employee_id
    )

    original_shift_id = (
        assignment.shift_id
    )

    original_shift_date = (
        assignment.shift_date
    )

    original_active_status = (
        assignment.is_active
    )

    if request.method == "POST":
        form = ShiftAssignmentForm(
            request.POST,
            instance=assignment,
        )

        if form.is_valid():
            employee = (
                form.cleaned_data[
                    "employee"
                ]
            )

            shift = form.cleaned_data[
                "shift"
            ]

            shift_date = (
                form.cleaned_data[
                    "shift_date"
                ]
            )

            notes = str(
                form.cleaned_data.get(
                    "notes",
                    "",
                )
                or ""
            ).strip()

            is_active = (
                form.cleaned_data.get(
                    "is_active",
                    False,
                )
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
                            "shift_date",
                            (
                                f"{_get_employee_display_name(employee)} "
                                "already has another Shift "
                                "assignment for "
                                f'{shift_date.strftime("%d %B %Y")}.'
                            ),
                        )

                        messages.error(
                            request,
                            (
                                "Another Shift assignment "
                                "already exists for this "
                                "employee and date."
                            ),
                        )
                    else:
                        locked_assignment.employee = (
                            employee
                        )

                        locked_assignment.shift = (
                            shift
                        )

                        locked_assignment.shift_date = (
                            shift_date
                        )

                        locked_assignment.notes = (
                            notes or None
                        )

                        locked_assignment.is_active = (
                            is_active
                        )

                        locked_assignment.assigned_by = (
                            request.user
                        )

                        locked_assignment.save()

                        if locked_assignment.is_active:
                            _mark_pending_suggestions_obsolete(
                                employee=employee,
                                shift_date=shift_date,
                                reason=(
                                    "A date-specific Shift "
                                    "assignment was created "
                                    "or updated manually."
                                ),
                            )

                        changes = []

                        if (
                            original_employee_id
                            != employee.id
                        ):
                            changes.append(
                                "employee"
                            )

                        if (
                            original_shift_id
                            != shift.id
                        ):
                            changes.append(
                                "Shift"
                            )

                        if (
                            original_shift_date
                            != shift_date
                        ):
                            changes.append(
                                "date"
                            )

                        if (
                            original_active_status
                            != is_active
                        ):
                            changes.append(
                                "status"
                            )

                        change_text = (
                            ", ".join(changes)
                            if changes
                            else "assignment details"
                        )

                        messages.success(
                            request,
                            (
                                f"The {change_text} were "
                                "updated for "
                                f"{_get_employee_display_name(employee)}. "
                                "The permanent/default Shift "
                                "was not changed."
                            ),
                        )

                        return redirect(
                            "shift_assignment_list"
                        )

            except ShiftAssignment.DoesNotExist:
                messages.error(
                    request,
                    (
                        "This Shift assignment "
                        "no longer exists."
                    ),
                )

                return redirect(
                    "shift_assignment_list"
                )

            except ValidationError as error:
                _apply_validation_error_to_form(
                    form,
                    error,
                )

                messages.error(
                    request,
                    (
                        "The Shift assignment could "
                        "not be updated."
                    ),
                )

            except IntegrityError:
                form.add_error(
                    "shift_date",
                    (
                        "Another Shift assignment already "
                        "exists for this employee and date."
                    ),
                )

                messages.error(
                    request,
                    (
                        "Another Shift assignment already "
                        "exists for this employee and date."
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
                        "An unexpected error occurred "
                        "while updating the Shift "
                        "assignment."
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
        "form": form,
        "assignment": assignment,
        "page_title": (
            "Update Temporary Shift Assignment"
        ),
        "submit_text": "Update Assignment",
        "is_update": True,
        "employee_default_shift": (
            _get_default_shift_display(
                assignment.employee
            )
        ),
        "effective_shift": (
            _get_effective_shift(
                assignment.employee,
                assignment.shift_date,
            )
        ),
    }

    return render(
        request,
        "backend/shift_assignment_update.html",
        context,
    )


@login_required
@permission_required_custom(
    "shift_assignment.delete_shift_assignment_management"
)
def shift_assignment_delete(
    request,
    assignment_id,
):
    assignment = get_object_or_404(
        _get_assignment_queryset(),
        id=assignment_id,
    )

    if request.method != "POST":
        messages.error(
            request,
            "Invalid request method.",
        )

        return redirect(
            "shift_assignment_list"
        )

    employee_name = (
        _get_employee_display_name(
            assignment.employee
        )
    )

    shift_name = assignment.shift.name
    shift_date = assignment.shift_date

    try:
        with transaction.atomic():
            assignment.delete()

        messages.success(
            request,
            (
                f"{shift_name} assignment for "
                f"{employee_name} on "
                f'{shift_date.strftime("%d %B %Y")} '
                "was deleted successfully. "
                "The employee default Shift will now "
                "apply unless another one-day assignment "
                "is created."
            ),
        )

    except Exception as error:
        messages.error(
            request,
            (
                "Failed to delete the Shift "
                f"assignment: {error}"
            ),
        )

    return redirect(
        "shift_assignment_list"
    )


def _build_suggestion_list_context(
    request,
):
    search = request.GET.get(
        "search",
        "",
    ).strip()

    status = request.GET.get(
        "status",
        (
            ShiftAssignmentSuggestion
            .STATUS_PENDING
        ),
    ).strip()

    page_number = request.GET.get(
        "page",
        1,
    )

    all_suggestions = (
        _get_suggestion_queryset()
        .all()
        .order_by(
            "-shift_date",
            "employee__enrollid",
        )
    )

    suggestions = all_suggestions

    valid_statuses = {
        value
        for value, _label
        in (
            ShiftAssignmentSuggestion
            .STATUS_CHOICES
        )
    }

    if status in valid_statuses:
        suggestions = suggestions.filter(
            status=status,
        )

    elif status:
        status = ""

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
                employee__device_id__icontains=search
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

    total_suggestions = (
        suggestions.count()
    )

    pending_count = (
        all_suggestions
        .filter(
            status=(
                ShiftAssignmentSuggestion
                .STATUS_PENDING
            ),
        )
        .count()
    )

    approved_count = (
        all_suggestions
        .filter(
            status=(
                ShiftAssignmentSuggestion
                .STATUS_APPROVED
            ),
        )
        .count()
    )

    rejected_count = (
        all_suggestions
        .filter(
            status=(
                ShiftAssignmentSuggestion
                .STATUS_REJECTED
            ),
        )
        .count()
    )

    obsolete_count = (
        all_suggestions
        .filter(
            status=(
                ShiftAssignmentSuggestion
                .STATUS_OBSOLETE
            ),
        )
        .count()
    )

    conflict_count = (
        all_suggestions
        .filter(
            has_conflict=True,
        )
        .count()
    )

    paginator = Paginator(
        suggestions,
        10,
    )

    page_obj = paginator.get_page(
        page_number
    )

    employee_names = (
        AttendanceUserMap.objects
        .select_related(
            "user",
        )
        .filter(
            user__isnull=False,
        )
        .order_by(
            "machine_name",
            "enrollid",
        )
        .values_list(
            "machine_name",
            flat=True,
        )
    )

    shift_names = (
        Shift.objects
        .filter(
            is_active=True,
        )
        .order_by(
            "name",
            "category",
        )
        .values_list(
            "name",
            flat=True,
        )
    )

    return {
        "page_obj": page_obj,
        "search": search,
        "status": status,
        "total_suggestions": (
            total_suggestions
        ),
        "pending_count": pending_count,
        "approved_count": approved_count,
        "rejected_count": rejected_count,
        "obsolete_count": obsolete_count,
        "conflict_count": conflict_count,
        "employee_names": employee_names,
        "shift_names": shift_names,
        "status_choices": (
            ShiftAssignmentSuggestion
            .STATUS_CHOICES
        ),
    }


@login_required
@permission_required_custom(
    "shift_assignment.view_shift_suggestion_management"
)
def shift_suggestion_list(request):
    context = (
        _build_suggestion_list_context(
            request
        )
    )

    page_obj = context["page_obj"]

    if _is_ajax_request(request):
        table_html = render_to_string(
            (
                "backend/"
                "shift_suggestion_table_partial.html"
            ),
            context,
            request=request,
        )

        return JsonResponse({
            "success": True,
            "table_html": table_html,
            "total_suggestions": (
                context["total_suggestions"]
            ),
            "current_page": page_obj.number,
            "total_pages": (
                page_obj.paginator.num_pages
            ),
            "showing": len(page_obj),
            "pending_count": (
                context["pending_count"]
            ),
            "approved_count": (
                context["approved_count"]
            ),
            "rejected_count": (
                context["rejected_count"]
            ),
            "obsolete_count": (
                context["obsolete_count"]
            ),
            "conflict_count": (
                context["conflict_count"]
            ),
            "has_next": (
                page_obj.has_next()
            ),
            "has_previous": (
                page_obj.has_previous()
            ),
            "next_page_number": (
                page_obj.next_page_number()
                if page_obj.has_next()
                else None
            ),
            "previous_page_number": (
                page_obj.previous_page_number()
                if page_obj.has_previous()
                else None
            ),
        })

    return render(
        request,
        "backend/shift_suggestion_list.html",
        context,
    )


@login_required
@permission_required_custom(
    "shift_assignment.edit_shift_suggestion_management"
)
def shift_suggestion_update(
    request,
    suggestion_id,
):
    suggestion = get_object_or_404(
        _get_suggestion_queryset(),
        id=suggestion_id,
    )

    if request.method == "POST":
        previous_status = (
            suggestion.status
        )

        form = ShiftSuggestionUpdateForm(
            request.POST,
            instance=suggestion,
        )

        if form.is_valid():
            try:
                with transaction.atomic():
                    locked_suggestion = (
                        ShiftAssignmentSuggestion
                        .objects
                        .select_for_update()
                        .select_related(
                            "employee",
                            "shift",
                        )
                        .get(
                            id=suggestion.id,
                        )
                    )

                    requested_status = (
                        form.cleaned_data.get(
                            "status",
                            (
                                locked_suggestion
                                .status
                            ),
                        )
                    )

                    existing_assignment = (
                        ShiftAssignment.objects
                        .filter(
                            employee=(
                                locked_suggestion
                                .employee
                            ),
                            shift_date=(
                                locked_suggestion
                                .shift_date
                            ),
                            is_active=True,
                        )
                        .first()
                    )

                    if (
                        existing_assignment
                        and requested_status
                        == (
                            ShiftAssignmentSuggestion
                            .STATUS_PENDING
                        )
                    ):
                        form.add_error(
                            "status",
                            (
                                "This suggestion cannot "
                                "be changed to Pending "
                                "because an active Shift "
                                "assignment already exists "
                                "for this employee and date."
                            ),
                        )

                        raise ValidationError(
                            (
                                "An active Shift "
                                "assignment already exists."
                            )
                        )

                    obj = form.save(
                        commit=False,
                    )

                    if obj.status in [
                        (
                            ShiftAssignmentSuggestion
                            .STATUS_APPROVED
                        ),
                        (
                            ShiftAssignmentSuggestion
                            .STATUS_REJECTED
                        ),
                    ]:
                        obj.reviewed_by = (
                            request.user
                        )

                        obj.reviewed_at = (
                            timezone.now()
                        )

                    elif obj.status in [
                        (
                            ShiftAssignmentSuggestion
                            .STATUS_PENDING
                        ),
                        (
                            ShiftAssignmentSuggestion
                            .STATUS_OBSOLETE
                        ),
                    ]:
                        obj.reviewed_by = None
                        obj.reviewed_at = None

                    if (
                        obj.status
                        == (
                            ShiftAssignmentSuggestion
                            .STATUS_OBSOLETE
                        )
                    ):
                        obj.has_conflict = (
                            bool(
                                existing_assignment
                            )
                        )

                        if not obj.conflict_reason:
                            obj.conflict_reason = (
                                "This suggestion is "
                                "no longer applicable."
                            )

                    elif (
                        previous_status
                        == (
                            ShiftAssignmentSuggestion
                            .STATUS_OBSOLETE
                        )
                        and obj.status
                        == (
                            ShiftAssignmentSuggestion
                            .STATUS_PENDING
                        )
                    ):
                        obj.has_conflict = False
                        obj.conflict_reason = None

                    obj.save()

                messages.success(
                    request,
                    (
                        "Shift suggestion updated "
                        "successfully."
                    ),
                )

                return redirect(
                    "shift_suggestion_list"
                )

            except ValidationError as error:
                if not form.non_field_errors():
                    _apply_validation_error_to_form(
                        form,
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
        "backend/shift_suggestion_update.html",
        {
            "form": form,
            "suggestion": suggestion,
            "default_shift": (
                _get_default_shift_display(
                    suggestion.employee
                )
            ),
            "effective_shift": (
                _get_effective_shift(
                    suggestion.employee,
                    suggestion.shift_date,
                )
            ),
        },
    )


@login_required
@permission_required_custom(
    "shift_assignment.approve_shift_suggestion_management"
)
def shift_suggestion_approve(
    request,
    suggestion_id,
):
    suggestion = get_object_or_404(
        _get_suggestion_queryset(),
        id=suggestion_id,
    )

    if request.method != "POST":
        messages.error(
            request,
            "Invalid request method.",
        )

        return redirect(
            "shift_suggestion_list"
        )

    if (
        suggestion.status
        == (
            ShiftAssignmentSuggestion
            .STATUS_APPROVED
        )
    ):
        messages.info(
            request,
            (
                "This suggestion is already "
                "approved."
            ),
        )

        return redirect(
            "shift_suggestion_list"
        )

    if (
        suggestion.status
        == (
            ShiftAssignmentSuggestion
            .STATUS_REJECTED
        )
    ):
        messages.error(
            request,
            (
                "A rejected suggestion cannot "
                "be approved."
            ),
        )

        return redirect(
            "shift_suggestion_list"
        )

    if (
        suggestion.status
        == (
            ShiftAssignmentSuggestion
            .STATUS_OBSOLETE
        )
    ):
        messages.error(
            request,
            (
                "An obsolete suggestion cannot "
                "be approved. Check the existing "
                "Shift assignment for this employee "
                "and date."
            ),
        )

        return redirect(
            "shift_suggestion_list"
        )

    if not suggestion.shift.is_active:
        messages.error(
            request,
            (
                "The suggested Shift is inactive "
                "and cannot be assigned."
            ),
        )

        return redirect(
            "shift_suggestion_list"
        )

    try:
        with transaction.atomic():
            locked_suggestion = (
                ShiftAssignmentSuggestion.objects
                .select_for_update()
                .select_related(
                    "employee",
                    "employee__user",
                    "employee__user__profile",
                    (
                        "employee__user__"
                        "profile__shift"
                    ),
                    "shift",
                )
                .get(
                    id=suggestion.id,
                )
            )

            if (
                locked_suggestion.status
                != (
                    ShiftAssignmentSuggestion
                    .STATUS_PENDING
                )
            ):
                messages.error(
                    request,
                    (
                        "Only a pending suggestion "
                        "can be approved."
                    ),
                )

                return redirect(
                    "shift_suggestion_list"
                )

            if not locked_suggestion.shift.is_active:
                messages.error(
                    request,
                    (
                        "The suggested Shift became "
                        "inactive and cannot be assigned."
                    ),
                )

                return redirect(
                    "shift_suggestion_list"
                )

            existing_assignment = (
                ShiftAssignment.objects
                .select_for_update()
                .filter(
                    employee=(
                        locked_suggestion.employee
                    ),
                    shift_date=(
                        locked_suggestion.shift_date
                    ),
                )
                .select_related(
                    "shift",
                )
                .first()
            )

            if existing_assignment:
                locked_suggestion.status = (
                    ShiftAssignmentSuggestion
                    .STATUS_OBSOLETE
                )

                locked_suggestion.has_conflict = (
                    True
                )

                locked_suggestion.conflict_reason = (
                    "This employee already has "
                    f"{existing_assignment.shift.name} "
                    "assigned for this date."
                )

                locked_suggestion.reviewed_by = (
                    None
                )

                locked_suggestion.reviewed_at = (
                    None
                )

                locked_suggestion.save(
                    update_fields=[
                        "status",
                        "has_conflict",
                        "conflict_reason",
                        "reviewed_by",
                        "reviewed_at",
                        "updated_at",
                    ]
                )

                messages.error(
                    request,
                    (
                        "This employee already has "
                        "a one-day Shift assignment "
                        "for this date. The suggestion "
                        "was marked obsolete."
                    ),
                )

                return redirect(
                    "shift_suggestion_list"
                )

            default_shift = (
                _get_default_shift(
                    locked_suggestion.employee
                )
            )

            assignment_note_parts = [
                (
                    "Created from an approved "
                    "Shift suggestion."
                ),
            ]

            if default_shift:
                assignment_note_parts.append(
                    (
                        "Permanent/default Shift: "
                        f"{default_shift.name}."
                    )
                )

            assignment_note_parts.append(
                (
                    "Suggested one-day Shift: "
                    f"{locked_suggestion.shift.name}."
                )
            )

            if (
                locked_suggestion
                .detection_note
            ):
                assignment_note_parts.append(
                    locked_suggestion
                    .detection_note
                    .strip()
                )

            assignment_notes = " ".join(
                assignment_note_parts
            )

            assignment = ShiftAssignment(
                employee=(
                    locked_suggestion.employee
                ),
                shift=(
                    locked_suggestion.shift
                ),
                shift_date=(
                    locked_suggestion.shift_date
                ),
                notes=assignment_notes,
                assigned_by=request.user,
                is_active=True,
            )

            assignment.full_clean()
            assignment.save()

            locked_suggestion.status = (
                ShiftAssignmentSuggestion
                .STATUS_APPROVED
            )

            locked_suggestion.reviewed_by = (
                request.user
            )

            locked_suggestion.reviewed_at = (
                timezone.now()
            )

            locked_suggestion.has_conflict = (
                False
            )

            locked_suggestion.conflict_reason = (
                None
            )

            locked_suggestion.save(
                update_fields=[
                    "status",
                    "reviewed_by",
                    "reviewed_at",
                    "has_conflict",
                    "conflict_reason",
                    "updated_at",
                ]
            )

            _mark_pending_suggestions_obsolete(
                employee=(
                    locked_suggestion.employee
                ),
                shift_date=(
                    locked_suggestion.shift_date
                ),
                reason=(
                    "Another Shift suggestion "
                    "for this employee and date "
                    "was approved."
                ),
                exclude_suggestion_id=(
                    locked_suggestion.id
                ),
            )

        messages.success(
            request,
            (
                f"{locked_suggestion.shift.name} "
                "was approved for "
                f"{_get_employee_display_name(locked_suggestion.employee)} "
                "on "
                f'{locked_suggestion.shift_date.strftime("%d %B %Y")}. '
                "A one-day Shift assignment was "
                "created. The permanent/default "
                "Shift was not changed."
            ),
        )

    except IntegrityError:
        ShiftAssignmentSuggestion.objects.filter(
            id=suggestion.id,
        ).update(
            status=(
                ShiftAssignmentSuggestion
                .STATUS_OBSOLETE
            ),
            has_conflict=True,
            conflict_reason=(
                "A Shift assignment already exists "
                "for this employee and date."
            ),
            reviewed_by=None,
            reviewed_at=None,
            updated_at=timezone.now(),
        )

        messages.error(
            request,
            (
                "This employee already has a "
                "Shift assignment for this date. "
                "The suggestion was marked obsolete."
            ),
        )

    except ValidationError as error:
        messages.error(
            request,
            (
                "The Shift suggestion could not "
                f"be approved: {error}"
            ),
        )

    except Exception as error:
        messages.error(
            request,
            (
                "Failed to approve the suggestion: "
                f"{error}"
            ),
        )

    return redirect(
        "shift_suggestion_list"
    )


@login_required
@permission_required_custom(
    "shift_assignment.reject_shift_suggestion_management"
)
def shift_suggestion_reject(
    request,
    suggestion_id,
):
    suggestion = get_object_or_404(
        _get_suggestion_queryset(),
        id=suggestion_id,
    )

    if request.method != "POST":
        messages.error(
            request,
            "Invalid request method.",
        )

        return redirect(
            "shift_suggestion_list"
        )

    if (
        suggestion.status
        == (
            ShiftAssignmentSuggestion
            .STATUS_APPROVED
        )
    ):
        messages.error(
            request,
            (
                "An approved suggestion cannot "
                "be rejected."
            ),
        )

        return redirect(
            "shift_suggestion_list"
        )

    if (
        suggestion.status
        == (
            ShiftAssignmentSuggestion
            .STATUS_OBSOLETE
        )
    ):
        messages.error(
            request,
            (
                "An obsolete suggestion cannot "
                "be rejected."
            ),
        )

        return redirect(
            "shift_suggestion_list"
        )

    if (
        suggestion.status
        == (
            ShiftAssignmentSuggestion
            .STATUS_REJECTED
        )
    ):
        messages.info(
            request,
            (
                "This suggestion is already "
                "rejected."
            ),
        )

        return redirect(
            "shift_suggestion_list"
        )

    try:
        with transaction.atomic():
            locked_suggestion = (
                ShiftAssignmentSuggestion.objects
                .select_for_update()
                .get(
                    id=suggestion.id,
                )
            )

            if (
                locked_suggestion.status
                != (
                    ShiftAssignmentSuggestion
                    .STATUS_PENDING
                )
            ):
                messages.error(
                    request,
                    (
                        "Only a pending suggestion "
                        "can be rejected."
                    ),
                )

                return redirect(
                    "shift_suggestion_list"
                )

            locked_suggestion.status = (
                ShiftAssignmentSuggestion
                .STATUS_REJECTED
            )

            locked_suggestion.reviewed_by = (
                request.user
            )

            locked_suggestion.reviewed_at = (
                timezone.now()
            )

            locked_suggestion.has_conflict = (
                False
            )

            locked_suggestion.conflict_reason = (
                None
            )

            locked_suggestion.save(
                update_fields=[
                    "status",
                    "reviewed_by",
                    "reviewed_at",
                    "has_conflict",
                    "conflict_reason",
                    "updated_at",
                ]
            )

        messages.success(
            request,
            (
                "Shift suggestion rejected "
                "successfully."
            ),
        )

    except Exception as error:
        messages.error(
            request,
            (
                "Failed to reject the Shift "
                f"suggestion: {error}"
            ),
        )

    return redirect(
        "shift_suggestion_list"
    )


@login_required
@permission_required_custom(
    "shift_assignment.delete_shift_suggestion_management"
)
def shift_suggestion_delete(
    request,
    suggestion_id,
):
    suggestion = get_object_or_404(
        _get_suggestion_queryset(),
        id=suggestion_id,
    )

    if request.method != "POST":
        messages.error(
            request,
            "Invalid request method.",
        )

        return redirect(
            "shift_suggestion_list"
        )

    try:
        suggestion.delete()

        messages.success(
            request,
            (
                "Shift suggestion deleted "
                "successfully."
            ),
        )

    except Exception as error:
        messages.error(
            request,
            (
                "Failed to delete the Shift "
                f"suggestion: {error}"
            ),
        )

    return redirect(
        "shift_suggestion_list"
    )