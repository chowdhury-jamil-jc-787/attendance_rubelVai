from decimal import Decimal

from django import forms
from django.contrib.auth.models import User

from .models import (
    EmployeeSalary,
    MonthlySalarySheet,
    SalaryAdjustment,
)


class EmployeeSalaryForm(forms.ModelForm):
    class Meta:
        model = EmployeeSalary
        fields = [
            'employee',
            'monthly_salary',
            'is_active',
        ]
        widgets = {
            'employee': forms.Select(attrs={
                'class': 'form-control salary-control',
            }),
            'monthly_salary': forms.NumberInput(attrs={
                'class': 'form-control salary-control',
                'step': '0.01',
                'min': '0',
                'placeholder': 'Enter fixed monthly salary',
            }),
            'is_active': forms.CheckboxInput(attrs={
                'class': 'salary-switch-input',
            }),
        }

    def __init__(self, *args, **kwargs):
        self.is_update = kwargs.pop('is_update', False)
        super().__init__(*args, **kwargs)

        mapped_user_ids = []

        try:
            mapped_user_ids = list(
                User.objects
                .filter(attendance_map__isnull=False)
                .values_list('id', flat=True)
            )
        except Exception:
            mapped_user_ids = list(
                User.objects
                .filter(is_active=True)
                .values_list('id', flat=True)
            )

        qs = (
            User.objects
            .filter(id__in=mapped_user_ids, is_active=True)
            .select_related('profile', 'attendance_map')
            .order_by('first_name', 'username')
        )

        if self.instance and self.instance.pk:
            qs = qs.filter(id=self.instance.employee_id)
            self.fields['employee'].disabled = True
            self.fields['employee'].required = False
            self.fields['employee'].help_text = 'Employee cannot be changed after salary setup is created.'
        else:
            existing_salary_user_ids = (
                EmployeeSalary.objects
                .values_list('employee_id', flat=True)
            )
            qs = qs.exclude(id__in=existing_salary_user_ids)

        self.fields['employee'].queryset = qs
        self.fields['employee'].label_from_instance = self.employee_label

    def clean_employee(self):
        if self.instance and self.instance.pk:
            return self.instance.employee

        employee = self.cleaned_data.get('employee')

        if not employee:
            raise forms.ValidationError('Employee is required.')

        if EmployeeSalary.objects.filter(employee=employee).exists():
            raise forms.ValidationError('This employee already has salary setup.')

        return employee

    def clean_monthly_salary(self):
        monthly_salary = self.cleaned_data.get('monthly_salary') or Decimal('0.00')

        if monthly_salary <= 0:
            raise forms.ValidationError('Monthly salary must be greater than 0.')

        return monthly_salary

    def employee_label(self, obj):
        profile = getattr(obj, 'profile', None)
        attendance_map = getattr(obj, 'attendance_map', None)

        display_name = obj.get_full_name() or obj.first_name or obj.username

        enrollid = '-'
        machine_name = ''

        if profile and getattr(profile, 'enrollid', None):
            enrollid = profile.enrollid
            machine_name = profile.machine_name or ''
        elif attendance_map:
            enrollid = attendance_map.enrollid
            machine_name = attendance_map.machine_name or ''

        factory_text = ''
        if profile and getattr(profile, 'factory_display_name', None):
            factory_text = profile.factory_display_name
        elif profile and getattr(profile, 'factory_category', None):
            try:
                factory_text = profile.get_factory_category_display()
            except Exception:
                factory_text = str(profile.factory_category).replace('_', ' ').title()

            if getattr(profile, 'factory_no', None):
                factory_text = f'{factory_text} {profile.factory_no}'

        label_parts = [
            display_name,
            f'Username: {obj.username}',
            f'Enroll ID: {enrollid}',
        ]

        if machine_name:
            label_parts.append(f'Machine: {machine_name}')

        if factory_text:
            label_parts.append(factory_text)

        return ' | '.join(label_parts)


