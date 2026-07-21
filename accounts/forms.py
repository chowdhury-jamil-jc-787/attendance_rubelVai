from django import forms
from django.contrib.auth.models import User, Group, Permission
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from profiles.models import Profile, Factory, Department
from shifts.models import Shift


class UserCreateForm(forms.ModelForm):
    password = forms.CharField(
        widget=forms.PasswordInput(
            attrs={'class': 'form-control'}
        ),
        label='Password'
    )

    confirm_password = forms.CharField(
        widget=forms.PasswordInput(
            attrs={'class': 'form-control'}
        ),
        label='Confirm Password'
    )

    is_active = forms.BooleanField(
        required=False,
        widget=forms.CheckboxInput(
            attrs={'class': 'custom-control-input'}
        )
    )

    groups = forms.ModelMultipleChoiceField(
        queryset=Group.objects.all(),
        widget=forms.CheckboxSelectMultiple,
        required=False,
        label='Roles'
    )

    user_permissions = forms.ModelMultipleChoiceField(
        queryset=Permission.objects.all().order_by(
            'content_type__app_label',
            'name'
        ),
        widget=forms.CheckboxSelectMultiple,
        required=False,
        label='Extra Permissions'
    )

    class Meta:
        model = User

        fields = [
            'username',
            'first_name',
            'last_name',
            'email',
            'is_active',
            'groups',
            'user_permissions',
        ]

        widgets = {
            'username': forms.TextInput(
                attrs={'class': 'form-control'}
            ),
            'first_name': forms.TextInput(
                attrs={'class': 'form-control'}
            ),
            'last_name': forms.TextInput(
                attrs={'class': 'form-control'}
            ),
            'email': forms.EmailInput(
                attrs={'class': 'form-control'}
            ),
        }

    def clean(self):
        cleaned_data = super().clean()

        password = cleaned_data.get('password')
        confirm_password = cleaned_data.get(
            'confirm_password'
        )

        if password != confirm_password:
            self.add_error(
                'confirm_password',
                'Passwords do not match.'
            )

        if password:
            try:
                validate_password(password)
            except ValidationError as error:
                self.add_error(
                    'password',
                    error
                )

        return cleaned_data

    def save(self, commit=True):
        user = super().save(
            commit=False
        )

        user.set_password(
            self.cleaned_data['password']
        )

        if commit:
            user.save()

            user.groups.set(
                self.cleaned_data['groups']
            )

            user.user_permissions.set(
                self.cleaned_data[
                    'user_permissions'
                ]
            )

        return user


class UserUpdateForm(forms.ModelForm):
    is_active = forms.BooleanField(
        required=False,
        widget=forms.CheckboxInput(
            attrs={'class': 'custom-control-input'}
        )
    )

    groups = forms.ModelMultipleChoiceField(
        queryset=Group.objects.all(),
        widget=forms.CheckboxSelectMultiple,
        required=False,
        label='Roles'
    )

    user_permissions = forms.ModelMultipleChoiceField(
        queryset=Permission.objects.all().order_by(
            'content_type__app_label',
            'name'
        ),
        widget=forms.CheckboxSelectMultiple,
        required=False,
        label='Extra Permissions'
    )

    class Meta:
        model = User

        fields = [
            'username',
            'first_name',
            'last_name',
            'email',
            'is_active',
            'groups',
            'user_permissions',
        ]

        widgets = {
            'username': forms.TextInput(
                attrs={'class': 'form-control'}
            ),
            'first_name': forms.TextInput(
                attrs={'class': 'form-control'}
            ),
            'last_name': forms.TextInput(
                attrs={'class': 'form-control'}
            ),
            'email': forms.EmailInput(
                attrs={'class': 'form-control'}
            ),
        }


