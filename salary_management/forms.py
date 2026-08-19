from decimal import Decimal

from django import forms
from django.contrib.auth.models import User

from .models import (
    EmployeeSalary,
    MonthlySalarySheet,
    SalaryAdjustment,
    PayrollBatch,
)


# ============================================================
# SHARED CHOICES
# ============================================================

MONTH_CHOICES = [
    (1, 'January'),
    (2, 'February'),
    (3, 'March'),
    (4, 'April'),
    (5, 'May'),
    (6, 'June'),
    (7, 'July'),
    (8, 'August'),
    (9, 'September'),
    (10, 'October'),
    (11, 'November'),
    (12, 'December'),
]


# ============================================================
# SHARED HELPERS
# ============================================================

def get_employee_queryset(
    salary_setup_only=False,
    exclude_existing_salary_setup=False,
):
    """
    Return active mapped users where possible.

    Existing project code uses attendance_map, profile and employee_salary.
    This helper keeps that behaviour in one place so every salary form
    displays employees consistently.
    """

    try:
        queryset = (
            User.objects
            .filter(
                is_active=True,
                attendance_map__isnull=False,
            )
        )
    except Exception:
        queryset = User.objects.filter(
            is_active=True
        )

    if salary_setup_only:
        queryset = queryset.filter(
            employee_salary__is_active=True
        )

    if exclude_existing_salary_setup:
        existing_salary_user_ids = (
            EmployeeSalary.objects
            .values_list(
                'employee_id',
                flat=True,
            )
        )

        queryset = queryset.exclude(
            id__in=existing_salary_user_ids
        )

    try:
        queryset = queryset.select_related(
            'profile',
            'attendance_map',
            'employee_salary',
        )
    except Exception:
        try:
            queryset = queryset.select_related(
                'profile',
                'attendance_map',
            )
        except Exception:
            pass

    return queryset.order_by(
        'first_name',
        'username',
    )


def get_employee_display_label(obj):
    """
    Common employee label used by salary setup,
    salary generation and report filtering.
    """

    profile = getattr(
        obj,
        'profile',
        None,
    )

    attendance_map = getattr(
        obj,
        'attendance_map',
        None,
    )

    display_name = (
        obj.get_full_name()
        or obj.first_name
        or obj.username
    )

    enrollid = '-'
    machine_name = ''

    if (
        profile
        and getattr(
            profile,
            'enrollid',
            None,
        )
    ):
        enrollid = profile.enrollid

        machine_name = (
            getattr(
                profile,
                'machine_name',
                '',
            )
            or ''
        )

    elif attendance_map:
        enrollid = (
            getattr(
                attendance_map,
                'enrollid',
                '-',
            )
            or '-'
        )

        machine_name = (
            getattr(
                attendance_map,
                'machine_name',
                '',
            )
            or ''
        )

    factory_text = ''

    if profile:
        factory_text = (
            getattr(
                profile,
                'factory_display_name',
                '',
            )
            or ''
        )

        # Backward compatibility with old profile fields.
        if not factory_text:
            factory_category = getattr(
                profile,
                'factory_category',
                None,
            )

            if factory_category:
                try:
                    factory_text = (
                        profile
                        .get_factory_category_display()
                    )
                except Exception:
                    factory_text = (
                        str(factory_category)
                        .replace(
                            '_',
                            ' ',
                        )
                        .title()
                    )

                factory_no = getattr(
                    profile,
                    'factory_no',
                    None,
                )

                if factory_no:
                    factory_text = (
                        f'{factory_text} '
                        f'{factory_no}'
                    )

    parts = [
        display_name,
        f'Username: {obj.username}',
        f'Enroll ID: {enrollid}',
    ]

    if machine_name:
        parts.append(
            f'Machine: {machine_name}'
        )

    if factory_text:
        parts.append(
            factory_text
        )

    return ' | '.join(parts)


# ============================================================
# EMPLOYEE SALARY SETUP
# ============================================================

class EmployeeSalaryForm(forms.ModelForm):
    class Meta:
        model = EmployeeSalary

        fields = [
            'employee',
            'monthly_salary',
            'is_active',
        ]

        widgets = {
            'employee': forms.Select(
                attrs={
                    'class': (
                        'form-control '
                        'salary-control'
                    ),
                }
            ),

            'monthly_salary': forms.NumberInput(
                attrs={
                    'class': (
                        'form-control '
                        'salary-control'
                    ),
                    'step': '0.01',
                    'min': '0',
                    'placeholder': (
                        'Enter fixed monthly salary'
                    ),
                }
            ),

            'is_active': forms.CheckboxInput(
                attrs={
                    'class': (
                        'salary-switch-input'
                    ),
                }
            ),
        }

    def __init__(
        self,
        *args,
        **kwargs,
    ):
        self.is_update = kwargs.pop(
            'is_update',
            False,
        )

        super().__init__(
            *args,
            **kwargs,
        )

        if (
            self.instance
            and self.instance.pk
        ):
            queryset = (
                get_employee_queryset()
                .filter(
                    id=self.instance.employee_id
                )
            )

            self.fields[
                'employee'
            ].disabled = True

            self.fields[
                'employee'
            ].required = False

            self.fields[
                'employee'
            ].help_text = (
                'Employee cannot be changed '
                'after salary setup is created.'
            )

        else:
            queryset = get_employee_queryset(
                exclude_existing_salary_setup=True
            )

        self.fields[
            'employee'
        ].queryset = queryset

        self.fields[
            'employee'
        ].label_from_instance = (
            get_employee_display_label
        )

    def clean_employee(self):
        if (
            self.instance
            and self.instance.pk
        ):
            return self.instance.employee

        employee = self.cleaned_data.get(
            'employee'
        )

        if not employee:
            raise forms.ValidationError(
                'Employee is required.'
            )

        if EmployeeSalary.objects.filter(
            employee=employee
        ).exists():
            raise forms.ValidationError(
                'This employee already has '
                'salary setup.'
            )

        return employee

    def clean_monthly_salary(self):
        monthly_salary = (
            self.cleaned_data.get(
                'monthly_salary'
            )
            or Decimal('0.00')
        )

        if monthly_salary <= 0:
            raise forms.ValidationError(
                'Monthly salary must be '
                'greater than 0.'
            )

        return monthly_salary