class SalaryGenerateForm(forms.Form):
    year = forms.IntegerField(
        min_value=2000,
        max_value=2100,
        widget=forms.NumberInput(attrs={
            'class': 'form-control salary-control',
            'placeholder': 'Year',
        })
    )

    month = forms.ChoiceField(
        choices=[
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
        ],
        widget=forms.Select(attrs={
            'class': 'form-control salary-control',
        })
    )

    employee = forms.ModelChoiceField(
        queryset=User.objects.none(),
        required=False,
        empty_label='All employees with salary setup',
        widget=forms.Select(attrs={
            'class': 'form-control salary-control',
        })
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields['employee'].queryset = (
            User.objects
            .filter(employee_salary__is_active=True)
            .select_related('employee_salary', 'profile', 'attendance_map')
            .order_by('first_name', 'username')
        )

        self.fields['employee'].label_from_instance = self.employee_label

    def employee_label(self, obj):
        display_name = obj.get_full_name() or obj.first_name or obj.username
        salary = getattr(obj, 'employee_salary', None)
        salary_text = salary.monthly_salary if salary else 0

        profile = getattr(obj, 'profile', None)
        factory_text = ''

        if profile and getattr(profile, 'factory_display_name', None):
            factory_text = profile.factory_display_name

        if factory_text:
            return f'{display_name} | {factory_text} | Salary: {salary_text}'

        return f'{display_name} | Salary: {salary_text}'


class SalarySuggestionOverrideForm(forms.ModelForm):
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
            'admin_absent_deduct_days': forms.NumberInput(attrs={
                'class': 'form-control salary-control',
                'min': '0',
                'placeholder': 'Absent days to deduct',
            }),
            'admin_leave_deduct_days': forms.NumberInput(attrs={
                'class': 'form-control salary-control',
                'min': '0',
                'placeholder': 'Leave days to deduct',
            }),
            'admin_late_deduction': forms.NumberInput(attrs={
                'class': 'form-control salary-control',
                'step': '0.01',
                'min': '0',
                'placeholder': 'Late deduction amount',
            }),
            'admin_early_out_deduction': forms.NumberInput(attrs={
                'class': 'form-control salary-control',
                'step': '0.01',
                'min': '0',
                'placeholder': 'Early out deduction amount',
            }),
            'admin_less_work_deduction': forms.NumberInput(attrs={
                'class': 'form-control salary-control',
                'step': '0.01',
                'min': '0',
                'placeholder': 'Less work deduction amount',
            }),
            'admin_override_reason': forms.Textarea(attrs={
                'class': 'form-control salary-control',
                'rows': 3,
                'placeholder': 'Reason required only if any deduction is applied',
            }),
        }

    def __init__(self, *args, **kwargs):
        self.salary_sheet = kwargs.pop('salary_sheet', None)
        super().__init__(*args, **kwargs)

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
                self.fields[field_name].required = False

        default_zero_fields = [
            'admin_absent_deduct_days',
            'admin_leave_deduct_days',
            'admin_late_deduction',
            'admin_early_out_deduction',
            'admin_less_work_deduction',
        ]

        for field_name in default_zero_fields:
            if field_name in self.fields:
                self.fields[field_name].initial = 0

    def clean_admin_absent_deduct_days(self):
        value = self.cleaned_data.get('admin_absent_deduct_days') or 0

        if value < 0:
            raise forms.ValidationError('Absent deduct days cannot be negative.')

        if self.salary_sheet and value > self.salary_sheet.absent_days:
            raise forms.ValidationError(
                f'Absent deduct days cannot be more than system absent days ({self.salary_sheet.absent_days}).'
            )

        return value

    def clean_admin_leave_deduct_days(self):
        value = self.cleaned_data.get('admin_leave_deduct_days') or 0

        if value < 0:
            raise forms.ValidationError('Leave deduct days cannot be negative.')

        if self.salary_sheet and value > self.salary_sheet.leave_days:
            raise forms.ValidationError(
                f'Leave deduct days cannot be more than system leave days ({self.salary_sheet.leave_days}).'
            )

        return value

    def clean_admin_late_deduction(self):
        value = self.cleaned_data.get('admin_late_deduction') or Decimal('0.00')

        if value < 0:
            raise forms.ValidationError('Late deduction cannot be negative.')

        return value

    def clean_admin_early_out_deduction(self):
        value = self.cleaned_data.get('admin_early_out_deduction') or Decimal('0.00')

        if value < 0:
            raise forms.ValidationError('Early out deduction cannot be negative.')

        return value

    def clean_admin_less_work_deduction(self):
        value = self.cleaned_data.get('admin_less_work_deduction') or Decimal('0.00')

        if value < 0:
            raise forms.ValidationError('Less work deduction cannot be negative.')

        return value

    def clean(self):
        cleaned_data = super().clean()

        absent_days = cleaned_data.get('admin_absent_deduct_days') or 0
        leave_days = cleaned_data.get('admin_leave_deduct_days') or 0
        late_deduction = cleaned_data.get('admin_late_deduction') or Decimal('0.00')
        early_out_deduction = cleaned_data.get('admin_early_out_deduction') or Decimal('0.00')
        less_work_deduction = cleaned_data.get('admin_less_work_deduction') or Decimal('0.00')
        reason = (cleaned_data.get('admin_override_reason') or '').strip()

        has_override = (
            absent_days > 0
            or leave_days > 0
            or late_deduction > 0
            or early_out_deduction > 0
            or less_work_deduction > 0
        )

        if has_override and not reason:
            self.add_error(
                'admin_override_reason',
                'Reason is required when applying deduction override.'
            )

        if not has_override:
            cleaned_data['admin_override_reason'] = ''

        return cleaned_data


