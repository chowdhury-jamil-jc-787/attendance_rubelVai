from django import forms
from django.contrib.auth.models import (
    User,
    Group,
    Permission,
)
from django.contrib.auth.password_validation import (
    validate_password,
)
from django.core.exceptions import ValidationError
from django.db.models import Q

from profiles.models import (
    Profile,
    Factory,
    Department,
)
from shifts.models import Shift


class UserCreateForm(forms.ModelForm):
    password = forms.CharField(
        widget=forms.PasswordInput(
            attrs={
                "class": "form-control",
                "autocomplete": "new-password",
            }
        ),
        label="Password",
    )

    confirm_password = forms.CharField(
        widget=forms.PasswordInput(
            attrs={
                "class": "form-control",
                "autocomplete": "new-password",
            }
        ),
        label="Confirm Password",
    )

    is_active = forms.BooleanField(
        required=False,
        initial=True,
        widget=forms.CheckboxInput(
            attrs={
                "class": "custom-control-input",
            }
        ),
    )

    groups = forms.ModelMultipleChoiceField(
        queryset=Group.objects.all().order_by(
            "name"
        ),
        widget=forms.CheckboxSelectMultiple,
        required=False,
        label="Roles",
    )

    user_permissions = (
        forms.ModelMultipleChoiceField(
            queryset=(
                Permission.objects
                .select_related(
                    "content_type"
                )
                .all()
                .order_by(
                    "content_type__app_label",
                    "content_type__model",
                    "name",
                )
            ),
            widget=(
                forms.CheckboxSelectMultiple
            ),
            required=False,
            label="Extra Permissions",
        )
    )

    class Meta:
        model = User

        fields = [
            "username",
            "first_name",
            "last_name",
            "email",
            "is_active",
            "groups",
            "user_permissions",
        ]

        widgets = {
            "username": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "autocomplete": "username",
                }
            ),
            "first_name": forms.TextInput(
                attrs={
                    "class": "form-control",
                }
            ),
            "last_name": forms.TextInput(
                attrs={
                    "class": "form-control",
                }
            ),
            "email": forms.EmailInput(
                attrs={
                    "class": "form-control",
                    "autocomplete": "email",
                }
            ),
        }

    def clean_username(self):
        username = str(
            self.cleaned_data.get(
                "username",
                "",
            )
        ).strip()

        if not username:
            raise forms.ValidationError(
                "Username is required."
            )

        if User.objects.filter(
            username__iexact=username
        ).exists():
            raise forms.ValidationError(
                "A user with this username "
                "already exists."
            )

        return username

    def clean_email(self):
        return str(
            self.cleaned_data.get(
                "email",
                "",
            )
            or ""
        ).strip()

    def clean(self):
        cleaned_data = super().clean()

        password = cleaned_data.get(
            "password"
        )

        confirm_password = cleaned_data.get(
            "confirm_password"
        )

        if (
            password
            and confirm_password
            and password != confirm_password
        ):
            self.add_error(
                "confirm_password",
                "Passwords do not match.",
            )

        if password:
            temporary_user = User(
                username=cleaned_data.get(
                    "username",
                    "",
                ),
                first_name=cleaned_data.get(
                    "first_name",
                    "",
                ),
                last_name=cleaned_data.get(
                    "last_name",
                    "",
                ),
                email=cleaned_data.get(
                    "email",
                    "",
                ),
            )

            try:
                validate_password(
                    password,
                    temporary_user,
                )
            except ValidationError as error:
                self.add_error(
                    "password",
                    error,
                )

        return cleaned_data

    def save(self, commit=True):
        user = super().save(
            commit=False
        )

        user.set_password(
            self.cleaned_data[
                "password"
            ]
        )

        if commit:
            user.save()

            user.groups.set(
                self.cleaned_data.get(
                    "groups",
                    [],
                )
            )

            user.user_permissions.set(
                self.cleaned_data.get(
                    "user_permissions",
                    [],
                )
            )

        return user