# ============================================================
# SALARY SETUP APPROVAL
# ============================================================

class EmployeeSalarySetupApprovalForm(forms.Form):
    action = forms.ChoiceField(
        choices=[
            (
                'approve',
                'Approve Salary Setup',
            ),
            (
                'reject',
                'Reject Salary Setup',
            ),
        ],
        widget=forms.HiddenInput(),
    )

    reason = forms.CharField(
        required=False,
        widget=forms.Textarea(
            attrs={
                'class': (
                    'form-control '
                    'salary-control'
                ),
                'rows': 3,
                'placeholder': (
                    'Reason required when '
                    'rejecting salary setup'
                ),
            }
        ),
    )

    def clean(self):
        cleaned_data = super().clean()

        action = cleaned_data.get(
            'action'
        )

        reason = (
            cleaned_data.get(
                'reason'
            )
            or ''
        ).strip()

        if (
            action == 'reject'
            and not reason
        ):
            self.add_error(
                'reason',
                (
                    'Reason is required '
                    'when rejecting salary setup.'
                ),
            )

        if action == 'approve':
            cleaned_data[
                'reason'
            ] = ''

        return cleaned_data


# ============================================================
# SALARY GENERATION
# ============================================================

class SalaryGenerateForm(forms.Form):
    year = forms.IntegerField(
        min_value=2000,
        max_value=2100,
        widget=forms.NumberInput(
            attrs={
                'class': (
                    'form-control '
                    'salary-control'
                ),
                'placeholder': 'Year',
            }
        ),
    )

    month = forms.ChoiceField(
        choices=MONTH_CHOICES,
        widget=forms.Select(
            attrs={
                'class': (
                    'form-control '
                    'salary-control'
                ),
            }
        ),
    )

    employee = forms.ModelChoiceField(
        queryset=User.objects.none(),
        required=False,
        empty_label=(
            'All payroll-eligible employees'
        ),
        widget=forms.Select(
            attrs={
                'class': (
                    'form-control '
                    'salary-control'
                ),
            }
        ),
    )

    def __init__(
        self,
        *args,
        **kwargs,
    ):
        super().__init__(
            *args,
            **kwargs,
        )

        # ----------------------------------------------------
        # IMPORTANT PAYROLL ELIGIBILITY RULE
        #
        # Only employees whose salary setup is:
        #
        # 1. Active
        # 2. Admin Approved
        #
        # may appear on the Generate Salary page.
        #
        # Draft, rejected and inactive salary setups must not
        # appear in this dropdown.
        # ----------------------------------------------------

        self.fields[
            'employee'
        ].queryset = (
            get_employee_queryset(
                salary_setup_only=True
            )
            .filter(
                employee_salary__setup_status='approved'
            )
        )

        self.fields[
            'employee'
        ].label_from_instance = (
            self.employee_label
        )

    def employee_label(self, obj):
        display_name = (
            obj.get_full_name()
            or obj.first_name
            or obj.username
        )

        salary = getattr(
            obj,
            'employee_salary',
            None,
        )

        salary_text = (
            salary.monthly_salary
            if salary
            else Decimal('0.00')
        )

        profile = getattr(
            obj,
            'profile',
            None,
        )

        factory_text = ''

        if profile:
            factory_text = (
                getattr(
                    profile,
                    'factory_display_name',
                    '',
                )
                or ''
            )

        if factory_text:
            return (
                f'{display_name} | '
                f'{factory_text} | '
                f'Salary: {salary_text}'
            )

        return (
            f'{display_name} | '
            f'Salary: {salary_text}'
        )


# ============================================================
# ATTENDANCE REVIEW
# ============================================================

class SalaryAttendanceReviewForm(forms.Form):
    action = forms.ChoiceField(
        choices=[
            (
                'approve',
                'Approve Attendance',
            ),
            (
                'reject',
                'Reject Attendance',
            ),
        ],
        widget=forms.HiddenInput(),
    )

    reason = forms.CharField(
        required=False,
        widget=forms.Textarea(
            attrs={
                'class': (
                    'form-control '
                    'salary-control'
                ),
                'rows': 3,
                'placeholder': (
                    'Reason required when '
                    'attendance is rejected'
                ),
            }
        ),
    )

    def __init__(
        self,
        *args,
        **kwargs,
    ):
        self.salary_sheet = kwargs.pop(
            'salary_sheet',
            None,
        )

        super().__init__(
            *args,
            **kwargs,
        )

    def clean(self):
        cleaned_data = super().clean()

        action = cleaned_data.get(
            'action'
        )

        reason = (
            cleaned_data.get(
                'reason'
            )
            or ''
        ).strip()

        sheet = self.salary_sheet

        if sheet:
            if sheet.status == 'approved':
                raise forms.ValidationError(
                    'Approved salary cannot have '
                    'attendance changed.'
                )

            if (
                action == 'approve'
                and sheet.attendance_review_status
                not in [
                    'ready',
                    'approved',
                ]
            ):
                raise forms.ValidationError(
                    'Attendance is not ready for '
                    'Admin approval.'
                )

        if (
            action == 'reject'
            and not reason
        ):
            self.add_error(
                'reason',
                (
                    'Reason is required when '
                    'rejecting attendance.'
                ),
            )

        if action == 'approve':
            cleaned_data[
                'reason'
            ] = ''

        return cleaned_data


# ============================================================
# BULK ATTENDANCE APPROVAL
# ============================================================

class SalaryBulkAttendanceApprovalForm(forms.Form):
    year = forms.IntegerField(
        min_value=2000,
        max_value=2100,
    )

    month = forms.IntegerField(
        min_value=1,
        max_value=12,
    )

    salary_ids = forms.CharField(
        required=False,
        widget=forms.HiddenInput(),
    )

    confirmation = forms.BooleanField(
        required=True,
        error_messages={
            'required': (
                'You must confirm attendance '
                'approval.'
            ),
        },
    )


