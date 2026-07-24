from django import forms

from .models import Shift


class ShiftForm(forms.ModelForm):
    crosses_midnight = forms.BooleanField(
        required=False,
        widget=forms.CheckboxInput(
            attrs={
                "class": "custom-control-input",
            }
        ),
    )

    is_active = forms.BooleanField(
        required=False,
        widget=forms.CheckboxInput(
            attrs={
                "class": "custom-control-input",
            }
        ),
    )

    class Meta:
        model = Shift
        fields = [
            "name",
            "category",
            "login_start",
            "login_end",
            "logout_start",
            "logout_end",
            "duration_hours",
            "crosses_midnight",
            "is_active",
            "description",
        ]
        widgets = {
            "name": forms.TextInput(
                attrs={
                    "class": "form-control",
                }
            ),
            "category": forms.Select(
                attrs={
                    "class": "form-control",
                }
            ),
            "login_start": forms.TimeInput(
                attrs={
                    "class": "form-control",
                    "type": "time",
                }
            ),
            "login_end": forms.TimeInput(
                attrs={
                    "class": "form-control",
                    "type": "time",
                }
            ),
            "logout_start": forms.TimeInput(
                attrs={
                    "class": "form-control",
                    "type": "time",
                }
            ),
            "logout_end": forms.TimeInput(
                attrs={
                    "class": "form-control",
                    "type": "time",
                }
            ),
            "duration_hours": forms.NumberInput(
                attrs={
                    "class": "form-control",
                    "step": "0.25",
                }
            ),
            "description": forms.Textarea(
                attrs={
                    "class": "form-control",
                    "rows": 4,
                }
            ),
        }