class UserUpdateForm(forms.ModelForm):
    is_active = forms.BooleanField(
        required=False,
        widget=forms.CheckboxInput(
            attrs={
                "class": (
                    "custom-control-input"
                ),
            }
        ),
    )

    groups = forms.ModelMultipleChoiceField(
        queryset=Group.objects.all().order_by(
            "name"
        ),
        widget=forms.CheckboxSelectMultiple,
        required=False,
        label="Roles",
    )

    user_permissions = (
        forms.ModelMultipleChoiceField(
            queryset=(
                Permission.objects
                .select_related(
                    "content_type"
                )
                .all()
                .order_by(
                    "content_type__app_label",
                    "content_type__model",
                    "name",
                )
            ),
            widget=(
                forms.CheckboxSelectMultiple
            ),
            required=False,
            label="Extra Permissions",
        )
    )

    class Meta:
        model = User

        fields = [
            "username",
            "first_name",
            "last_name",
            "email",
            "is_active",
            "groups",
            "user_permissions",
        ]

        widgets = {
            "username": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "autocomplete": "username",
                }
            ),
            "first_name": forms.TextInput(
                attrs={
                    "class": "form-control",
                }
            ),
            "last_name": forms.TextInput(
                attrs={
                    "class": "form-control",
                }
            ),
            "email": forms.EmailInput(
                attrs={
                    "class": "form-control",
                    "autocomplete": "email",
                }
            ),
        }

    def clean_username(self):
        username = str(
            self.cleaned_data.get(
                "username",
                "",
            )
        ).strip()

        if not username:
            raise forms.ValidationError(
                "Username is required."
            )

        existing_user = (
            User.objects
            .filter(
                username__iexact=username
            )
            .exclude(
                pk=self.instance.pk
            )
        )

        if existing_user.exists():
            raise forms.ValidationError(
                "A user with this username "
                "already exists."
            )

        return username

    def clean_email(self):
        return str(
            self.cleaned_data.get(
                "email",
                "",
            )
            or ""
        ).strip()