# ============================================================
# DEDUCTION DECISION
# ============================================================

class SalaryDeductionDecisionForm(forms.ModelForm):
    """
    New preferred deduction form.

    Admin has exactly three decisions:

    1. Use System Calculation
    2. No Deduction
    3. Custom Deduction

    System values remain unchanged.

    Only the Admin decision/effective deduction changes.

    Normal workflow does not require Admin to type a reason for
    No Deduction or Custom Deduction. When the note is left blank,
    a safe automatic audit reason is supplied so the action never
    fails silently just because a text box was not filled.
    """

    class Meta:
        model = MonthlySalarySheet

        fields = [
            'deduction_decision',
            'custom_deduction_amount',
            'deduction_decision_reason',
        ]

        widgets = {
            'deduction_decision': forms.Select(
                attrs={
                    'class': (
                        'form-control '
                        'salary-control'
                    ),
                }
            ),

            'custom_deduction_amount': (
                forms.NumberInput(
                    attrs={
                        'class': (
                            'form-control '
                            'salary-control'
                        ),
                        'step': '0.01',
                        'min': '0',
                        'placeholder': (
                            'Enter custom deduction'
                        ),
                    }
                )
            ),

            'deduction_decision_reason': (
                forms.Textarea(
                    attrs={
                        'class': (
                            'form-control '
                            'salary-control'
                        ),
                        'rows': 3,
                        'placeholder': (
                            'Optional note. Leave blank '
                            'to use the automatic audit note.'
                        ),
                    }
                )
            ),
        }

    def __init__(
        self,
        *args,
        **kwargs,
    ):
        self.salary_sheet = kwargs.pop(
            'salary_sheet',
            None,
        )

        super().__init__(
            *args,
            **kwargs,
        )

        self.fields[
            'custom_deduction_amount'
        ].required = False

        self.fields[
            'deduction_decision_reason'
        ].required = False

    def clean_custom_deduction_amount(self):
        amount = self.cleaned_data.get(
            'custom_deduction_amount'
        )

        if (
            amount is not None
            and amount < 0
        ):
            raise forms.ValidationError(
                'Custom deduction cannot '
                'be negative.'
            )

        return amount

    def clean(self):
        cleaned_data = super().clean()

        decision = cleaned_data.get(
            'deduction_decision'
        )

        custom_amount = cleaned_data.get(
            'custom_deduction_amount'
        )

        reason = (
            cleaned_data.get(
                'deduction_decision_reason'
            )
            or ''
        ).strip()

        sheet = self.salary_sheet

        if (
            sheet
            and sheet.status == 'approved'
        ):
            raise forms.ValidationError(
                'Approved salary cannot be edited. '
                'Unlock the salary first.'
            )

        if decision == 'system':
            cleaned_data[
                'custom_deduction_amount'
            ] = None

            cleaned_data[
                'deduction_decision_reason'
            ] = ''

        elif decision == 'no_deduction':
            cleaned_data[
                'custom_deduction_amount'
            ] = Decimal('0.00')

            cleaned_data[
                'deduction_decision_reason'
            ] = (
                reason
                or (
                    'No Deduction selected from '
                    'the salary workflow.'
                )
            )

        elif decision == 'custom':
            if custom_amount is None:
                self.add_error(
                    'custom_deduction_amount',
                    (
                        'Custom deduction amount '
                        'is required.'
                    ),
                )

            elif (
                sheet
                and custom_amount
                > sheet.base_salary
            ):
                self.add_error(
                    'custom_deduction_amount',
                    (
                        'Custom deduction cannot '
                        'be greater than base salary.'
                    ),
                )

            cleaned_data[
                'deduction_decision_reason'
            ] = (
                reason
                or (
                    'Custom Deduction selected from '
                    'the salary workflow.'
                )
            )

        return cleaned_data


# ============================================================
# BACKWARD-COMPATIBLE OLD DEDUCTION OVERRIDE FORM
# ============================================================

