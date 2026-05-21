from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.http import HttpResponseForbidden
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone

from attendance.decorators import permission_required_custom

from .forms import (
    EmployeeSalaryForm,
    SalaryGenerateForm,
    SalaryAdjustmentForm,
    SalarySuggestionOverrideForm,
    SalaryFinalSalaryForm,
)
from .models import (
    EmployeeSalary,
    MonthlySalarySheet,
    SalaryAdjustment,
)
from .services import (
    generate_salary_for_month,
    recalculate_salary_sheet,
    format_minutes,
)


# =========================
# Helpers
# =========================

def is_super_admin_user(user):
    return user.is_authenticated and (
        user.is_superuser or user.groups.filter(name='Super Admin').exists()
    )


def can_edit_salary_sheet(user, sheet):
    if sheet.status == 'approved' and not is_super_admin_user(user):
        return False

    return (
        user.is_superuser
        or user.groups.filter(name='Super Admin').exists()
        or user.has_perm('salary_management.edit_salary')
    )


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
        return month_names.get(int(month), '')
    except (TypeError, ValueError):
        return ''


def apply_salary_filters(request):
    search = request.GET.get('search', '').strip()
    year = request.GET.get('year', '').strip()
    month = request.GET.get('month', '').strip()
    status = request.GET.get('status', '').strip()

    today = timezone.localdate()

    try:
        selected_year = int(year) if year else today.year
    except ValueError:
        selected_year = today.year

    try:
        selected_month = int(month) if month else today.month
    except ValueError:
        selected_month = today.month

    if selected_month < 1 or selected_month > 12:
        selected_month = today.month

    sheets = (
        MonthlySalarySheet.objects
        .select_related(
            'employee',
            'employee__profile',
            'employee__attendance_map',
            'generated_by',
            'approved_by',
            'unlocked_by',
            'admin_override_updated_by',
            'manual_final_salary_updated_by',
        )
        .prefetch_related('adjustments')
        .filter(year=selected_year, month=selected_month)
        .order_by('employee__first_name', 'employee__username')
    )

    if search:
        sheets = sheets.filter(
            Q(employee__username__icontains=search) |
            Q(employee__first_name__icontains=search) |
            Q(employee__last_name__icontains=search) |
            Q(employee__email__icontains=search) |
            Q(employee__attendance_map__machine_name__icontains=search) |
            Q(employee__attendance_map__enrollid__icontains=search)
        )

    if status:
        sheets = sheets.filter(status=status)

    return sheets, {
        'search': search,
        'year': selected_year,
        'month': selected_month,
        'status': status,
    }


def salary_summary(sheets):
    total_base = sheets.aggregate(total=Sum('base_salary'))['total'] or Decimal('0.00')
    total_final = sheets.aggregate(total=Sum('final_salary'))['total'] or Decimal('0.00')
    total_deduction = sheets.aggregate(total=Sum('total_deduction'))['total'] or Decimal('0.00')
    total_bonus = sheets.aggregate(total=Sum('bonus_amount'))['total'] or Decimal('0.00')

    return {
        'total_sheets': sheets.count(),
        'approved_count': sheets.filter(status='approved').count(),
        'draft_count': sheets.filter(status='draft').count(),
        'total_base_salary': total_base,
        'total_final_salary': total_final,
        'total_deduction': total_deduction,
        'total_bonus': total_bonus,
    }


def get_employee_display_name(user):
    return user.get_full_name() or user.first_name or user.username


def get_employee_factory_display(user):
    profile = getattr(user, 'profile', None)

    if not profile:
        return '-'

    factory_category = getattr(profile, 'factory_category', None)
    factory_no = getattr(profile, 'factory_no', None)

    if not factory_category:
        return '-'

    try:
        factory_name = profile.get_factory_category_display()
    except Exception:
        factory_name = str(factory_category).replace('_', ' ').title()

    if factory_no:
        return f'{factory_name} {factory_no}'

    return factory_name


def get_employee_enrollid(user):
    attendance_map = getattr(user, 'attendance_map', None)

    if attendance_map:
        return attendance_map.enrollid

    return '-'


def add_form_errors_to_messages(request, form):
    for field, errors in form.errors.items():
        field_name = field.replace('_', ' ').title()

        for error in errors:
            if field == '__all__':
                messages.error(request, str(error))
            else:
                messages.error(request, f'{field_name}: {error}')


# =========================
# Salary Sheet List
# =========================