class SalaryFinalSalaryForm(forms.ModelForm):
    class Meta:
        model = MonthlySalarySheet
        fields = [
            'manual_final_salary',
            'manual_final_salary_reason',
        ]
        widgets = {
            'manual_final_salary': forms.NumberInput(attrs={
                'class': 'form-control salary-control',
                'step': '0.01',
                'min': '0',
                'placeholder': 'Leave empty to use calculated final salary',
            }),
            'manual_final_salary_reason': forms.Textarea(attrs={
                'class': 'form-control salary-control',
                'rows': 3,
                'placeholder': 'Reason is required if you manually change final salary',
            }),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields['manual_final_salary'].required = False
        self.fields['manual_final_salary_reason'].required = False

    def clean_manual_final_salary(self):
        value = self.cleaned_data.get('manual_final_salary')

        if value is not None and value < 0:
            raise forms.ValidationError('Manual final salary cannot be negative.')

        return value

    def clean(self):
        cleaned_data = super().clean()

        manual_final_salary = cleaned_data.get('manual_final_salary')
        reason = (cleaned_data.get('manual_final_salary_reason') or '').strip()

        if manual_final_salary is not None and not reason:
            self.add_error(
                'manual_final_salary_reason',
                'Reason is required when final salary is manually changed.'
            )

        if manual_final_salary is None:
            cleaned_data['manual_final_salary_reason'] = ''

        return cleaned_data


class SalaryAdjustmentForm(forms.ModelForm):
    class Meta:
        model = SalaryAdjustment
        fields = [
            'adjustment_type',
            'amount',
            'reason',
        ]
        widgets = {
            'adjustment_type': forms.Select(attrs={
                'class': 'form-control salary-control',
            }),
            'amount': forms.NumberInput(attrs={
                'class': 'form-control salary-control',
                'step': '0.01',
                'min': '0',
                'placeholder': 'Enter amount',
            }),
            'reason': forms.Textarea(attrs={
                'class': 'form-control salary-control',
                'rows': 4,
                'placeholder': 'Write reason for this deduction or bonus',
            }),
        }

    def clean_amount(self):
        amount = self.cleaned_data.get('amount')

        if amount is None or amount <= 0:
            raise forms.ValidationError('Amount must be greater than 0.')

        return amount

    def clean_reason(self):
        reason = self.cleaned_data.get('reason', '').strip()

        if not reason:
            raise forms.ValidationError('Reason is required.')

        return reason


class EmployeeWalletTransactionForm(forms.Form):
    TRANSACTION_TYPE_CHOICES = [
        ('external_deposit', 'External Deposit - employee gives money to admin'),
        ('cash_payment', 'Cash Payment - admin gives money to employee'),
        ('advance_payment', 'Advance Payment - admin gives advance money'),
        ('manual_credit', 'Manual Credit - employee wallet only'),
        ('manual_debit', 'Manual Debit - employee wallet only'),
        ('correction_credit', 'Correction Credit'),
        ('correction_debit', 'Correction Debit'),
    ]

    employee = forms.ModelChoiceField(
        queryset=User.objects.none(),
        widget=forms.Select(attrs={
            'class': 'form-control salary-control',
        })
    )

    transaction_type = forms.ChoiceField(
        choices=TRANSACTION_TYPE_CHOICES,
        widget=forms.Select(attrs={
            'class': 'form-control salary-control',
        })
    )

    amount = forms.DecimalField(
        max_digits=14,
        decimal_places=2,
        min_value=Decimal('0.01'),
        widget=forms.NumberInput(attrs={
            'class': 'form-control salary-control',
            'step': '0.01',
            'min': '0.01',
            'placeholder': 'Enter amount',
        })
    )

    comment = forms.CharField(
        widget=forms.Textarea(attrs={
            'class': 'form-control salary-control',
            'rows': 3,
            'placeholder': 'Write comment / reason',
        })
    )

    def __init__(self, *args, **kwargs):
        employee = kwargs.pop('employee', None)
        super().__init__(*args, **kwargs)

        qs = (
            User.objects
            .filter(is_active=True)
            .filter(attendance_map__isnull=False)
            .select_related('profile', 'attendance_map')
            .order_by('first_name', 'username')
        )

        if employee:
            qs = qs.filter(id=employee.id)
            self.fields['employee'].initial = employee

        self.fields['employee'].queryset = qs
        self.fields['employee'].label_from_instance = self.employee_label

    def employee_label(self, obj):
        profile = getattr(obj, 'profile', None)
        attendance_map = getattr(obj, 'attendance_map', None)

        display_name = obj.get_full_name() or obj.first_name or obj.username

        enrollid = '-'
        if profile and getattr(profile, 'enrollid', None):
            enrollid = profile.enrollid
        elif attendance_map:
            enrollid = attendance_map.enrollid

        factory_text = profile.factory_display_name if profile else ''

        if factory_text:
            return f'{display_name} | Enroll ID: {enrollid} | {factory_text}'

        return f'{display_name} | Enroll ID: {enrollid}'

    def clean_comment(self):
        comment = self.cleaned_data.get('comment', '').strip()

        if not comment:
            raise forms.ValidationError('Comment is required.')

        return comment


class CompanyWalletTransactionForm(forms.Form):
    TRANSACTION_TYPE_CHOICES = [
        ('manual_cash_in', 'Manual Cash In'),
        ('manual_cash_out', 'Manual Cash Out'),
        ('correction_in', 'Correction In'),
        ('correction_out', 'Correction Out'),
    ]

    transaction_type = forms.ChoiceField(
        choices=TRANSACTION_TYPE_CHOICES,
        widget=forms.Select(attrs={
            'class': 'form-control salary-control',
        })
    )

    amount = forms.DecimalField(
        max_digits=16,
        decimal_places=2,
        min_value=Decimal('0.01'),
        widget=forms.NumberInput(attrs={
            'class': 'form-control salary-control',
            'step': '0.01',
            'min': '0.01',
            'placeholder': 'Enter amount',
        })
    )

    comment = forms.CharField(
        widget=forms.Textarea(attrs={
            'class': 'form-control salary-control',
            'rows': 3,
            'placeholder': 'Write company cash comment / reason',
        })
    )

    def clean_comment(self):
        comment = self.cleaned_data.get('comment', '').strip()

        if not comment:
            raise forms.ValidationError('Comment is required.')

        return comment


class SalaryUnlockForm(forms.Form):
    unlock_reason = forms.CharField(
        widget=forms.Textarea(attrs={
            'class': 'form-control salary-control',
            'rows': 3,
            'placeholder': 'Write unlock reason',
        })
    )

    def clean_unlock_reason(self):
        reason = self.cleaned_data.get('unlock_reason', '').strip()

        if not reason:
            raise forms.ValidationError('Unlock reason is required.')

        return reason


class SalaryDeleteForm(forms.Form):
    deleted_note = forms.CharField(
        widget=forms.Textarea(attrs={
            'class': 'form-control salary-control',
            'rows': 3,
            'placeholder': 'Write delete reason',
        })
    )

    def clean_deleted_note(self):
        note = self.cleaned_data.get('deleted_note', '').strip()

        if not note:
            raise forms.ValidationError('Delete reason is required.')

        return note


class SalaryReportFilterForm(forms.Form):
    year = forms.IntegerField(
        required=False,
        min_value=2000,
        max_value=2100,
        widget=forms.NumberInput(attrs={
            'class': 'form-control salary-control',
            'placeholder': 'Year',
        })
    )

    month = forms.ChoiceField(
        required=False,
        choices=[
            ('', 'All Months'),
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
        ],
        widget=forms.Select(attrs={
            'class': 'form-control salary-control',
        })
    )

    employee = forms.ModelChoiceField(
        queryset=User.objects.none(),
        required=False,
        empty_label='All employees',
        widget=forms.Select(attrs={
            'class': 'form-control salary-control',
        })
    )

    status = forms.ChoiceField(
        required=False,
        choices=[
            ('', 'All Status'),
            ('draft', 'Draft'),
            ('approved', 'Approved'),
        ],
        widget=forms.Select(attrs={
            'class': 'form-control salary-control',
        })
    )

    factory_category = forms.ChoiceField(
        required=False,
        choices=[
            ('', 'All Factory'),
            ('rice_factory', 'Rice Factory'),
            ('oil_factory', 'Oil Factory'),
        ],
        widget=forms.Select(attrs={
            'class': 'form-control salary-control',
        })
    )

    factory_no = forms.ChoiceField(
        required=False,
        choices=[
            ('', 'All No'),
            ('1', '1'),
            ('2', '2'),
            ('3', '3'),
            ('4', '4'),
            ('5', '5'),
        ],
        widget=forms.Select(attrs={
            'class': 'form-control salary-control',
        })
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields['employee'].queryset = (
            User.objects
            .filter(is_active=True)
            .filter(attendance_map__isnull=False)
            .select_related('profile', 'attendance_map')
            .order_by('first_name', 'username')
        )

        self.fields['employee'].label_from_instance = self.employee_label

    def employee_label(self, obj):
        profile = getattr(obj, 'profile', None)
        attendance_map = getattr(obj, 'attendance_map', None)

        display_name = obj.get_full_name() or obj.first_name or obj.username

        enrollid = '-'
        if profile and getattr(profile, 'enrollid', None):
            enrollid = profile.enrollid
        elif attendance_map:
            enrollid = attendance_map.enrollid

        factory_text = profile.factory_display_name if profile else ''

        if factory_text:
            return f'{display_name} | Enroll ID: {enrollid} | {factory_text}'

        return f'{display_name} | Enroll ID: {enrollid}'