class SalarySuggestionOverrideForm(forms.ModelForm):
    """
    Kept for existing salary detail pages.

    Later we can progressively replace this UI with
    SalaryDeductionDecisionForm without breaking old code.
    """

    class Meta:
        model = MonthlySalarySheet

        fields = [
            'admin_absent_deduct_days',
            'admin_leave_deduct_days',
            'admin_late_deduction',
            'admin_early_out_deduction',
            'admin_less_work_deduction',
            'admin_override_reason',
        ]

        widgets = {
            'admin_absent_deduct_days': (
                forms.NumberInput(
                    attrs={
                        'class': (
                            'form-control '
                            'salary-control'
                        ),
                        'min': '0',
                        'placeholder': (
                            'Absent days to deduct'
                        ),
                    }
                )
            ),

            'admin_leave_deduct_days': (
                forms.NumberInput(
                    attrs={
                        'class': (
                            'form-control '
                            'salary-control'
                        ),
                        'min': '0',
                        'placeholder': (
                            'Leave days to deduct'
                        ),
                    }
                )
            ),

            'admin_late_deduction': (
                forms.NumberInput(
                    attrs={
                        'class': (
                            'form-control '
                            'salary-control'
                        ),
                        'step': '0.01',
                        'min': '0',
                        'placeholder': (
                            'Late deduction amount'
                        ),
                    }
                )
            ),

            'admin_early_out_deduction': (
                forms.NumberInput(
                    attrs={
                        'class': (
                            'form-control '
                            'salary-control'
                        ),
                        'step': '0.01',
                        'min': '0',
                        'placeholder': (
                            'Early out deduction amount'
                        ),
                    }
                )
            ),

            'admin_less_work_deduction': (
                forms.NumberInput(
                    attrs={
                        'class': (
                            'form-control '
                            'salary-control'
                        ),
                        'step': '0.01',
                        'min': '0',
                        'placeholder': (
                            'Less work deduction amount'
                        ),
                    }
                )
            ),

            'admin_override_reason': (
                forms.Textarea(
                    attrs={
                        'class': (
                            'form-control '
                            'salary-control'
                        ),
                        'rows': 3,
                        'placeholder': (
                            'Reason required only if '
                            'any deduction is applied'
                        ),
                    }
                )
            ),
        }

    def __init__(
        self,
        *args,
        **kwargs,
    ):
        self.salary_sheet = kwargs.pop(
            'salary_sheet',
            None,
        )

        super().__init__(
            *args,
            **kwargs,
        )

        optional_fields = [
            'admin_absent_deduct_days',
            'admin_leave_deduct_days',
            'admin_late_deduction',
            'admin_early_out_deduction',
            'admin_less_work_deduction',
            'admin_override_reason',
        ]

        for field_name in optional_fields:
            if field_name in self.fields:
                self.fields[
                    field_name
                ].required = False

        default_zero_fields = [
            'admin_absent_deduct_days',
            'admin_leave_deduct_days',
            'admin_late_deduction',
            'admin_early_out_deduction',
            'admin_less_work_deduction',
        ]

        for field_name in default_zero_fields:
            if (
                field_name in self.fields
                and not self.is_bound
                and not (
                    self.instance
                    and self.instance.pk
                )
            ):
                self.fields[
                    field_name
                ].initial = 0

    def clean_admin_absent_deduct_days(self):
        value = (
            self.cleaned_data.get(
                'admin_absent_deduct_days'
            )
            or 0
        )

        if value < 0:
            raise forms.ValidationError(
                'Absent deduct days '
                'cannot be negative.'
            )

        if (
            self.salary_sheet
            and value
            > self.salary_sheet.absent_days
        ):
            raise forms.ValidationError(
                (
                    'Absent deduct days cannot '
                    'be more than system absent '
                    f'days '
                    f'({self.salary_sheet.absent_days}).'
                )
            )

        return value

    def clean_admin_leave_deduct_days(self):
        value = (
            self.cleaned_data.get(
                'admin_leave_deduct_days'
            )
            or 0
        )

        if value < 0:
            raise forms.ValidationError(
                'Leave deduct days '
                'cannot be negative.'
            )

        if (
            self.salary_sheet
            and value
            > self.salary_sheet.leave_days
        ):
            raise forms.ValidationError(
                (
                    'Leave deduct days cannot '
                    'be more than system leave '
                    f'days '
                    f'({self.salary_sheet.leave_days}).'
                )
            )

        return value

    def clean_admin_late_deduction(self):
        value = (
            self.cleaned_data.get(
                'admin_late_deduction'
            )
            or Decimal('0.00')
        )

        if value < 0:
            raise forms.ValidationError(
                'Late deduction cannot '
                'be negative.'
            )

        return value

    def clean_admin_early_out_deduction(
        self
    ):
        value = (
            self.cleaned_data.get(
                'admin_early_out_deduction'
            )
            or Decimal('0.00')
        )

        if value < 0:
            raise forms.ValidationError(
                'Early out deduction cannot '
                'be negative.'
            )

        return value

    def clean_admin_less_work_deduction(
        self
    ):
        value = (
            self.cleaned_data.get(
                'admin_less_work_deduction'
            )
            or Decimal('0.00')
        )

        if value < 0:
            raise forms.ValidationError(
                'Less work deduction cannot '
                'be negative.'
            )

        return value

    def clean(self):
        cleaned_data = super().clean()

        sheet = self.salary_sheet

        if (
            sheet
            and sheet.status == 'approved'
        ):
            raise forms.ValidationError(
                'Approved salary cannot be edited. '
                'Unlock the salary first.'
            )

        absent_days = (
            cleaned_data.get(
                'admin_absent_deduct_days'
            )
            or 0
        )

        leave_days = (
            cleaned_data.get(
                'admin_leave_deduct_days'
            )
            or 0
        )

        late_deduction = (
            cleaned_data.get(
                'admin_late_deduction'
            )
            or Decimal('0.00')
        )

        early_out_deduction = (
            cleaned_data.get(
                'admin_early_out_deduction'
            )
            or Decimal('0.00')
        )

        less_work_deduction = (
            cleaned_data.get(
                'admin_less_work_deduction'
            )
            or Decimal('0.00')
        )

        reason = (
            cleaned_data.get(
                'admin_override_reason'
            )
            or ''
        ).strip()

        has_override = (
            absent_days > 0
            or leave_days > 0
            or late_deduction > 0
            or early_out_deduction > 0
            or less_work_deduction > 0
        )

        if (
            has_override
            and not reason
        ):
            self.add_error(
                'admin_override_reason',
                (
                    'Reason is required when '
                    'applying deduction override.'
                ),
            )

        if not has_override:
            cleaned_data[
                'admin_override_reason'
            ] = ''

        return cleaned_data


# ============================================================
# FINAL SALARY OVERRIDE
# ============================================================

