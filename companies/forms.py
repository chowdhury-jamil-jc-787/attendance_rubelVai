from django import forms

from .models import Company


class CompanyForm(forms.ModelForm):
    class Meta:
        model = Company

        fields = [
            "name",
            "code",
            "logo",
            "email",
            "phone",
            "website",
            "address",
            "description",
            "is_active",
        ]

        widgets = {
            "name": forms.TextInput(
                attrs={
                    "class": "company-input",
                    "placeholder": (
                        "Company name"
                    ),
                    "autocomplete": (
                        "organization"
                    ),
                }
            ),

            "code": forms.TextInput(
                attrs={
                    "class": "company-input",
                    "placeholder": (
                        "e.g. AMPEC"
                    ),
                    "autocomplete": "off",
                }
            ),

            "logo": (
                forms.ClearableFileInput(
                    attrs={
                        "class": (
                            "company-file-input"
                        ),
                        "accept": "image/*",
                    }
                )
            ),

            "email": forms.EmailInput(
                attrs={
                    "class": "company-input",
                    "placeholder": (
                        "company@example.com"
                    ),
                    "autocomplete": "email",
                }
            ),

            "phone": forms.TextInput(
                attrs={
                    "class": "company-input",
                    "placeholder": (
                        "+61 ..."
                    ),
                    "autocomplete": "tel",
                }
            ),

            "website": forms.URLInput(
                attrs={
                    "class": "company-input",
                    "placeholder": (
                        "https://example.com"
                    ),
                    "autocomplete": "url",
                }
            ),

            "address": forms.Textarea(
                attrs={
                    "class": (
                        "company-input "
                        "company-textarea"
                    ),
                    "rows": 3,
                    "placeholder": (
                        "Company address"
                    ),
                }
            ),

            "description": forms.Textarea(
                attrs={
                    "class": (
                        "company-input "
                        "company-textarea"
                    ),
                    "rows": 4,
                    "placeholder": (
                        "Short description "
                        "about this company"
                    ),
                }
            ),

            "is_active": (
                forms.CheckboxInput(
                    attrs={
                        "class": (
                            "company-switch-input"
                        ),
                    }
                )
            ),
        }

    def clean_name(self):
        name = str(
            self.cleaned_data.get(
                "name"
            )
            or ""
        ).strip()

        if not name:
            raise forms.ValidationError(
                "Company name is required."
            )

        duplicate = (
            Company.objects
            .filter(
                name__iexact=name,
            )
        )

        if (
            self.instance
            and self.instance.pk
        ):
            duplicate = (
                duplicate.exclude(
                    pk=self.instance.pk,
                )
            )

        if duplicate.exists():
            raise forms.ValidationError(
                "A company with this name "
                "already exists."
            )

        return name

    def clean_code(self):
        code = str(
            self.cleaned_data.get(
                "code"
            )
            or ""
        ).strip().upper()

        if not code:
            raise forms.ValidationError(
                "Company code is required."
            )

        duplicate = (
            Company.objects
            .filter(
                code__iexact=code,
            )
        )

        if (
            self.instance
            and self.instance.pk
        ):
            duplicate = (
                duplicate.exclude(
                    pk=self.instance.pk,
                )
            )

        if duplicate.exists():
            raise forms.ValidationError(
                "A company with this code "
                "already exists."
            )

        return code