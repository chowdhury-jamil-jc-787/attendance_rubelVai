from django import forms
from accounts.models import AttendanceUserMap
from shifts.models import Shift
from .models import ShiftAssignment, ShiftAssignmentSuggestion


class ShiftAssignmentForm(forms.ModelForm):
    is_active = forms.BooleanField(
        required=False,
        widget=forms.CheckboxInput(attrs={'class': 'custom-control-input'})
    )

    class Meta:
        model = ShiftAssignment
        fields = ['employee', 'shift', 'shift_date', 'notes', 'is_active']
        widgets = {
            'employee': forms.Select(attrs={'class': 'form-control'}),
            'shift': forms.Select(attrs={'class': 'form-control'}),
            'shift_date': forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}),
            'notes': forms.TextInput(attrs={'class': 'form-control'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields['employee'].queryset = AttendanceUserMap.objects.select_related('user').order_by('machine_name', 'enrollid')
        self.fields['shift'].queryset = Shift.objects.filter(is_active=True).order_by('name')
        self.fields['employee'].label_from_instance = self.employee_label

    def employee_label(self, obj):
        machine_name = obj.machine_name or obj.user.username
        return f"{machine_name} (Enroll ID: {obj.enrollid})"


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
        widgets = {
            'employee': forms.Select(attrs={'class': 'form-control'}),
            'shift': forms.Select(attrs={'class': 'form-control'}),
            'shift_date': forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}),
            'first_punch_date': forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}),
            'first_punch_time': forms.TimeInput(attrs={'class': 'form-control', 'type': 'time'}),
            'last_punch_date': forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}),
            'last_punch_time': forms.TimeInput(attrs={'class': 'form-control', 'type': 'time'}),
            'confidence': forms.Select(attrs={'class': 'form-control'}),
            'detection_note': forms.TextInput(attrs={'class': 'form-control'}),
            'status': forms.Select(attrs={'class': 'form-control'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields['employee'].queryset = AttendanceUserMap.objects.select_related('user').order_by('machine_name', 'enrollid')
        self.fields['shift'].queryset = Shift.objects.filter(is_active=True).order_by('name')
        self.fields['employee'].label_from_instance = self.employee_label

    def employee_label(self, obj):
        machine_name = obj.machine_name or obj.user.username
        return f"{machine_name} (Enroll ID: {obj.enrollid})"