class SalaryFinalSalaryForm(forms.ModelForm):
    class Meta:
        model = MonthlySalarySheet

        fields = [
            'manual_final_salary',
            'manual_final_salary_reason',
        ]

        widgets = {
            'manual_final_salary': (
                forms.NumberInput(
                    attrs={
                        'class': (
                            'form-control '
                            'salary-control'
                        ),
                        'step': '0.01',
                        'min': '0',
                        'placeholder': (
                            'Leave empty to use '
                            'calculated final salary'
                        ),
                    }
                )
            ),

            'manual_final_salary_reason': (
                forms.Textarea(
                    attrs={
                        'class': (
                            'form-control '
                            'salary-control'
                        ),
                        'rows': 3,
                        'placeholder': (
                            'Reason is required if '
                            'you manually change '
                            'final salary'
                        ),
                    }
                )
            ),
        }

    def __init__(
        self,
        *args,
        **kwargs,
    ):
        self.salary_sheet = kwargs.pop(
            'salary_sheet',
            None,
        )

        super().__init__(
            *args,
            **kwargs,
        )

        self.fields[
            'manual_final_salary'
        ].required = False

        self.fields[
            'manual_final_salary_reason'
        ].required = False

    def clean_manual_final_salary(self):
        value = self.cleaned_data.get(
            'manual_final_salary'
        )

        if (
            value is not None
            and value < 0
        ):
            raise forms.ValidationError(
                'Manual final salary cannot '
                'be negative.'
            )

        return value

    def clean(self):
        cleaned_data = super().clean()

        sheet = (
            self.salary_sheet
            or self.instance
        )

        if (
            sheet
            and getattr(
                sheet,
                'status',
                None,
            )
            == 'approved'
        ):
            raise forms.ValidationError(
                'Approved salary cannot be edited. '
                'Unlock the salary first.'
            )

        manual_final_salary = (
            cleaned_data.get(
                'manual_final_salary'
            )
        )

        reason = (
            cleaned_data.get(
                'manual_final_salary_reason'
            )
            or ''
        ).strip()

        if (
            manual_final_salary is not None
            and not reason
        ):
            self.add_error(
                'manual_final_salary_reason',
                (
                    'Reason is required when '
                    'final salary is manually changed.'
                ),
            )

        if manual_final_salary is None:
            cleaned_data[
                'manual_final_salary_reason'
            ] = ''

        return cleaned_data


# ============================================================
# CALCULATION REVIEW
# ============================================================

class SalaryCalculationReviewForm(forms.Form):
    action = forms.ChoiceField(
        choices=[
            (
                'approve',
                'Approve Calculation',
            ),
            (
                'reject',
                'Reject Calculation',
            ),
        ],
        widget=forms.HiddenInput(),
    )

    reason = forms.CharField(
        required=False,
        widget=forms.Textarea(
            attrs={
                'class': (
                    'form-control '
                    'salary-control'
                ),
                'rows': 3,
                'placeholder': (
                    'Reason required when '
                    'rejecting calculation'
                ),
            }
        ),
    )

    version = forms.IntegerField(
        required=False,
        widget=forms.HiddenInput(),
    )

    def __init__(
        self,
        *args,
        **kwargs,
    ):
        self.salary_sheet = kwargs.pop(
            'salary_sheet',
            None,
        )

        super().__init__(
            *args,
            **kwargs,
        )

        if (
            self.salary_sheet
            and self.salary_sheet.pk
        ):
            self.fields[
                'version'
            ].initial = (
                self.salary_sheet.version
            )

    def clean(self):
        cleaned_data = super().clean()

        action = cleaned_data.get(
            'action'
        )

        reason = (
            cleaned_data.get(
                'reason'
            )
            or ''
        ).strip()

        submitted_version = (
            cleaned_data.get(
                'version'
            )
        )

        sheet = self.salary_sheet

        if sheet:
            if sheet.status == 'approved':
                raise forms.ValidationError(
                    'Approved salary cannot be '
                    'reviewed again until unlocked.'
                )

            if (
                submitted_version is not None
                and submitted_version
                != sheet.version
            ):
                raise forms.ValidationError(
                    (
                        'This salary was changed by '
                        'another user. Refresh the '
                        'page before approving.'
                    )
                )

            if (
                sheet.attendance_review_status
                != 'approved'
            ):
                raise forms.ValidationError(
                    'Attendance must be approved '
                    'before salary calculation review.'
                )

            if sheet.is_recalculation_required:
                raise forms.ValidationError(
                    'Salary requires recalculation '
                    'before review.'
                )

            if (
                action == 'approve'
                and sheet.calculation_review_status
                not in [
                    'ready',
                    'exception',
                    'approved',
                ]
            ):
                raise forms.ValidationError(
                    'Salary calculation is not ready '
                    'for Admin review.'
                )

        if (
            action == 'reject'
            and not reason
        ):
            self.add_error(
                'reason',
                (
                    'Reason is required when '
                    'rejecting salary calculation.'
                ),
            )

        if action == 'approve':
            cleaned_data[
                'reason'
            ] = ''

        return cleaned_data


# ============================================================
# BULK SALARY CALCULATION APPROVAL
# ============================================================

class SalaryBulkCalculationApprovalForm(
    forms.Form
):
    year = forms.IntegerField(
        min_value=2000,
        max_value=2100,
    )

    month = forms.IntegerField(
        min_value=1,
        max_value=12,
    )

    salary_ids = forms.CharField(
        required=False,
        widget=forms.HiddenInput(),
    )

    confirmation = forms.BooleanField(
        required=True,
        error_messages={
            'required': (
                'You must confirm salary '
                'calculation approval.'
            ),
        },
    )


# ============================================================
# FINAL SALARY APPROVAL
# ============================================================

class SalaryFinalApprovalForm(forms.Form):
    version = forms.IntegerField(
        required=False,
        widget=forms.HiddenInput(),
    )

    confirmation = forms.BooleanField(
        required=True,
        error_messages={
            'required': (
                'You must confirm final '
                'salary approval.'
            ),
        },
    )

    def __init__(
        self,
        *args,
        **kwargs,
    ):
        self.salary_sheet = kwargs.pop(
            'salary_sheet',
            None,
        )

        super().__init__(
            *args,
            **kwargs,
        )

        if (
            self.salary_sheet
            and self.salary_sheet.pk
        ):
            self.fields[
                'version'
            ].initial = (
                self.salary_sheet.version
            )

    def clean(self):
        cleaned_data = super().clean()

        sheet = self.salary_sheet

        if not sheet:
            return cleaned_data

        submitted_version = (
            cleaned_data.get(
                'version'
            )
        )

        if (
            submitted_version is not None
            and submitted_version
            != sheet.version
        ):
            raise forms.ValidationError(
                (
                    'This salary was changed by '
                    'another user. Refresh before '
                    'approving.'
                )
            )

        if sheet.status == 'approved':
            raise forms.ValidationError(
                'This salary is already approved.'
            )

        if (
            sheet.attendance_review_status
            != 'approved'
        ):
            raise forms.ValidationError(
                'Attendance approval is required '
                'before final salary approval.'
            )

        if (
            sheet.calculation_review_status
            != 'approved'
        ):
            raise forms.ValidationError(
                'Salary calculation approval is '
                'required before final salary approval.'
            )

        if sheet.is_recalculation_required:
            raise forms.ValidationError(
                'Salary requires recalculation '
                'before final approval.'
            )

        if sheet.final_salary < 0:
            raise forms.ValidationError(
                'Final salary cannot be negative.'
            )

        return cleaned_data


