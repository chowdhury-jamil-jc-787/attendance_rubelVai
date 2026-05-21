from django import forms
from django.contrib.auth.models import User

from accounts.models import AttendanceUserMap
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
        super().__init__(*args, **kwargs)

        mapped_user_ids = (
            AttendanceUserMap.objects
            .filter(user__isnull=False)
            .values_list('user_id', flat=True)
        )

        self.fields['employee'].queryset = (
            User.objects
            .filter(id__in=mapped_user_ids, is_active=True)
            .order_by('first_name', 'username')
        )

        self.fields['employee'].label_from_instance = self.employee_label

    def employee_label(self, obj):
        attendance_map = getattr(obj, 'attendance_map', None)
        profile = getattr(obj, 'profile', None)

        display_name = (
            obj.get_full_name()
            or obj.first_name
            or obj.username
        )

        enrollid = attendance_map.enrollid if attendance_map else obj.id
        machine_name = attendance_map.machine_name if attendance_map else ''

        factory_text = ''
        if profile and profile.factory_category:
            try:
                factory_text = profile.get_factory_category_display()
            except Exception:
                factory_text = str(profile.factory_category).replace('_', ' ').title()

            if profile.factory_no:
                factory_text = f'{factory_text} {profile.factory_no}'

        label_parts = [
            display_name,
            f'Enroll ID: {enrollid}',
        ]

        if machine_name:
            label_parts.append(machine_name)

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
            .select_related('employee_salary')
            .order_by('first_name', 'username')
        )

        self.fields['employee'].label_from_instance = self.employee_label

    def employee_label(self, obj):
        display_name = obj.get_full_name() or obj.first_name or obj.username
        salary = getattr(obj, 'employee_salary', None)
        salary_text = salary.monthly_salary if salary else 0
        return f'{display_name} | Salary: {salary_text}'


class SalarySuggestionOverrideForm(forms.ModelForm):
    class Meta:
        model = MonthlySalarySheet
        fields = [
            'admin_absent_deduct_days',
            'admin_leave_deduct_days',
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
            'admin_less_work_deduction': forms.NumberInput(attrs={
                'class': 'form-control salary-control',
                'step': '0.01',
                'min': '0',
                'placeholder': 'Less work deduction amount',
            }),
            'admin_override_reason': forms.Textarea(attrs={
                'class': 'form-control salary-control',
                'rows': 3,
                'placeholder': 'Reason required when applying or changing suggested deductions',
            }),
        }

    def __init__(self, *args, **kwargs):
        self.salary_sheet = kwargs.pop('salary_sheet', None)
        super().__init__(*args, **kwargs)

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

    def clean_admin_less_work_deduction(self):
        value = self.cleaned_data.get('admin_less_work_deduction') or 0

        if value < 0:
            raise forms.ValidationError('Less work deduction cannot be negative.')

        return value

    def clean(self):
        cleaned_data = super().clean()

        absent_days = cleaned_data.get('admin_absent_deduct_days') or 0
        leave_days = cleaned_data.get('admin_leave_deduct_days') or 0
        less_work_deduction = cleaned_data.get('admin_less_work_deduction') or 0
        reason = (cleaned_data.get('admin_override_reason') or '').strip()

        has_override = (
            absent_days > 0
            or leave_days > 0
            or less_work_deduction > 0
        )

        if has_override and not reason:
            self.add_error(
                'admin_override_reason',
                'Reason is required when applying deduction override.'
            )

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

    def clean(self):
        cleaned_data = super().clean()

        manual_final_salary = cleaned_data.get('manual_final_salary')
        reason = (cleaned_data.get('manual_final_salary_reason') or '').strip()

        if manual_final_salary is not None and not reason:
            self.add_error(
                'manual_final_salary_reason',
                'Reason is required when final salary is manually changed.'
            )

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