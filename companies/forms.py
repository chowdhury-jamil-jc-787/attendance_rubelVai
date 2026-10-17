from django import forms
from django.utils.text import slugify

from .models import Company, CompanyModule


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

# ============================================================
# COMPANY MODULE MANAGEMENT (C04-B)
# ============================================================

class CompanyModuleForm(forms.ModelForm):
    # Permit a friendly key while normalizing it before model validation.
    module_key = forms.CharField(
        max_length=100,
        required=False,
        strip=True,
    )

    class Meta:
        model = CompanyModule
        fields = [
            "module_name",
            "module_key",
            "description",
            "icon_name",
            "is_active",
        ]

    def __init__(self, *args, company=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.company = company or getattr(self.instance, "company", None)

    def clean_module_name(self):
        name = (self.cleaned_data.get("module_name") or "").strip()
        if not name:
            raise forms.ValidationError("Application name is required.")
        return name

    def clean_module_key(self):
        value = self.cleaned_data.get("module_key") or ""
        name = self.cleaned_data.get("module_name") or ""
        key = slugify(value or name)
        if not key:
            raise forms.ValidationError("Enter a valid application key or name.")
        if len(key) > 100:
            raise forms.ValidationError("Application key cannot exceed 100 characters.")
        if self.company is None or self.company.pk is None:
            raise forms.ValidationError("A company is required.")

        duplicate = CompanyModule.objects.filter(
            company=self.company,
            module_key=key,
        )
        if self.instance.pk:
            duplicate = duplicate.exclude(pk=self.instance.pk)
        if duplicate.exists():
            raise forms.ValidationError(
                "An application with this key already exists in this company."
            )
        return key

    def clean_icon_name(self):
        icon = (self.cleaned_data.get("icon_name") or "").strip().lower()
        return slugify(icon) if icon else ""