# ============================================================
# BULK FINAL SALARY APPROVAL
# ============================================================

class SalaryBulkFinalApprovalForm(forms.Form):
    year = forms.IntegerField(
        min_value=2000,
        max_value=2100,
    )

    month = forms.IntegerField(
        min_value=1,
        max_value=12,
    )

    salary_ids = forms.CharField(
        required=False,
        widget=forms.HiddenInput(),
    )

    confirmation = forms.BooleanField(
        required=True,
        error_messages={
            'required': (
                'You must confirm final '
                'salary approval.'
            ),
        },
    )


# ============================================================
# SALARY ADJUSTMENT
# ============================================================

class SalaryAdjustmentForm(forms.ModelForm):
    class Meta:
        model = SalaryAdjustment

        fields = [
            'adjustment_type',
            'amount',
            'reason',
        ]

        widgets = {
            'adjustment_type': (
                forms.Select(
                    attrs={
                        'class': (
                            'form-control '
                            'salary-control'
                        ),
                    }
                )
            ),

            'amount': (
                forms.NumberInput(
                    attrs={
                        'class': (
                            'form-control '
                            'salary-control'
                        ),
                        'step': '0.01',
                        'min': '0',
                        'placeholder': (
                            'Enter amount'
                        ),
                    }
                )
            ),

            'reason': (
                forms.Textarea(
                    attrs={
                        'class': (
                            'form-control '
                            'salary-control'
                        ),
                        'rows': 4,
                        'placeholder': (
                            'Write reason for this '
                            'deduction or bonus'
                        ),
                    }
                )
            ),
        }

    def __init__(
        self,
        *args,
        **kwargs,
    ):
        self.salary_sheet = kwargs.pop(
            'salary_sheet',
            None,
        )

        super().__init__(
            *args,
            **kwargs,
        )

    def clean_amount(self):
        amount = self.cleaned_data.get(
            'amount'
        )

        if (
            amount is None
            or amount <= 0
        ):
            raise forms.ValidationError(
                'Amount must be greater than 0.'
            )

        return amount

    def clean_reason(self):
        reason = (
            self.cleaned_data.get(
                'reason',
                '',
            )
            .strip()
        )

        if not reason:
            raise forms.ValidationError(
                'Reason is required.'
            )

        return reason

    def clean(self):
        cleaned_data = super().clean()

        sheet = self.salary_sheet

        if (
            sheet
            and sheet.status == 'approved'
        ):
            raise forms.ValidationError(
                'Approved salary cannot be adjusted. '
                'Unlock the salary first.'
            )

        return cleaned_data


# ============================================================
# PAYROLL BATCH FINAL APPROVAL
# ============================================================

class PayrollBatchApprovalForm(forms.Form):
    confirmation = forms.BooleanField(
        required=True,
        error_messages={
            'required': (
                'You must confirm monthly '
                'payroll approval.'
            ),
        },
    )

    version = forms.IntegerField(
        required=False,
        widget=forms.HiddenInput(),
    )

    def __init__(
        self,
        *args,
        **kwargs,
    ):
        self.batch = kwargs.pop(
            'batch',
            None,
        )

        super().__init__(
            *args,
            **kwargs,
        )

        if (
            self.batch
            and self.batch.pk
        ):
            self.fields[
                'version'
            ].initial = (
                self.batch.version
            )

    def clean(self):
        cleaned_data = super().clean()

        batch = self.batch

        if not batch:
            return cleaned_data

        submitted_version = (
            cleaned_data.get(
                'version'
            )
        )

        if (
            submitted_version is not None
            and submitted_version
            != batch.version
        ):
            raise forms.ValidationError(
                (
                    'This payroll batch was changed '
                    'by another user. Refresh before '
                    'approving.'
                )
            )

        if batch.status == 'closed':
            raise forms.ValidationError(
                'Closed payroll cannot be approved.'
            )

        if batch.status in [
            'approved',
            'wallet_posted',
        ]:
            raise forms.ValidationError(
                'This payroll batch is already approved.'
            )

        return cleaned_data


# ============================================================
# WALLET POSTING CONFIRMATION
# ============================================================

class PayrollWalletPostingForm(forms.Form):
    confirmation = forms.BooleanField(
        required=True,
        error_messages={
            'required': (
                'You must confirm wallet posting.'
            ),
        },
    )

    version = forms.IntegerField(
        required=False,
        widget=forms.HiddenInput(),
    )

    def __init__(
        self,
        *args,
        **kwargs,
    ):
        self.batch = kwargs.pop(
            'batch',
            None,
        )

        super().__init__(
            *args,
            **kwargs,
        )

        if (
            self.batch
            and self.batch.pk
        ):
            self.fields[
                'version'
            ].initial = (
                self.batch.version
            )

    def clean(self):
        cleaned_data = super().clean()

        batch = self.batch

        if not batch:
            return cleaned_data

        submitted_version = (
            cleaned_data.get(
                'version'
            )
        )

        if (
            submitted_version is not None
            and submitted_version
            != batch.version
        ):
            raise forms.ValidationError(
                (
                    'This payroll batch was changed '
                    'by another user. Refresh before '
                    'posting wallets.'
                )
            )

        if batch.status != 'approved':
            raise forms.ValidationError(
                'Payroll must be finally approved '
                'before wallet posting.'
            )

        return cleaned_data


# ============================================================
# PAYROLL CLOSE
# ============================================================

