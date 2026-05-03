from django import forms
from django.contrib.auth.models import User

from .models import LeaveApplication


class LeaveApplicationForm(forms.ModelForm):
    employee = forms.ModelChoiceField(
        queryset=User.objects.none(),
        required=True,
        widget=forms.HiddenInput()
    )

    leave_dates = forms.CharField(
        required=True,
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'id': 'leaveDatesInput',
            'placeholder': 'Select leave date(s)',
            'autocomplete': 'off',
        })
    )

    class Meta:
        model = LeaveApplication
        fields = [
            'employee',
            'reason',
        ]
        widgets = {
            'reason': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 4,
                'placeholder': 'Write leave reason or note...',
            }),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields['employee'].queryset = User.objects.filter(
            is_active=True
        ).order_by('username')

    def clean_leave_dates(self):
        leave_dates = self.cleaned_data.get('leave_dates', '').strip()

        if not leave_dates:
            raise forms.ValidationError('Please select at least one leave date.')

        date_items = [
            item.strip()
            for item in leave_dates.split(',')
            if item.strip()
        ]

        if not date_items:
            raise forms.ValidationError('Please select at least one leave date.')

        return date_items