from django import forms
from django.core.exceptions import ValidationError

from accounts.models import AttendanceUserMap
from shifts.models import Shift

from .models import (
    ShiftAssignment,
    ShiftAssignmentSuggestion,
)


class ShiftAssignmentForm(forms.ModelForm):
    is_active = forms.BooleanField(
        required=False,
        initial=True,
        label='Active',
        widget=forms.CheckboxInput(
            attrs={
                'class': 'custom-control-input',
            }
        ),
    )

    class Meta:
        model = ShiftAssignment

        fields = [
            'employee',
            'shift',
            'shift_date',
            'notes',
            'is_active',
        ]

        labels = {
            'employee': 'Employee',
            'shift': 'Temporary Shift',
            'shift_date': 'Assignment Date',
            'notes': 'Notes',
            'is_active': 'Active',
        }

        help_texts = {
            'employee': (
                'Select the employee whose shift will be changed '
                'for one specific date.'
            ),
            'shift': (
                'This shift will apply only on the selected date. '
                'The employee default shift will not be changed.'
            ),
            'shift_date': (
                'Select the exact date for this temporary shift assignment.'
            ),
        }

        widgets = {
            'employee': forms.Select(
                attrs={
                    'class': 'form-control',
                    'data-placeholder': 'Select employee',
                }
            ),
            'shift': forms.Select(
                attrs={
                    'class': 'form-control',
                    'data-placeholder': 'Select shift',
                }
            ),
            'shift_date': forms.DateInput(
                format='%Y-%m-%d',
                attrs={
                    'class': 'form-control',
                    'type': 'date',
                }
            ),
            'notes': forms.Textarea(
                attrs={
                    'class': 'form-control',
                    'rows': 3,
                    'maxlength': 255,
                    'placeholder': (
                        'Optional reason for the temporary shift change...'
                    ),
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields['employee'].queryset = (
            AttendanceUserMap.objects
            .select_related(
                'user',
                'user__profile',
                'user__profile__shift',
            )
            .filter(
                user__isnull=False,
                user__is_active=True,
            )
            .order_by(
                'machine_name',
                'user__first_name',
                'user__username',
                'enrollid',
            )
        )

        self.fields['shift'].queryset = (
            Shift.objects
            .filter(is_active=True)
            .order_by(
                'name',
                'category',
            )
        )

        self.fields['employee'].label_from_instance = (
            self.employee_label
        )

        self.fields['shift'].label_from_instance = (
            self.shift_label
        )

        self.fields['employee'].empty_label = (
            'Select employee'
        )

        self.fields['shift'].empty_label = (
            'Select temporary shift'
        )

        if (
            self.instance
            and self.instance.pk
            and self.instance.shift_date
        ):
            self.initial['shift_date'] = (
                self.instance.shift_date.strftime(
                    '%Y-%m-%d'
                )
            )

    @staticmethod
    def employee_label(obj):
        user = obj.user

        if user:
            employee_name = (
                user.get_full_name()
                or obj.machine_name
                or user.username
            )
        else:
            employee_name = (
                obj.machine_name
                or f'Employee {obj.enrollid}'
            )

        default_shift = None

        if user and hasattr(user, 'profile'):
            profile = user.profile

            if profile.shift:
                default_shift = str(
                    profile.shift
                )
            elif profile.shift_category:
                default_shift = (
                    profile
                    .get_shift_category_display()
                )

        label = (
            f'{employee_name} '
            f'(Enroll ID: {obj.enrollid})'
        )

        if default_shift:
            label += (
                f' - Default: {default_shift}'
            )

        return label

    @staticmethod
    def shift_label(obj):
        return str(obj)

    def clean_employee(self):
        employee = self.cleaned_data.get(
            'employee'
        )

        if not employee:
            return employee

        if not employee.user_id:
            raise ValidationError(
                'This attendance employee is not linked to a user account.'
            )

        if not employee.user.is_active:
            raise ValidationError(
                'The selected user account is inactive.'
            )

        return employee

    def clean_shift(self):
        shift = self.cleaned_data.get(
            'shift'
        )

        if (
            shift
            and not shift.is_active
        ):
            raise ValidationError(
                'The selected shift is inactive.'
            )

        return shift

    def clean(self):
        cleaned_data = super().clean()

        employee = cleaned_data.get(
            'employee'
        )

        shift = cleaned_data.get(
            'shift'
        )

        shift_date = cleaned_data.get(
            'shift_date'
        )

        if (
            not employee
            or not shift
            or not shift_date
        ):
            return cleaned_data

        existing_assignment = (
            ShiftAssignment.objects
            .filter(
                employee=employee,
                shift_date=shift_date,
            )
            .exclude(
                pk=self.instance.pk
            )
            .select_related('shift')
            .first()
        )

        if existing_assignment:
            raise ValidationError(
                {
                    'shift_date': (
                        f'{self.employee_label(employee)} already has '
                        f'{existing_assignment.shift} assigned on '
                        f'{shift_date.strftime("%d %B %Y")}. '
                        f'Edit the existing assignment instead.'
                    )
                }
            )

        return cleaned_data


class ShiftSuggestionUpdateForm(forms.ModelForm):
    class Meta:
        model = ShiftAssignmentSuggestion

        fields = [
            'employee',
            'shift',
            'shift_date',
            'first_punch_date',
            'first_punch_time',
            'last_punch_date',
            'last_punch_time',
            'confidence',
            'detection_note',
            'status',
        ]

        labels = {
            'employee': 'Employee',
            'shift': 'Suggested Shift',
            'shift_date': 'Shift Date',
            'first_punch_date': 'First Punch Date',
            'first_punch_time': 'First Punch Time',
            'last_punch_date': 'Last Punch Date',
            'last_punch_time': 'Last Punch Time',
            'confidence': 'Confidence',
            'detection_note': 'Detection Note',
            'status': 'Status',
        }

        widgets = {
            'employee': forms.Select(
                attrs={
                    'class': 'form-control',
                }
            ),
            'shift': forms.Select(
                attrs={
                    'class': 'form-control',
                }
            ),
            'shift_date': forms.DateInput(
                format='%Y-%m-%d',
                attrs={
                    'class': 'form-control',
                    'type': 'date',
                }
            ),
            'first_punch_date': forms.DateInput(
                format='%Y-%m-%d',
                attrs={
                    'class': 'form-control',
                    'type': 'date',
                }
            ),
            'first_punch_time': forms.TimeInput(
                format='%H:%M',
                attrs={
                    'class': 'form-control',
                    'type': 'time',
                }
            ),
            'last_punch_date': forms.DateInput(
                format='%Y-%m-%d',
                attrs={
                    'class': 'form-control',
                    'type': 'date',
                }
            ),
            'last_punch_time': forms.TimeInput(
                format='%H:%M',
                attrs={
                    'class': 'form-control',
                    'type': 'time',
                }
            ),
            'confidence': forms.Select(
                attrs={
                    'class': 'form-control',
                }
            ),
            'detection_note': forms.Textarea(
                attrs={
                    'class': 'form-control',
                    'rows': 3,
                    'maxlength': 255,
                    'placeholder': (
                        'Optional detection or review note...'
                    ),
                }
            ),
            'status': forms.Select(
                attrs={
                    'class': 'form-control',
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields['employee'].queryset = (
            AttendanceUserMap.objects
            .select_related(
                'user',
                'user__profile',
                'user__profile__shift',
            )
            .filter(
                user__isnull=False,
            )
            .order_by(
                'machine_name',
                'user__first_name',
                'user__username',
                'enrollid',
            )
        )

        self.fields['shift'].queryset = (
            Shift.objects
            .filter(is_active=True)
            .order_by(
                'name',
                'category',
            )
        )

        self.fields['employee'].label_from_instance = (
            ShiftAssignmentForm.employee_label
        )

        self.fields['shift'].label_from_instance = (
            ShiftAssignmentForm.shift_label
        )

        self.fields['employee'].empty_label = (
            'Select employee'
        )

        self.fields['shift'].empty_label = (
            'Select shift'
        )

        date_fields = [
            'shift_date',
            'first_punch_date',
            'last_punch_date',
        ]

        for field_name in date_fields:
            field_value = getattr(
                self.instance,
                field_name,
                None,
            )

            if field_value:
                self.initial[field_name] = (
                    field_value.strftime(
                        '%Y-%m-%d'
                    )
                )

        time_fields = [
            'first_punch_time',
            'last_punch_time',
        ]

        for field_name in time_fields:
            field_value = getattr(
                self.instance,
                field_name,
                None,
            )

            if field_value:
                self.initial[field_name] = (
                    field_value.strftime(
                        '%H:%M'
                    )
                )

    def clean_employee(self):
        employee = self.cleaned_data.get(
            'employee'
        )

        if (
            employee
            and not employee.user_id
        ):
            raise ValidationError(
                'This attendance employee is not linked to a user account.'
            )

        return employee

    def clean_shift(self):
        shift = self.cleaned_data.get(
            'shift'
        )

        if (
            shift
            and not shift.is_active
        ):
            raise ValidationError(
                'The selected shift is inactive.'
            )

        return shift

    def clean(self):
        cleaned_data = super().clean()

        first_punch_date = cleaned_data.get(
            'first_punch_date'
        )

        first_punch_time = cleaned_data.get(
            'first_punch_time'
        )

        last_punch_date = cleaned_data.get(
            'last_punch_date'
        )

        last_punch_time = cleaned_data.get(
            'last_punch_time'
        )

        if (
            last_punch_date
            and not last_punch_time
        ):
            self.add_error(
                'last_punch_time',
                'Enter the last punch time.'
            )

        if (
            last_punch_time
            and not last_punch_date
        ):
            self.add_error(
                'last_punch_date',
                'Enter the last punch date.'
            )

        if (
            first_punch_date
            and first_punch_time
            and last_punch_date
            and last_punch_time
        ):
            first_punch = (
                first_punch_date,
                first_punch_time,
            )

            last_punch = (
                last_punch_date,
                last_punch_time,
            )

            if last_punch < first_punch:
                raise ValidationError(
                    'The last punch cannot be earlier than the first punch.'
                )

        return cleaned_data