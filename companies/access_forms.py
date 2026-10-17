"""Validated C05 forms. No legacy Django User or Group schema changes."""

import json

from django import forms
from django.contrib.auth import get_user_model
from django.utils.text import slugify

from .company_access import PERMISSION_LABELS, validate_role_permissions
from .models import CompanyMembership, CompanyRole


class CompanyRoleForm(forms.Form):
    name = forms.CharField(max_length=100, strip=True)
    code = forms.CharField(max_length=100, required=False, strip=True)
    description = forms.CharField(max_length=255, required=False, strip=True)
    permissions = forms.CharField(required=False, max_length=3000)
    module_permissions = forms.CharField(required=False, max_length=12000)

    def __init__(self, *args, company, instance=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.company = company
        self.instance = instance

    def clean_code(self):
        code = slugify(self.cleaned_data.get("code") or self.data.get("name", ""))
        if not code or len(code) > 100:
            raise forms.ValidationError("Enter a valid role code.")
        queryset = CompanyRole.objects.filter(company=self.company, code=code)
        if self.instance is not None:
            queryset = queryset.exclude(pk=self.instance.pk)
        if queryset.exists():
            raise forms.ValidationError("A role with this code already exists.")
        if self.instance and self.instance.is_system and code != self.instance.code:
            raise forms.ValidationError("A standard role's code cannot be changed.")
        return code

    def clean_permissions(self):
        raw = self.cleaned_data.get("permissions") or "[]"
        try:
            return json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise forms.ValidationError("Invalid permissions format.") from exc

    def clean_module_permissions(self):
        raw = self.cleaned_data.get("module_permissions") or "{}"
        try:
            return json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise forms.ValidationError("Invalid application permissions format.") from exc

    def clean(self):
        cleaned = super().clean()
        if "permissions" in cleaned and "module_permissions" in cleaned:
            try:
                validate_role_permissions(
                    self.company,
                    cleaned["permissions"],
                    cleaned["module_permissions"],
                )
            except ValueError as exc:
                self.add_error("module_permissions", str(exc))
        return cleaned

    def save(self):
        if not self.is_valid():
            raise ValueError("Cannot save invalid role form.")
        role = self.instance or CompanyRole(company=self.company)
        role.name = self.cleaned_data["name"]
        role.code = self.cleaned_data["code"]
        role.description = self.cleaned_data["description"]
        role.permissions = self.cleaned_data["permissions"]
        role.module_permissions = self.cleaned_data["module_permissions"]
        role.full_clean()
        role.save()
        return role


class CompanyMemberForm(forms.Form):
    user_id = forms.IntegerField(required=False, min_value=1)
    role_id = forms.IntegerField(min_value=1)
    is_active = forms.ChoiceField(choices=(("1", "Active"), ("0", "Inactive")))

    def __init__(self, *args, company, instance=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.company = company
        self.instance = instance

    def clean_user_id(self):
        user_id = self.cleaned_data.get("user_id")
        if self.instance is not None:
            return self.instance.user_id
        if not user_id:
            raise forms.ValidationError("Select an existing user.")
        user = get_user_model()._default_manager.filter(
            pk=user_id, is_active=True
        ).first()
        if user is None:
            raise forms.ValidationError("An active user must be selected.")
        if CompanyMembership.objects.filter(
            company=self.company, user=user
        ).exists():
            raise forms.ValidationError("User is already assigned to this company. Edit their membership instead.")
        return user.pk

    def clean_role_id(self):
        role_id = self.cleaned_data["role_id"]
        role = CompanyRole.objects.filter(
            company=self.company, pk=role_id
        ).first()
        if role is None:
            raise forms.ValidationError("Choose a role from this company.")
        return role.pk

    def clean_is_active(self):
        return self.cleaned_data["is_active"] == "1"