class PayrollBatchCloseForm(forms.Form):
    confirmation = forms.BooleanField(
        required=True,
        error_messages={
            'required': (
                'You must confirm payroll closing.'
            ),
        },
    )

    close_note = forms.CharField(
        required=False,
        widget=forms.Textarea(
            attrs={
                'class': (
                    'form-control '
                    'salary-control'
                ),
                'rows': 3,
                'placeholder': (
                    'Optional payroll closing note'
                ),
            }
        ),
    )

    def __init__(
        self,
        *args,
        **kwargs,
    ):
        self.batch = kwargs.pop(
            'batch',
            None,
        )

        super().__init__(
            *args,
            **kwargs,
        )

    def clean(self):
        cleaned_data = super().clean()

        batch = self.batch

        if not batch:
            return cleaned_data

        if batch.status == 'closed':
            raise forms.ValidationError(
                'Payroll batch is already closed.'
            )

        if batch.status != 'wallet_posted':
            raise forms.ValidationError(
                'Wallet posting must be completed '
                'before closing payroll.'
            )

        return cleaned_data


# ============================================================
# PAYROLL REOPEN
# ============================================================

class PayrollBatchReopenForm(forms.Form):
    reopen_reason = forms.CharField(
        widget=forms.Textarea(
            attrs={
                'class': (
                    'form-control '
                    'salary-control'
                ),
                'rows': 4,
                'placeholder': (
                    'Write reason for reopening '
                    'this payroll month'
                ),
            }
        ),
    )

    def __init__(
        self,
        *args,
        **kwargs,
    ):
        self.batch = kwargs.pop(
            'batch',
            None,
        )

        super().__init__(
            *args,
            **kwargs,
        )

    def clean_reopen_reason(self):
        reason = (
            self.cleaned_data.get(
                'reopen_reason',
                '',
            )
            .strip()
        )

        if not reason:
            raise forms.ValidationError(
                'Reopen reason is required.'
            )

        return reason

    def clean(self):
        cleaned_data = super().clean()

        if (
            self.batch
            and self.batch.status
            != 'closed'
        ):
            raise forms.ValidationError(
                'Only closed payroll can be reopened.'
            )

        return cleaned_data


# ============================================================
# EMPLOYEE WALLET TRANSACTION
# ============================================================

class EmployeeWalletTransactionForm(forms.Form):
    TRANSACTION_TYPE_CHOICES = [
        (
            'external_deposit',
            (
                'External Deposit - '
                'employee gives money to admin'
            ),
        ),
        (
            'cash_payment',
            (
                'Cash Payment - '
                'admin gives money to employee'
            ),
        ),
        (
            'advance_payment',
            (
                'Advance Payment - '
                'admin gives advance money'
            ),
        ),
        (
            'manual_credit',
            (
                'Manual Credit - '
                'employee wallet only'
            ),
        ),
        (
            'manual_debit',
            (
                'Manual Debit - '
                'employee wallet only'
            ),
        ),
        (
            'correction_credit',
            'Correction Credit',
        ),
        (
            'correction_debit',
            'Correction Debit',
        ),
    ]

    employee = forms.ModelChoiceField(
        queryset=User.objects.none(),
        widget=forms.Select(
            attrs={
                'class': (
                    'form-control '
                    'salary-control'
                ),
            }
        ),
    )

    transaction_type = forms.ChoiceField(
        choices=TRANSACTION_TYPE_CHOICES,
        widget=forms.Select(
            attrs={
                'class': (
                    'form-control '
                    'salary-control'
                ),
            }
        ),
    )

    amount = forms.DecimalField(
        max_digits=14,
        decimal_places=2,
        min_value=Decimal('0.01'),
        widget=forms.NumberInput(
            attrs={
                'class': (
                    'form-control '
                    'salary-control'
                ),
                'step': '0.01',
                'min': '0.01',
                'placeholder': (
                    'Enter amount'
                ),
            }
        ),
    )

    comment = forms.CharField(
        widget=forms.Textarea(
            attrs={
                'class': (
                    'form-control '
                    'salary-control'
                ),
                'rows': 3,
                'placeholder': (
                    'Write comment / reason'
                ),
            }
        ),
    )

    def __init__(
        self,
        *args,
        **kwargs,
    ):
        employee = kwargs.pop(
            'employee',
            None,
        )

        super().__init__(
            *args,
            **kwargs,
        )

        queryset = get_employee_queryset()

        if employee:
            queryset = queryset.filter(
                id=employee.id
            )

            self.fields[
                'employee'
            ].initial = employee

        self.fields[
            'employee'
        ].queryset = queryset

        self.fields[
            'employee'
        ].label_from_instance = (
            get_employee_display_label
        )

    def clean_comment(self):
        comment = (
            self.cleaned_data.get(
                'comment',
                '',
            )
            .strip()
        )

        if not comment:
            raise forms.ValidationError(
                'Comment is required.'
            )

        return comment


# ============================================================
# COMPANY WALLET TRANSACTION
# ============================================================

class CompanyWalletTransactionForm(forms.Form):
    TRANSACTION_TYPE_CHOICES = [
        (
            'manual_cash_in',
            'Manual Cash In',
        ),
        (
            'manual_cash_out',
            'Manual Cash Out',
        ),
        (
            'correction_in',
            'Correction In',
        ),
        (
            'correction_out',
            'Correction Out',
        ),
    ]

    transaction_type = forms.ChoiceField(
        choices=TRANSACTION_TYPE_CHOICES,
        widget=forms.Select(
            attrs={
                'class': (
                    'form-control '
                    'salary-control'
                ),
            }
        ),
    )

    amount = forms.DecimalField(
        max_digits=16,
        decimal_places=2,
        min_value=Decimal('0.01'),
        widget=forms.NumberInput(
            attrs={
                'class': (
                    'form-control '
                    'salary-control'
                ),
                'step': '0.01',
                'min': '0.01',
                'placeholder': (
                    'Enter amount'
                ),
            }
        ),
    )

    comment = forms.CharField(
        widget=forms.Textarea(
            attrs={
                'class': (
                    'form-control '
                    'salary-control'
                ),
                'rows': 3,
                'placeholder': (
                    'Write company cash '
                    'comment / reason'
                ),
            }
        ),
    )

    def clean_comment(self):
        comment = (
            self.cleaned_data.get(
                'comment',
                '',
            )
            .strip()
        )

        if not comment:
            raise forms.ValidationError(
                'Comment is required.'
            )

        return comment