@login_required
@permission_required_custom('salary_management.view_salary_management')
def salary_list(request):
    sheets, filters = apply_salary_filters(request)
    summary = salary_summary(sheets)

    paginator = Paginator(sheets, 15)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    today_year = timezone.localdate().year
    year_options = list(range(today_year - 5, today_year + 2))

    month_options = [
        {
            'value': index,
            'label': get_salary_month_name(index)
        }
        for index in range(1, 13)
    ]

    return render(request, 'backend/salary/salary_list.html', {
        'page_obj': page_obj,
        'search': filters['search'],
        'selected_year': filters['year'],
        'selected_month': filters['month'],
        'selected_status': filters['status'],
        'month_name': get_salary_month_name(filters['month']),
        'year_options': year_options,
        'month_options': month_options,
        'status_choices': MonthlySalarySheet.STATUS_CHOICES,
        **summary,
    })


# =========================
# Generate Salary
# =========================

@login_required
@permission_required_custom('salary_management.create_salary')
def salary_generate(request):
    today = timezone.localdate()

    if request.method == 'POST':
        form = SalaryGenerateForm(request.POST)

        if form.is_valid():
            year = form.cleaned_data['year']
            month = int(form.cleaned_data['month'])
            employee = form.cleaned_data.get('employee')

            result = generate_salary_for_month(
                year=year,
                month=month,
                generated_by=request.user,
                employee=employee,
            )

            messages.success(
                request,
                (
                    f"Salary generation complete. "
                    f"Created: {result['created']}, "
                    f"Updated: {result['updated']}, "
                    f"Approved skipped: {result['approved_skipped']}."
                )
            )

            salary_url = reverse('salary_list')
            return redirect(f'{salary_url}?year={year}&month={month}')

        messages.error(request, 'Please fix the errors below.')
    else:
        form = SalaryGenerateForm(initial={
            'year': today.year,
            'month': today.month,
        })

    return render(request, 'backend/salary/salary_generate.html', {
        'form': form,
    })


# =========================
# Salary Detail
# =========================

@login_required
@permission_required_custom('salary_management.view_salary_management')
def salary_detail(request, salary_id):
    sheet = get_object_or_404(
        MonthlySalarySheet.objects
        .select_related(
            'employee',
            'employee__profile',
            'employee__attendance_map',
            'generated_by',
            'approved_by',
            'unlocked_by',
            'admin_override_updated_by',
            'manual_final_salary_updated_by',
        )
        .prefetch_related('adjustments', 'adjustments__created_by'),
        id=salary_id
    )

    adjustment_form = SalaryAdjustmentForm()
    suggestion_override_form = SalarySuggestionOverrideForm(
        instance=sheet,
        salary_sheet=sheet
    )
    final_salary_form = SalaryFinalSalaryForm(instance=sheet)

    deduction_adjustments = sheet.adjustments.filter(adjustment_type='deduction')
    bonus_adjustments = sheet.adjustments.filter(adjustment_type='bonus')

    return render(request, 'backend/salary/salary_detail.html', {
        'sheet': sheet,
        'employee_name': get_employee_display_name(sheet.employee),
        'employee_enrollid': get_employee_enrollid(sheet.employee),
        'employee_factory': get_employee_factory_display(sheet.employee),
        'month_name': get_salary_month_name(sheet.month),

        'adjustment_form': adjustment_form,
        'suggestion_override_form': suggestion_override_form,
        'final_salary_form': final_salary_form,

        'deduction_adjustments': deduction_adjustments,
        'bonus_adjustments': bonus_adjustments,

        'worked_time': format_minutes(sheet.worked_minutes),
        'expected_time': format_minutes(sheet.expected_work_minutes),
        'less_work_time': format_minutes(sheet.less_work_minutes),
        'suggested_less_work_time': format_minutes(sheet.suggested_less_work_minutes),

        'can_edit_sheet': can_edit_salary_sheet(request.user, sheet),
        'is_super_admin': is_super_admin_user(request.user),
    })


# =========================
# Suggestion Override
# =========================

@login_required
@permission_required_custom('salary_management.edit_salary')
def salary_update_suggestion_override(request, salary_id):
    sheet = get_object_or_404(MonthlySalarySheet, id=salary_id)

    if request.method != 'POST':
        return redirect('salary_detail', salary_id=sheet.id)

    if sheet.status == 'approved' and not is_super_admin_user(request.user):
        messages.error(request, 'Approved salary cannot be changed. Super Admin must unlock it first.')
        return redirect('salary_detail', salary_id=sheet.id)

    form = SalarySuggestionOverrideForm(
        request.POST,
        instance=sheet,
        salary_sheet=sheet
    )

    if form.is_valid():
        updated_sheet = form.save(commit=False)

        has_override = (
            (updated_sheet.admin_absent_deduct_days or 0) > 0
            or (updated_sheet.admin_leave_deduct_days or 0) > 0
            or (updated_sheet.admin_less_work_deduction or 0) > 0
        )

        if has_override:
            updated_sheet.admin_override_updated_by = request.user
            updated_sheet.admin_override_updated_at = timezone.now()
        else:
            updated_sheet.admin_override_reason = ''
            updated_sheet.admin_override_updated_by = None
            updated_sheet.admin_override_updated_at = None

        updated_sheet.save()
        recalculate_salary_sheet(updated_sheet)

        messages.success(request, 'Salary suggestion override saved successfully.')
    else:
        add_form_errors_to_messages(request, form)

    return redirect('salary_detail', salary_id=sheet.id)