class ProfileUpdateForm(forms.ModelForm):
    class Meta:
        model = Profile

        fields = [
            'enrollid',
            'machine_name',

            'father_name',
            'father_mobile_no',
            'father_nid',

            'address',
            'mobile_no',

            'nid_number',
            'nid_pic',
            'profile_pic',

            'factory',
            'department',
            'shift',

            'blood_group',
            'designation',
            'birthday',
            'joining_date',

            'bank_account_no',
            'nominee_name',
            'nominee_phone_no',

            'emergency_contact_name',
            'emergency_contact_no',

            'is_active',
            'gender',
        ]

        widgets = {
            'enrollid': forms.NumberInput(
                attrs={
                    'class': 'form-control',
                    'placeholder': 'Enter enroll ID'
                }
            ),

            'machine_name': forms.TextInput(
                attrs={
                    'class': 'form-control',
                    'placeholder': (
                        'Enter machine name'
                    )
                }
            ),

            'father_name': forms.TextInput(
                attrs={
                    'class': 'form-control',
                    'placeholder': (
                        'Enter father name'
                    )
                }
            ),

            'father_mobile_no': forms.TextInput(
                attrs={
                    'class': 'form-control',
                    'placeholder': (
                        'Enter father mobile no'
                    )
                }
            ),

            'father_nid': forms.TextInput(
                attrs={
                    'class': 'form-control',
                    'placeholder': (
                        'Enter father NID'
                    )
                }
            ),

            'address': forms.Textarea(
                attrs={
                    'class': 'form-control',
                    'rows': 3,
                    'placeholder': 'Enter address'
                }
            ),

            'mobile_no': forms.TextInput(
                attrs={
                    'class': 'form-control',
                    'placeholder': (
                        'Enter mobile no'
                    )
                }
            ),

            'nid_number': forms.TextInput(
                attrs={
                    'class': 'form-control',
                    'placeholder': (
                        'Enter NID number'
                    )
                }
            ),

            'nid_pic': forms.ClearableFileInput(
                attrs={
                    'class': 'form-control-file'
                }
            ),

            'profile_pic': forms.ClearableFileInput(
                attrs={
                    'class': 'form-control-file'
                }
            ),

            'factory': forms.Select(
                attrs={
                    'class': 'form-control'
                }
            ),

            'department': forms.Select(
                attrs={
                    'class': 'form-control'
                }
            ),

            'shift': forms.Select(
                attrs={
                    'class': 'form-control'
                }
            ),

            'blood_group': forms.Select(
                attrs={
                    'class': 'form-control'
                }
            ),

            'designation': forms.TextInput(
                attrs={
                    'class': 'form-control',
                    'placeholder': (
                        'Enter designation'
                    )
                }
            ),

            'birthday': forms.DateInput(
                attrs={
                    'class': 'form-control',
                    'type': 'date'
                }
            ),

            'joining_date': forms.DateInput(
                attrs={
                    'class': 'form-control',
                    'type': 'date'
                }
            ),

            'bank_account_no': forms.TextInput(
                attrs={
                    'class': 'form-control',
                    'placeholder': (
                        'Enter bank account no'
                    )
                }
            ),

            'nominee_name': forms.TextInput(
                attrs={
                    'class': 'form-control',
                    'placeholder': (
                        'Enter nominee name'
                    )
                }
            ),

            'nominee_phone_no': forms.TextInput(
                attrs={
                    'class': 'form-control',
                    'placeholder': (
                        'Enter nominee phone no'
                    )
                }
            ),

            'emergency_contact_name': forms.TextInput(
                attrs={
                    'class': 'form-control',
                    'placeholder': (
                        'Enter emergency contact name'
                    )
                }
            ),

            'emergency_contact_no': forms.TextInput(
                attrs={
                    'class': 'form-control',
                    'placeholder': (
                        'Enter emergency contact no'
                    )
                }
            ),

            'is_active': forms.CheckboxInput(
                attrs={
                    'class': 'custom-control-input'
                }
            ),

            'gender': forms.Select(
                attrs={
                    'class': 'form-control'
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(
            *args,
            **kwargs
        )

        self.fields['factory'].queryset = (
            Factory.objects
            .filter(
                factory_status='active'
            )
            .order_by(
                'factory_name',
                'factory_no'
            )
        )

        self.fields['department'].queryset = (
            Department.objects
            .filter(
                department_status='active'
            )
            .order_by(
                'department_name'
            )
        )

        self.fields['shift'].queryset = (
            Shift.objects
            .filter(
                is_active=True
            )
            .order_by(
                'name',
                'category'
            )
        )

        self.fields['factory'].required = False
        self.fields['department'].required = False
        self.fields['shift'].required = False

        self.fields['factory'].empty_label = (
            'Select Factory'
        )

        self.fields['department'].empty_label = (
            'Select Department'
        )

        self.fields['shift'].empty_label = (
            'Select Shift'
        )

        for field_name, field in self.fields.items():
            field.required = False

            if field_name in [
                'nid_pic',
                'profile_pic'
            ]:
                field.widget.attrs.update({
                    'class': 'form-control-file'
                })

            elif field_name == 'is_active':
                field.widget.attrs.update({
                    'class': (
                        'custom-control-input'
                    )
                })

            else:
                existing_class = (
                    field.widget.attrs.get(
                        'class',
                        ''
                    )
                )

                if (
                    'form-control'
                    not in existing_class
                ):
                    field.widget.attrs.update({
                        'class': (
                            f'{existing_class} '
                            'form-control'
                        ).strip()
                    })


class PasswordChangeByAdminForm(forms.Form):
    new_password = forms.CharField(
        widget=forms.PasswordInput(
            attrs={'class': 'form-control'}
        ),
        label='New Password'
    )

    confirm_password = forms.CharField(
        widget=forms.PasswordInput(
            attrs={'class': 'form-control'}
        ),
        label='Confirm Password'
    )

    def __init__(
        self,
        user=None,
        *args,
        **kwargs
    ):
        self.user = user

        super().__init__(
            *args,
            **kwargs
        )

    def clean(self):
        cleaned_data = super().clean()

        password = cleaned_data.get(
            'new_password'
        )

        confirm_password = cleaned_data.get(
            'confirm_password'
        )

        if password != confirm_password:
            self.add_error(
                'confirm_password',
                'Passwords do not match.'
            )

        if password:
            try:
                validate_password(
                    password,
                    self.user
                )
            except ValidationError as error:
                self.add_error(
                    'new_password',
                    error
                )

        return cleaned_data


class RoleForm(forms.ModelForm):
    permissions = forms.ModelMultipleChoiceField(
        queryset=(
            Permission.objects
            .select_related(
                'content_type'
            )
            .all()
            .order_by(
                'content_type__app_label',
                'content_type__model',
                'codename'
            )
        ),
        widget=forms.CheckboxSelectMultiple,
        required=False,
        label='Permissions'
    )

    class Meta:
        model = Group

        fields = [
            'name',
            'permissions'
        ]

        widgets = {
            'name': forms.TextInput(
                attrs={
                    'class': 'form-control'
                }
            ),
        }

    def clean_name(self):
        name = self.cleaned_data.get(
            'name'
        )

        if name:
            name = name.strip()

        qs = Group.objects.filter(
            name__iexact=name
        )

        if self.instance.pk:
            qs = qs.exclude(
                pk=self.instance.pk
            )

        if qs.exists():
            raise forms.ValidationError(
                'Role with this name already exists.'
            )

        return name