# ============================================================
# SALARY UNLOCK
# ============================================================

class SalaryUnlockForm(forms.Form):
    unlock_reason = forms.CharField(
        widget=forms.Textarea(
            attrs={
                'class': (
                    'form-control '
                    'salary-control'
                ),
                'rows': 3,
                'placeholder': (
                    'Write unlock reason'
                ),
            }
        ),
    )

    def clean_unlock_reason(self):
        reason = (
            self.cleaned_data.get(
                'unlock_reason',
                '',
            )
            .strip()
        )

        if not reason:
            raise forms.ValidationError(
                'Unlock reason is required.'
            )

        return reason


# ============================================================
# SALARY DELETE
# ============================================================

class SalaryDeleteForm(forms.Form):
    deleted_note = forms.CharField(
        widget=forms.Textarea(
            attrs={
                'class': (
                    'form-control '
                    'salary-control'
                ),
                'rows': 3,
                'placeholder': (
                    'Write delete reason'
                ),
            }
        ),
    )

    def clean_deleted_note(self):
        note = (
            self.cleaned_data.get(
                'deleted_note',
                '',
            )
            .strip()
        )

        if not note:
            raise forms.ValidationError(
                'Delete reason is required.'
            )

        return note


# ============================================================
# PAYROLL / SALARY REPORT FILTER
# ============================================================

class SalaryReportFilterForm(forms.Form):
    year = forms.IntegerField(
        required=False,
        min_value=2000,
        max_value=2100,
        widget=forms.NumberInput(
            attrs={
                'class': (
                    'form-control '
                    'salary-control'
                ),
                'placeholder': 'Year',
            }
        ),
    )

    month = forms.ChoiceField(
        required=False,
        choices=[
            (
                '',
                'All Months',
            ),
            *MONTH_CHOICES,
        ],
        widget=forms.Select(
            attrs={
                'class': (
                    'form-control '
                    'salary-control'
                ),
            }
        ),
    )

    employee = forms.ModelChoiceField(
        queryset=User.objects.none(),
        required=False,
        empty_label='All employees',
        widget=forms.Select(
            attrs={
                'class': (
                    'form-control '
                    'salary-control'
                ),
            }
        ),
    )

    status = forms.ChoiceField(
        required=False,
        choices=[
            (
                '',
                'All Salary Status',
            ),
            (
                'draft',
                'Draft',
            ),
            (
                'approved',
                'Approved',
            ),
        ],
        widget=forms.Select(
            attrs={
                'class': (
                    'form-control '
                    'salary-control'
                ),
            }
        ),
    )

    attendance_status = forms.ChoiceField(
        required=False,
        choices=[
            (
                '',
                'All Attendance Status',
            ),
            *MonthlySalarySheet
            .ATTENDANCE_REVIEW_STATUS_CHOICES,
        ],
        widget=forms.Select(
            attrs={
                'class': (
                    'form-control '
                    'salary-control'
                ),
            }
        ),
    )

    calculation_status = forms.ChoiceField(
        required=False,
        choices=[
            (
                '',
                'All Review Status',
            ),
            *MonthlySalarySheet
            .CALCULATION_REVIEW_STATUS_CHOICES,
        ],
        widget=forms.Select(
            attrs={
                'class': (
                    'form-control '
                    'salary-control'
                ),
            }
        ),
    )

    wallet_status = forms.ChoiceField(
        required=False,
        choices=[
            (
                '',
                'All Wallet Status',
            ),
            *MonthlySalarySheet
            .WALLET_STATUS_CHOICES,
        ],
        widget=forms.Select(
            attrs={
                'class': (
                    'form-control '
                    'salary-control'
                ),
            }
        ),
    )

    # --------------------------------------------------------
    # BACKWARD-COMPATIBLE FACTORY FILTERS
    #
    # Keep the existing fields so old report views/templates
    # continue working until we inspect the actual Factory model
    # integration inside views.py.
    # --------------------------------------------------------

    factory_category = forms.ChoiceField(
        required=False,
        choices=[
            (
                '',
                'All Factory',
            ),
            (
                'rice_factory',
                'Rice Factory',
            ),
            (
                'oil_factory',
                'Oil Factory',
            ),
        ],
        widget=forms.Select(
            attrs={
                'class': (
                    'form-control '
                    'salary-control'
                ),
            }
        ),
    )

    factory_no = forms.ChoiceField(
        required=False,
        choices=[
            (
                '',
                'All No',
            ),
            (
                '1',
                '1',
            ),
            (
                '2',
                '2',
            ),
            (
                '3',
                '3',
            ),
            (
                '4',
                '4',
            ),
            (
                '5',
                '5',
            ),
        ],
        widget=forms.Select(
            attrs={
                'class': (
                    'form-control '
                    'salary-control'
                ),
            }
        ),
    )

    def __init__(
        self,
        *args,
        **kwargs,
    ):
        super().__init__(
            *args,
            **kwargs,
        )

        self.fields[
            'employee'
        ].queryset = (
            get_employee_queryset()
        )

        self.fields[
            'employee'
        ].label_from_instance = (
            get_employee_display_label
        )


# ============================================================
# PAYROLL BATCH FILTER
# ============================================================

class PayrollBatchFilterForm(forms.Form):
    year = forms.IntegerField(
        required=False,
        min_value=2000,
        max_value=2100,
    )

    month = forms.ChoiceField(
        required=False,
        choices=[
            (
                '',
                'All Months',
            ),
            *MONTH_CHOICES,
        ],
    )

    status = forms.ChoiceField(
        required=False,
        choices=[
            (
                '',
                'All Batch Status',
            ),
            *PayrollBatch.STATUS_CHOICES,
        ],
    )