class ProfileUpdateForm(forms.ModelForm):
    class Meta:
        model = Profile

        fields = [
            "enrollid",
            "machine_name",
            "father_name",
            "father_mobile_no",
            "father_nid",
            "address",
            "mobile_no",
            "nid_number",
            "nid_pic",
            "profile_pic",
            "factory",
            "department",
            "shift",
            "blood_group",
            "designation",
            "birthday",
            "joining_date",
            "bank_account_no",
            "nominee_name",
            "nominee_phone_no",
            "emergency_contact_name",
            "emergency_contact_no",
            "is_active",
            "gender",
        ]

        widgets = {
            "enrollid": forms.NumberInput(
                attrs={
                    "class": "form-control",
                    "placeholder": (
                        "Enter enroll ID"
                    ),
                }
            ),
            "machine_name": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": (
                        "Enter machine name"
                    ),
                }
            ),
            "father_name": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": (
                        "Enter father name"
                    ),
                }
            ),
            "father_mobile_no": (
                forms.TextInput(
                    attrs={
                        "class": (
                            "form-control"
                        ),
                        "placeholder": (
                            "Enter father "
                            "mobile no"
                        ),
                    }
                )
            ),
            "father_nid": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": (
                        "Enter father NID"
                    ),
                }
            ),
            "address": forms.Textarea(
                attrs={
                    "class": "form-control",
                    "rows": 3,
                    "placeholder": (
                        "Enter address"
                    ),
                }
            ),
            "mobile_no": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": (
                        "Enter mobile no"
                    ),
                }
            ),
            "nid_number": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": (
                        "Enter NID number"
                    ),
                }
            ),
            "nid_pic": (
                forms.ClearableFileInput(
                    attrs={
                        "class": (
                            "form-control-file"
                        ),
                    }
                )
            ),
            "profile_pic": (
                forms.ClearableFileInput(
                    attrs={
                        "class": (
                            "form-control-file"
                        ),
                    }
                )
            ),
            "factory": forms.Select(
                attrs={
                    "class": "form-control",
                }
            ),
            "department": forms.Select(
                attrs={
                    "class": "form-control",
                }
            ),
            "shift": forms.Select(
                attrs={
                    "class": "form-control",
                }
            ),
            "blood_group": forms.Select(
                attrs={
                    "class": "form-control",
                }
            ),
            "designation": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": (
                        "Enter designation"
                    ),
                }
            ),
            "birthday": forms.DateInput(
                attrs={
                    "class": "form-control",
                    "type": "date",
                }
            ),
            "joining_date": forms.DateInput(
                attrs={
                    "class": "form-control",
                    "type": "date",
                }
            ),
            "bank_account_no": (
                forms.TextInput(
                    attrs={
                        "class": (
                            "form-control"
                        ),
                        "placeholder": (
                            "Enter bank "
                            "account no"
                        ),
                    }
                )
            ),
            "nominee_name": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": (
                        "Enter nominee name"
                    ),
                }
            ),
            "nominee_phone_no": (
                forms.TextInput(
                    attrs={
                        "class": (
                            "form-control"
                        ),
                        "placeholder": (
                            "Enter nominee "
                            "phone no"
                        ),
                    }
                )
            ),
            "emergency_contact_name": (
                forms.TextInput(
                    attrs={
                        "class": (
                            "form-control"
                        ),
                        "placeholder": (
                            "Enter emergency "
                            "contact name"
                        ),
                    }
                )
            ),
            "emergency_contact_no": (
                forms.TextInput(
                    attrs={
                        "class": (
                            "form-control"
                        ),
                        "placeholder": (
                            "Enter emergency "
                            "contact no"
                        ),
                    }
                )
            ),
            "is_active": (
                forms.CheckboxInput(
                    attrs={
                        "class": (
                            "custom-control-input"
                        ),
                    }
                )
            ),
            "gender": forms.Select(
                attrs={
                    "class": "form-control",
                }
            ),
        }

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
            "factory"
        ].queryset = (
            Factory.objects
            .filter(
                factory_status="active"
            )
            .order_by(
                "factory_name",
                "factory_no",
            )
        )

        self.fields[
            "department"
        ].queryset = (
            Department.objects
            .filter(
                department_status="active"
            )
            .order_by(
                "department_name"
            )
        )

        active_shifts = (
            Shift.objects
            .filter(
                is_active=True
            )
            .order_by(
                "name",
                "category",
            )
        )

        if (
            self.instance
            and self.instance.pk
            and self.instance.shift_id
        ):
            active_shifts = (
                Shift.objects
                .filter(
                    Q(
                        is_active=True
                    )
                    | Q(
                        pk=self.instance.shift_id
                    )
                )
                .distinct()
                .order_by(
                    "name",
                    "category",
                )
            )

        self.fields[
            "shift"
        ].queryset = active_shifts

        self.fields[
            "factory"
        ].required = False

        self.fields[
            "department"
        ].required = False

        self.fields[
            "shift"
        ].required = False

        self.fields[
            "factory"
        ].empty_label = "Select Factory"

        self.fields[
            "department"
        ].empty_label = (
            "Select Department"
        )

        self.fields[
            "shift"
        ].empty_label = (
            "Select Default Shift"
        )

        self.fields[
            "shift"
        ].help_text = (
            "This is the employee's permanent/default "
            "Shift. A date-specific Shift Assignment "
            "overrides it for that date only."
        )

        for field_name, field in (
            self.fields.items()
        ):
            field.required = False

            if field_name in [
                "nid_pic",
                "profile_pic",
            ]:
                field.widget.attrs.update({
                    "class": (
                        "form-control-file"
                    ),
                })

            elif field_name == "is_active":
                field.widget.attrs.update({
                    "class": (
                        "custom-control-input"
                    ),
                })

            else:
                existing_class = (
                    field.widget.attrs.get(
                        "class",
                        "",
                    )
                )

                if (
                    "form-control"
                    not in existing_class
                ):
                    field.widget.attrs.update({
                        "class": (
                            f"{existing_class} "
                            "form-control"
                        ).strip(),
                    })

    def clean_shift(self):
        shift = self.cleaned_data.get(
            "shift"
        )

        if not shift:
            return None

        if not shift.is_active:
            current_shift_id = (
                self.instance.shift_id
                if (
                    self.instance
                    and self.instance.pk
                )
                else None
            )

            if shift.id != current_shift_id:
                raise forms.ValidationError(
                    "Please select an active Shift."
                )

        return shift

    def clean_enrollid(self):
        enrollid = self.cleaned_data.get(
            "enrollid"
        )

        if enrollid in [
            None,
            "",
        ]:
            return enrollid

        existing_profile = (
            Profile.objects
            .filter(
                enrollid=enrollid
            )
            .exclude(
                pk=self.instance.pk
            )
        )

        if existing_profile.exists():
            raise forms.ValidationError(
                "A profile with this enroll ID "
                "already exists."
            )

        return enrollid

    def save(self, commit=True):
        profile = super().save(
            commit=False
        )

        if profile.shift:
            profile.shift_category = (
                profile.shift.category
            )
        else:
            profile.shift_category = None

        if commit:
            profile.save()
            self.save_m2m()

        return profile