# =========================
# Manual Final Salary
# =========================

@login_required
@permission_required_custom('salary_management.edit_salary')
def salary_update_final_salary(request, salary_id):
    sheet = get_object_or_404(MonthlySalarySheet, id=salary_id)

    if request.method != 'POST':
        return redirect('salary_detail', salary_id=sheet.id)

    if sheet.status == 'approved' and not is_super_admin_user(request.user):
        messages.error(request, 'Approved salary cannot be changed. Super Admin must unlock it first.')
        return redirect('salary_detail', salary_id=sheet.id)

    form = SalaryFinalSalaryForm(request.POST, instance=sheet)

    if form.is_valid():
        updated_sheet = form.save(commit=False)

        if updated_sheet.manual_final_salary is not None:
            updated_sheet.manual_final_salary_updated_by = request.user
            updated_sheet.manual_final_salary_updated_at = timezone.now()
            messages.success(request, 'Manual final salary saved successfully.')
        else:
            updated_sheet.manual_final_salary_reason = ''
            updated_sheet.manual_final_salary_updated_by = None
            updated_sheet.manual_final_salary_updated_at = None
            messages.success(request, 'Manual final salary cleared. Calculated final salary will be used.')

        updated_sheet.save()
        recalculate_salary_sheet(updated_sheet)
    else:
        add_form_errors_to_messages(request, form)

    return redirect('salary_detail', salary_id=sheet.id)


# =========================
# Extra Adjustment
# =========================

@login_required
@permission_required_custom('salary_management.edit_salary')
def salary_update_adjustment(request, salary_id):
    sheet = get_object_or_404(MonthlySalarySheet, id=salary_id)

    if request.method != 'POST':
        return redirect('salary_detail', salary_id=sheet.id)

    if sheet.status == 'approved' and not is_super_admin_user(request.user):
        messages.error(request, 'Approved salary cannot be changed. Super Admin must unlock it first.')
        return redirect('salary_detail', salary_id=sheet.id)

    form = SalaryAdjustmentForm(request.POST)

    if form.is_valid():
        adjustment = form.save(commit=False)
        adjustment.salary_sheet = sheet
        adjustment.created_by = request.user
        adjustment.save()

        recalculate_salary_sheet(sheet)

        if adjustment.adjustment_type == 'deduction':
            messages.success(request, 'Extra deduction added successfully with reason.')
        else:
            messages.success(request, 'Bonus added successfully with reason.')
    else:
        add_form_errors_to_messages(request, form)

    return redirect('salary_detail', salary_id=sheet.id)


@login_required
@permission_required_custom('salary_management.edit_salary')
def salary_delete_adjustment(request, salary_id, adjustment_id):
    sheet = get_object_or_404(MonthlySalarySheet, id=salary_id)

    if request.method != 'POST':
        return redirect('salary_detail', salary_id=sheet.id)

    if sheet.status == 'approved' and not is_super_admin_user(request.user):
        messages.error(request, 'Approved salary adjustment cannot be deleted. Super Admin must unlock it first.')
        return redirect('salary_detail', salary_id=sheet.id)

    adjustment = get_object_or_404(
        SalaryAdjustment,
        id=adjustment_id,
        salary_sheet=sheet
    )

    adjustment_type = adjustment.get_adjustment_type_display()
    adjustment_amount = adjustment.amount

    adjustment.delete()
    recalculate_salary_sheet(sheet)

    messages.success(
        request,
        f'{adjustment_type} {adjustment_amount} removed successfully. Salary recalculated.'
    )

    return redirect('salary_detail', salary_id=sheet.id)


# =========================
# Salary Approval / Unlock
# =========================

