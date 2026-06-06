from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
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
    EmployeeWalletTransactionForm,
    CompanyWalletTransactionForm,
    SalaryDeleteForm,
)
from .models import (
    EmployeeSalary,
    MonthlySalarySheet,
    SalaryAdjustment,
    EmployeeWallet,
    EmployeeWalletTransaction,
    CompanyWalletTransaction,
)
from .services import (
    generate_salary_for_month,
    recalculate_salary_sheet,
    format_minutes,
    credit_salary_to_employee_wallet,
    reverse_salary_from_employee_wallet,
    add_external_deposit,
    add_cash_payment,
    add_advance_payment,
    create_employee_wallet_transaction,
    create_company_wallet_transaction,
    get_or_create_employee_wallet,
    get_or_create_company_wallet,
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


def get_employee_display_name(user):
    return user.get_full_name() or user.first_name or user.username


def get_employee_factory_display(user):
    profile = getattr(user, 'profile', None)

    if not profile:
        return '-'

    factory_display_name = getattr(profile, 'factory_display_name', '')

    if factory_display_name:
        return factory_display_name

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
    profile = getattr(user, 'profile', None)

    if profile and getattr(profile, 'enrollid', None):
        return profile.enrollid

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


def get_factory_category_options():
    return [
        {'value': '', 'label': 'All Factory'},
        {'value': 'rice_factory', 'label': 'Rice Factory'},
        {'value': 'oil_factory', 'label': 'Oil Factory'},
    ]


def get_factory_no_options():
    return [
        {'value': '', 'label': 'All No'},
        {'value': '1', 'label': '1'},
        {'value': '2', 'label': '2'},
        {'value': '3', 'label': '3'},
        {'value': '4', 'label': '4'},
        {'value': '5', 'label': '5'},
    ]


def get_sort_link(current_sort, current_direction, target_sort):
    if current_sort == target_sort:
        return 'desc' if current_direction == 'asc' else 'asc'

    return 'asc'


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
            Q(employee__profile__enrollid__icontains=search) |
            Q(employee__profile__machine_name__icontains=search) |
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

    all_salary_sheets = (
        MonthlySalarySheet.objects
        .select_related(
            'employee',
            'employee__profile',
            'employee__attendance_map',
        )
        .filter(year=filters['year'], month=filters['month'])
        .order_by('employee__first_name', 'employee__username')
    )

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
        'all_salary_sheets': all_salary_sheets,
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

    employee_wallet = get_or_create_employee_wallet(sheet.employee)

    adjustment_form = SalaryAdjustmentForm()
    suggestion_override_form = SalarySuggestionOverrideForm(
        instance=sheet,
        salary_sheet=sheet
    )
    final_salary_form = SalaryFinalSalaryForm(instance=sheet)
    delete_form = SalaryDeleteForm()

    deduction_adjustments = sheet.adjustments.filter(adjustment_type='deduction')
    bonus_adjustments = sheet.adjustments.filter(adjustment_type='bonus')

    salary_wallet_transactions = (
        EmployeeWalletTransaction.objects
        .filter(salary_sheet=sheet)
        .select_related('created_by')
        .order_by('-created_at')
    )

    return render(request, 'backend/salary/salary_detail.html', {
        'sheet': sheet,
        'employee_wallet': employee_wallet,
        'employee_name': get_employee_display_name(sheet.employee),
        'employee_enrollid': get_employee_enrollid(sheet.employee),
        'employee_factory': get_employee_factory_display(sheet.employee),
        'month_name': get_salary_month_name(sheet.month),

        'adjustment_form': adjustment_form,
        'suggestion_override_form': suggestion_override_form,
        'final_salary_form': final_salary_form,
        'delete_form': delete_form,

        'deduction_adjustments': deduction_adjustments,
        'bonus_adjustments': bonus_adjustments,
        'salary_wallet_transactions': salary_wallet_transactions,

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
            or (getattr(updated_sheet, 'admin_late_deduction', 0) or 0) > 0
            or (getattr(updated_sheet, 'admin_early_out_deduction', 0) or 0) > 0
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
# Salary Approval / Unlock / Delete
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

    credit_salary_to_employee_wallet(sheet, created_by=request.user)

    messages.success(
        request,
        f'Salary approved and credited to wallet for {get_employee_display_name(sheet.employee)}.'
    )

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

    reverse_salary_from_employee_wallet(
        sheet,
        created_by=request.user,
        comment=f"Salary unlocked and previous credit reversed. Reason: {unlock_reason}"
    )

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
        'Salary unlocked successfully. Previous wallet credit reversed.'
    )

    return redirect('salary_detail', salary_id=sheet.id)


@login_required
@permission_required_custom('salary_management.delete_salary')
def salary_delete(request, salary_id):
    sheet = get_object_or_404(MonthlySalarySheet, id=salary_id)

    if request.method != 'POST':
        return redirect('salary_detail', salary_id=sheet.id)

    if sheet.status == 'approved':
        messages.error(request, 'Approved salary cannot be deleted. Super Admin must unlock it first.')
        return redirect('salary_detail', salary_id=sheet.id)

    form = SalaryDeleteForm(request.POST)

    if not form.is_valid():
        add_form_errors_to_messages(request, form)
        return redirect('salary_detail', salary_id=sheet.id)

    employee_name = get_employee_display_name(sheet.employee)
    year = sheet.year
    month = sheet.month

    sheet.deleted_note = form.cleaned_data['deleted_note']
    sheet.deleted_by = request.user
    sheet.deleted_at = timezone.now()
    sheet.save(update_fields=[
        'deleted_note',
        'deleted_by',
        'deleted_at',
        'updated_at',
    ])

    sheet.delete()

    messages.success(
        request,
        f'{employee_name} salary sheet for {month}/{year} deleted successfully.'
    )

    return redirect('salary_list')


# =========================
# Employee Salary Setup List
# =========================

@login_required
@permission_required_custom('salary_management.view_salary_management')
def employee_salary_list(request):
    search = request.GET.get('search', '').strip()
    factory_category = request.GET.get('factory_category', '').strip()
    factory_no = request.GET.get('factory_no', '').strip()
    status = request.GET.get('status', '').strip()
    sort = request.GET.get('sort', 'employee').strip()
    direction = request.GET.get('direction', 'asc').strip()

    if direction not in ['asc', 'desc']:
        direction = 'asc'

    sort_map = {
        'employee': 'employee__first_name',
        'username': 'employee__username',
        'salary': 'monthly_salary',
        'factory': 'employee__profile__factory_category',
        'factory_no': 'employee__profile__factory_no',
        'status': 'is_active',
        'created': 'created_at',
        'updated': 'updated_at',
    }

    sort_field = sort_map.get(sort, 'employee__first_name')

    if direction == 'desc':
        sort_field = f'-{sort_field}'

    salaries = (
        EmployeeSalary.objects
        .select_related(
            'employee',
            'employee__profile',
            'employee__attendance_map',
            'created_by',
            'updated_by',
        )
    )

    all_salaries = (
        EmployeeSalary.objects
        .select_related(
            'employee',
            'employee__profile',
            'employee__attendance_map',
        )
        .order_by('employee__first_name', 'employee__username')
    )

    if search:
        salaries = salaries.filter(
            Q(employee__username__icontains=search) |
            Q(employee__first_name__icontains=search) |
            Q(employee__last_name__icontains=search) |
            Q(employee__email__icontains=search) |
            Q(employee__profile__enrollid__icontains=search) |
            Q(employee__profile__machine_name__icontains=search) |
            Q(employee__attendance_map__machine_name__icontains=search) |
            Q(employee__attendance_map__enrollid__icontains=search)
        )

    if factory_category:
        salaries = salaries.filter(employee__profile__factory_category=factory_category)

    if factory_no:
        salaries = salaries.filter(employee__profile__factory_no=factory_no)

    if status == 'active':
        salaries = salaries.filter(is_active=True)
    elif status == 'inactive':
        salaries = salaries.filter(is_active=False)

    salaries = salaries.order_by(sort_field, 'employee__username')

    total_all_salaries = EmployeeSalary.objects.count()
    active_count = EmployeeSalary.objects.filter(is_active=True).count()
    inactive_count = EmployeeSalary.objects.filter(is_active=False).count()
    total_fixed_salary = salaries.aggregate(total=Sum('monthly_salary'))['total'] or Decimal('0.00')

    paginator = Paginator(salaries, 20)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    for item in page_obj.object_list:
        item.salary_sheet_count = MonthlySalarySheet.objects.filter(employee=item.employee).count()
        item.wallet_transaction_count = EmployeeWalletTransaction.objects.filter(employee=item.employee).count()

    query_without_page = request.GET.copy()
    query_without_page.pop('page', None)
    query_string = query_without_page.urlencode()

    return render(request, 'backend/salary/employee_salary_list.html', {
        'page_obj': page_obj,
        'search': search,
        'factory_category': factory_category,
        'factory_no': factory_no,
        'selected_status': status,
        'sort': sort,
        'direction': direction,
        'query_string': query_string,

        'total_salaries': total_all_salaries,
        'filtered_salaries': salaries.count(),
        'active_count': active_count,
        'inactive_count': inactive_count,
        'total_fixed_salary': total_fixed_salary,

        'all_salaries': all_salaries,
        'factory_category_options': get_factory_category_options(),
        'factory_no_options': get_factory_no_options(),

        'employee_sort_direction': get_sort_link(sort, direction, 'employee'),
        'salary_sort_direction': get_sort_link(sort, direction, 'salary'),
        'factory_sort_direction': get_sort_link(sort, direction, 'factory'),
        'factory_no_sort_direction': get_sort_link(sort, direction, 'factory_no'),
        'status_sort_direction': get_sort_link(sort, direction, 'status'),
        'created_sort_direction': get_sort_link(sort, direction, 'created'),
        'updated_sort_direction': get_sort_link(sort, direction, 'updated'),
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

            get_or_create_employee_wallet(salary.employee)

            messages.success(request, 'Employee salary setup created successfully.')
            return redirect('employee_salary_list')

        messages.error(request, 'Please fix the errors below.')
    else:
        form = EmployeeSalaryForm()

    return render(request, 'backend/salary/employee_salary_form.html', {
        'form': form,
        'page_title': 'Create Employee Salary',
        'submit_text': 'Create Salary',
        'is_update': False,
    })


# =========================
# Employee Salary Update
# =========================

@login_required
@permission_required_custom('salary_management.edit_salary')
def employee_salary_update(request, pk):
    salary = get_object_or_404(
        EmployeeSalary.objects.select_related(
            'employee',
            'employee__profile',
            'employee__attendance_map',
        ),
        pk=pk
    )

    if request.method == 'POST':
        form = EmployeeSalaryForm(request.POST, instance=salary, is_update=True)

        if form.is_valid():
            salary_obj = form.save(commit=False)
            salary_obj.employee = salary.employee
            salary_obj.updated_by = request.user
            salary_obj.save()

            get_or_create_employee_wallet(salary_obj.employee)

            messages.success(request, 'Employee salary setup updated successfully.')
            return redirect('employee_salary_list')

        messages.error(request, 'Please fix the errors below.')
    else:
        form = EmployeeSalaryForm(instance=salary, is_update=True)

    return render(request, 'backend/salary/employee_salary_form.html', {
        'form': form,
        'salary': salary,
        'employee_name': get_employee_display_name(salary.employee),
        'employee_enrollid': get_employee_enrollid(salary.employee),
        'employee_factory': get_employee_factory_display(salary.employee),
        'page_title': 'Update Employee Salary',
        'submit_text': 'Update Salary',
        'is_update': True,
    })


# =========================
# Employee Salary Delete
# Permanent delete
# =========================

@login_required
@permission_required_custom('salary_management.delete_salary')
def employee_salary_delete(request, pk):
    salary = get_object_or_404(
        EmployeeSalary.objects.select_related('employee'),
        pk=pk
    )

    if request.method != 'POST':
        return redirect('employee_salary_list')

    employee_name = get_employee_display_name(salary.employee)
    salary.delete()

    messages.success(
        request,
        f'Salary setup permanently deleted for {employee_name}.'
    )

    return redirect('employee_salary_list')


# =========================
# Employee Salary Bulk Action
# Permanent delete for delete action
# =========================

@login_required
@permission_required_custom('salary_management.edit_salary')
def employee_salary_bulk_action(request):
    if request.method != 'POST':
        return redirect('employee_salary_list')

    action = request.POST.get('bulk_action', '').strip()
    selected_ids = request.POST.getlist('selected_ids')

    if not selected_ids:
        messages.error(request, 'Please select at least one salary setup.')
        return redirect('employee_salary_list')

    salaries = (
        EmployeeSalary.objects
        .select_related('employee')
        .filter(id__in=selected_ids)
    )

    if action == 'activate':
        updated = salaries.update(is_active=True, updated_by=request.user)
        messages.success(request, f'{updated} salary setup(s) activated successfully.')

    elif action == 'deactivate':
        updated = salaries.update(is_active=False, updated_by=request.user)
        messages.success(request, f'{updated} salary setup(s) deactivated successfully.')

    elif action == 'delete':
        if not (
            request.user.is_superuser
            or request.user.groups.filter(name='Super Admin').exists()
            or request.user.has_perm('salary_management.delete_salary')
        ):
            return HttpResponseForbidden('You do not have permission to delete salary setups.')

        delete_count = salaries.count()
        salaries.delete()

        messages.success(
            request,
            f'{delete_count} salary setup(s) permanently deleted successfully.'
        )

    else:
        messages.error(request, 'Invalid bulk action selected.')

    return redirect('employee_salary_list')


# =========================
# Employee Wallet List
# =========================

@login_required
@permission_required_custom('salary_management.view_employee_wallet')
def employee_wallet_list(request):
    search = request.GET.get('search', '').strip()

    wallets = (
        EmployeeWallet.objects
        .select_related(
            'employee',
            'employee__profile',
            'employee__attendance_map',
        )
        .order_by('employee__first_name', 'employee__username')
    )

    if search:
        wallets = wallets.filter(
            Q(employee__username__icontains=search) |
            Q(employee__first_name__icontains=search) |
            Q(employee__last_name__icontains=search) |
            Q(employee__email__icontains=search) |
            Q(employee__profile__enrollid__icontains=search) |
            Q(employee__profile__machine_name__icontains=search) |
            Q(employee__attendance_map__machine_name__icontains=search) |
            Q(employee__attendance_map__enrollid__icontains=search)
        )

    paginator = Paginator(wallets, 20)
    page_obj = paginator.get_page(request.GET.get('page'))

    summary = wallets.aggregate(
        total_balance=Sum('current_balance'),
        total_salary_credit=Sum('total_salary_credit'),
        total_external_deposit=Sum('total_external_deposit'),
        total_paid=Sum('total_paid'),
        total_advance=Sum('total_advance'),
    )

    return render(request, 'backend/salary/wallet_list.html', {
        'page_obj': page_obj,
        'search': search,
        'total_balance': summary['total_balance'] or Decimal('0.00'),
        'total_salary_credit': summary['total_salary_credit'] or Decimal('0.00'),
        'total_external_deposit': summary['total_external_deposit'] or Decimal('0.00'),
        'total_paid': summary['total_paid'] or Decimal('0.00'),
        'total_advance': summary['total_advance'] or Decimal('0.00'),
    })


# =========================
# Employee Wallet Detail
# =========================

@login_required
@permission_required_custom('salary_management.view_employee_wallet')
def employee_wallet_detail(request, employee_id):
    employee = get_object_or_404(
        User.objects.select_related('profile', 'attendance_map'),
        id=employee_id
    )

    wallet = get_or_create_employee_wallet(employee)

    transactions = (
        EmployeeWalletTransaction.objects
        .select_related(
            'created_by',
            'salary_sheet',
        )
        .filter(employee=employee)
        .order_by('-created_at')
    )

    paginator = Paginator(transactions, 25)
    page_obj = paginator.get_page(request.GET.get('page'))

    form = EmployeeWalletTransactionForm(employee=employee)

    return render(request, 'backend/salary/wallet_detail.html', {
        'employee': employee,
        'employee_name': get_employee_display_name(employee),
        'employee_enrollid': get_employee_enrollid(employee),
        'employee_factory': get_employee_factory_display(employee),
        'wallet': wallet,
        'page_obj': page_obj,
        'form': form,
    })


# =========================
# Employee Wallet Transaction Create
# =========================

@login_required
@permission_required_custom('salary_management.add_wallet_transaction')
def employee_wallet_transaction_create(request, employee_id=None):
    employee = None

    if employee_id:
        employee = get_object_or_404(User, id=employee_id)

    if request.method == 'POST':
        form = EmployeeWalletTransactionForm(request.POST, employee=employee)

        if form.is_valid():
            selected_employee = form.cleaned_data['employee']
            transaction_type = form.cleaned_data['transaction_type']
            amount = form.cleaned_data['amount']
            comment = form.cleaned_data['comment']

            try:
                if transaction_type == 'external_deposit':
                    add_external_deposit(
                        employee=selected_employee,
                        amount=amount,
                        comment=comment,
                        created_by=request.user,
                    )

                elif transaction_type == 'cash_payment':
                    add_cash_payment(
                        employee=selected_employee,
                        amount=amount,
                        comment=comment,
                        created_by=request.user,
                    )

                elif transaction_type == 'advance_payment':
                    add_advance_payment(
                        employee=selected_employee,
                        amount=amount,
                        comment=comment,
                        created_by=request.user,
                    )

                elif transaction_type in ['manual_credit', 'correction_credit']:
                    create_employee_wallet_transaction(
                        employee=selected_employee,
                        transaction_type=transaction_type,
                        direction='credit',
                        amount=amount,
                        comment=comment,
                        created_by=request.user,
                    )

                elif transaction_type in ['manual_debit', 'correction_debit']:
                    create_employee_wallet_transaction(
                        employee=selected_employee,
                        transaction_type=transaction_type,
                        direction='debit',
                        amount=amount,
                        comment=comment,
                        created_by=request.user,
                    )

                else:
                    messages.error(request, 'Invalid wallet transaction type.')
                    if employee:
                        return redirect('employee_wallet_detail', employee_id=employee.id)
                    return redirect('employee_wallet_list')

                messages.success(request, 'Employee wallet transaction saved successfully.')

            except ValueError as error:
                messages.error(request, str(error))

            if employee:
                return redirect('employee_wallet_detail', employee_id=employee.id)

            return redirect('employee_wallet_detail', employee_id=selected_employee.id)

        add_form_errors_to_messages(request, form)
    else:
        form = EmployeeWalletTransactionForm(employee=employee)

    return render(request, 'backend/salary/wallet_transaction_form.html', {
        'form': form,
        'employee': employee,
        'page_title': 'Add Wallet Transaction',
        'submit_text': 'Save Transaction',
    })


# =========================
# Company Wallet Dashboard
# =========================

@login_required
@permission_required_custom('salary_management.view_company_wallet')
def company_wallet_dashboard(request):
    wallet = get_or_create_company_wallet(created_by=request.user)

    transactions = (
        CompanyWalletTransaction.objects
        .select_related(
            'employee',
            'created_by',
            'salary_sheet',
            'employee_wallet_transaction',
        )
        .filter(company_wallet=wallet)
        .order_by('-created_at')
    )

    paginator = Paginator(transactions, 25)
    page_obj = paginator.get_page(request.GET.get('page'))

    form = CompanyWalletTransactionForm()

    return render(request, 'backend/salary/company_wallet_dashboard.html', {
        'wallet': wallet,
        'page_obj': page_obj,
        'form': form,
    })


# =========================
# Company Wallet Transaction Create
# =========================

@login_required
@permission_required_custom('salary_management.add_company_wallet_transaction')
def company_wallet_transaction_create(request):
    if request.method == 'POST':
        form = CompanyWalletTransactionForm(request.POST)

        if form.is_valid():
            transaction_type = form.cleaned_data['transaction_type']
            amount = form.cleaned_data['amount']
            comment = form.cleaned_data['comment']

            if transaction_type in ['manual_cash_in', 'correction_in']:
                direction = 'in'
            elif transaction_type in ['manual_cash_out', 'correction_out']:
                direction = 'out'
            else:
                messages.error(request, 'Invalid company wallet transaction type.')
                return redirect('company_wallet_dashboard')

            try:
                create_company_wallet_transaction(
                    transaction_type=transaction_type,
                    direction=direction,
                    amount=amount,
                    comment=comment,
                    created_by=request.user,
                )

                messages.success(request, 'Company wallet transaction saved successfully.')

            except ValueError as error:
                messages.error(request, str(error))

            return redirect('company_wallet_dashboard')

        add_form_errors_to_messages(request, form)

    return redirect('company_wallet_dashboard')