class PasswordChangeByAdminForm(
    forms.Form
):
    new_password = forms.CharField(
        widget=forms.PasswordInput(
            attrs={
                "class": "form-control",
                "autocomplete": (
                    "new-password"
                ),
            }
        ),
        label="New Password",
    )

    confirm_password = forms.CharField(
        widget=forms.PasswordInput(
            attrs={
                "class": "form-control",
                "autocomplete": (
                    "new-password"
                ),
            }
        ),
        label="Confirm Password",
    )

    def __init__(
        self,
        user=None,
        *args,
        **kwargs,
    ):
        self.user = user

        super().__init__(
            *args,
            **kwargs,
        )

    def clean(self):
        cleaned_data = super().clean()

        password = cleaned_data.get(
            "new_password"
        )

        confirm_password = (
            cleaned_data.get(
                "confirm_password"
            )
        )

        if (
            password
            and confirm_password
            and password != confirm_password
        ):
            self.add_error(
                "confirm_password",
                "Passwords do not match.",
            )

        if password:
            try:
                validate_password(
                    password,
                    self.user,
                )
            except ValidationError as error:
                self.add_error(
                    "new_password",
                    error,
                )

        return cleaned_data


class RoleForm(forms.ModelForm):
    permissions = (
        forms.ModelMultipleChoiceField(
            queryset=(
                Permission.objects
                .select_related(
                    "content_type"
                )
                .all()
                .order_by(
                    "content_type__app_label",
                    "content_type__model",
                    "codename",
                )
            ),
            widget=(
                forms.CheckboxSelectMultiple
            ),
            required=False,
            label="Permissions",
        )
    )

    class Meta:
        model = Group

        fields = [
            "name",
            "permissions",
        ]

        widgets = {
            "name": forms.TextInput(
                attrs={
                    "class": "form-control",
                }
            ),
        }

    def clean_name(self):
        name = str(
            self.cleaned_data.get(
                "name",
                "",
            )
        ).strip()

        if not name:
            raise forms.ValidationError(
                "Role name is required."
            )

        queryset = Group.objects.filter(
            name__iexact=name
        )

        if self.instance.pk:
            queryset = queryset.exclude(
                pk=self.instance.pk
            )

        if queryset.exists():
            raise forms.ValidationError(
                "Role with this name "
                "already exists."
            )

        return name