@login_required
@permission_required_custom('salary_management.approve_salary')
def salary_approve(request, salary_id):
    sheet = get_object_or_404(MonthlySalarySheet, id=salary_id)

    if request.method != 'POST':
        return redirect('salary_detail', salary_id=sheet.id)

    if sheet.status == 'approved':
        messages.warning(request, 'Salary already approved.')
        return redirect('salary_detail', salary_id=sheet.id)

    recalculate_salary_sheet(sheet)

    sheet.status = 'approved'
    sheet.approved_by = request.user
    sheet.approved_at = timezone.now()
    sheet.unlocked_by = None
    sheet.unlocked_at = None
    sheet.unlock_reason = ''
    sheet.save(update_fields=[
        'status',
        'approved_by',
        'approved_at',
        'unlocked_by',
        'unlocked_at',
        'unlock_reason',
        'updated_at',
    ])

    messages.success(request, f'Salary approved for {get_employee_display_name(sheet.employee)}.')

    return redirect('salary_detail', salary_id=sheet.id)


@login_required
def salary_unlock(request, salary_id):
    sheet = get_object_or_404(MonthlySalarySheet, id=salary_id)

    if request.method != 'POST':
        return redirect('salary_detail', salary_id=sheet.id)

    if not is_super_admin_user(request.user):
        return HttpResponseForbidden('Only Super Admin can unlock approved salary.')

    if sheet.status != 'approved':
        messages.warning(request, 'This salary is already unlocked.')
        return redirect('salary_detail', salary_id=sheet.id)

    unlock_reason = request.POST.get('unlock_reason', '').strip()

    if not unlock_reason:
        messages.error(request, 'Unlock reason is required.')
        return redirect('salary_detail', salary_id=sheet.id)

    sheet.status = 'draft'
    sheet.approved_by = None
    sheet.approved_at = None
    sheet.unlocked_by = request.user
    sheet.unlocked_at = timezone.now()
    sheet.unlock_reason = unlock_reason
    sheet.save(update_fields=[
        'status',
        'approved_by',
        'approved_at',
        'unlocked_by',
        'unlocked_at',
        'unlock_reason',
        'updated_at',
    ])

    messages.success(
        request,
        'Salary unlocked successfully. You can now edit overrides, adjustments, or regenerate salary.'
    )

    return redirect('salary_detail', salary_id=sheet.id)


# =========================
# Employee Salary Setup List
# =========================

@login_required
@permission_required_custom('salary_management.view_salary_management')
def employee_salary_list(request):
    search = request.GET.get('search', '').strip()

    salaries = (
        EmployeeSalary.objects
        .select_related(
            'employee',
            'employee__profile',
            'employee__attendance_map',
            'created_by',
            'updated_by',
        )
        .order_by('employee__first_name', 'employee__username')
    )

    if search:
        salaries = salaries.filter(
            Q(employee__username__icontains=search) |
            Q(employee__first_name__icontains=search) |
            Q(employee__last_name__icontains=search) |
            Q(employee__email__icontains=search) |
            Q(employee__attendance_map__machine_name__icontains=search) |
            Q(employee__attendance_map__enrollid__icontains=search)
        )

    paginator = Paginator(salaries, 15)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    return render(request, 'backend/salary/employee_salary_list.html', {
        'page_obj': page_obj,
        'search': search,
        'total_salaries': salaries.count(),
    })


# =========================
# Employee Salary Create
# =========================

@login_required
@permission_required_custom('salary_management.create_salary')
def employee_salary_create(request):
    if request.method == 'POST':
        form = EmployeeSalaryForm(request.POST)

        if form.is_valid():
            salary = form.save(commit=False)
            salary.created_by = request.user
            salary.updated_by = request.user
            salary.save()

            messages.success(request, 'Employee salary setup created successfully.')
            return redirect('employee_salary_list')

        messages.error(request, 'Please fix the errors below.')
    else:
        form = EmployeeSalaryForm()

    return render(request, 'backend/salary/employee_salary_form.html', {
        'form': form,
        'page_title': 'Create Employee Salary',
        'submit_text': 'Create Salary',
    })


# =========================
# Employee Salary Update
# =========================

@login_required
@permission_required_custom('salary_management.edit_salary')
def employee_salary_update(request, pk):
    salary = get_object_or_404(EmployeeSalary, pk=pk)

    if request.method == 'POST':
        form = EmployeeSalaryForm(request.POST, instance=salary)

        if form.is_valid():
            salary_obj = form.save(commit=False)
            salary_obj.updated_by = request.user
            salary_obj.save()

            messages.success(request, 'Employee salary setup updated successfully.')
            return redirect('employee_salary_list')

        messages.error(request, 'Please fix the errors below.')
    else:
        form = EmployeeSalaryForm(instance=salary)

    return render(request, 'backend/salary/employee_salary_form.html', {
        'form': form,
        'salary': salary,
        'page_title': 'Update Employee Salary',
        'submit_text': 'Update Salary',
    })