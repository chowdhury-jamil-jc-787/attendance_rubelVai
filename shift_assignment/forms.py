from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q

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
        label="Active",
        widget=forms.CheckboxInput(
            attrs={
                "class": "custom-control-input",
            }
        ),
    )

    class Meta:
        model = ShiftAssignment

        fields = [
            "employee",
            "shift",
            "shift_date",
            "notes",
            "is_active",
        ]

        labels = {
            "employee": "Employee",
            "shift": "Temporary Shift",
            "shift_date": "Assignment Date",
            "notes": "Notes",
            "is_active": "Active",
        }

        help_texts = {
            "employee": (
                "Select the employee whose Shift will be changed "
                "for one specific date."
            ),
            "shift": (
                "This Shift applies only on the selected date. "
                "The employee's permanent/default Shift will not "
                "be changed."
            ),
            "shift_date": (
                "Select the exact date for this temporary "
                "Shift assignment."
            ),
            "notes": (
                "Optional reason or details for this temporary "
                "Shift assignment."
            ),
            "is_active": (
                "An active assignment has priority over the "
                "employee's default Shift and any sync suggestion."
            ),
        }

        widgets = {
            "employee": forms.Select(
                attrs={
                    "class": "form-control",
                    "data-placeholder": "Select employee",
                }
            ),
            "shift": forms.Select(
                attrs={
                    "class": "form-control",
                    "data-placeholder": "Select Shift",
                }
            ),
            "shift_date": forms.DateInput(
                format="%Y-%m-%d",
                attrs={
                    "class": "form-control",
                    "type": "date",
                },
            ),
            "notes": forms.Textarea(
                attrs={
                    "class": "form-control",
                    "rows": 4,
                    "placeholder": (
                        "Optional reason or details for the "
                        "temporary Shift change..."
                    ),
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(
            *args,
            **kwargs,
        )

        employee_queryset = (
            AttendanceUserMap.objects
            .select_related(
                "user",
                "user__profile",
                "user__profile__shift",
            )
            .filter(
                user__isnull=False,
                user__is_active=True,
            )
            .order_by(
                "machine_name",
                "user__first_name",
                "user__username",
                "device_id",
                "enrollid",
            )
        )

        shift_queryset = (
            Shift.objects
            .filter(
                is_active=True,
            )
            .order_by(
                "name",
                "category",
            )
        )

        if (
            self.instance
            and self.instance.pk
        ):
            if self.instance.employee_id:
                employee_queryset = (
                    AttendanceUserMap.objects
                    .select_related(
                        "user",
                        "user__profile",
                        "user__profile__shift",
                    )
                    .filter(
                        Q(
                            user__isnull=False,
                            user__is_active=True,
                        )
                        | Q(
                            pk=self.instance.employee_id
                        )
                    )
                    .distinct()
                    .order_by(
                        "machine_name",
                        "user__first_name",
                        "user__username",
                        "device_id",
                        "enrollid",
                    )
                )

            if self.instance.shift_id:
                shift_queryset = (
                    Shift.objects
                    .filter(
                        Q(is_active=True)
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
            "employee"
        ].queryset = employee_queryset

        self.fields[
            "shift"
        ].queryset = shift_queryset

        self.fields[
            "employee"
        ].label_from_instance = (
            self.employee_label
        )

        self.fields[
            "shift"
        ].label_from_instance = (
            self.shift_label
        )

        self.fields[
            "employee"
        ].empty_label = "Select employee"

        self.fields[
            "shift"
        ].empty_label = (
            "Select temporary Shift"
        )

        if (
            self.instance
            and self.instance.pk
            and self.instance.shift_date
        ):
            self.initial["shift_date"] = (
                self.instance.shift_date.strftime(
                    "%Y-%m-%d"
                )
            )

    @staticmethod
    def employee_label(obj):
        user = getattr(
            obj,
            "user",
            None,
        )

        if user:
            employee_name = (
                user.get_full_name()
                or obj.machine_name
                or user.username
            )
        else:
            employee_name = (
                obj.machine_name
                or f"Employee {obj.enrollid}"
            )

        profile = getattr(
            user,
            "profile",
            None,
        )

        default_shift = None

        if profile:
            if profile.shift_id:
                default_shift = (
                    profile.shift.name
                )

            elif getattr(
                profile,
                "shift_category",
                None,
            ):
                try:
                    default_shift = (
                        profile
                        .get_shift_category_display()
                    )
                except Exception:
                    default_shift = (
                        str(
                            profile.shift_category
                        )
                        .replace("_", " ")
                        .title()
                    )

        device_id = (
            getattr(
                obj,
                "device_id",
                "",
            )
            or "UNKNOWN_DEVICE"
        )

        label = (
            f"{employee_name} "
            f"(Enroll ID: {obj.enrollid}, "
            f"Device: {device_id})"
        )

        if default_shift:
            label += (
                f" - Default: {default_shift}"
            )

        return label

    @staticmethod
    def shift_label(obj):
        status_text = (
            ""
            if obj.is_active
            else " - Inactive"
        )

        return (
            f"{obj.name} - "
            f"{obj.get_category_display()}"
            f"{status_text}"
        )

    def clean_employee(self):
        employee = self.cleaned_data.get(
            "employee"
        )

        if not employee:
            return employee

        if not employee.user_id:
            raise ValidationError(
                (
                    "This attendance employee is not "
                    "linked to a user account."
                )
            )

        if not employee.user.is_active:
            current_employee_id = (
                self.instance.employee_id
                if (
                    self.instance
                    and self.instance.pk
                )
                else None
            )

            if employee.id != current_employee_id:
                raise ValidationError(
                    (
                        "The selected user account "
                        "is inactive."
                    )
                )

        return employee

    def clean_shift(self):
        shift = self.cleaned_data.get(
            "shift"
        )

        if not shift:
            return shift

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
                raise ValidationError(
                    (
                        "The selected Shift is inactive."
                    )
                )

        return shift

    def clean_notes(self):
        notes = str(
            self.cleaned_data.get(
                "notes",
                "",
            )
            or ""
        ).strip()

        return notes or None

    def clean(self):
        cleaned_data = super().clean()

        employee = cleaned_data.get(
            "employee"
        )

        shift = cleaned_data.get(
            "shift"
        )

        shift_date = cleaned_data.get(
            "shift_date"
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
                pk=self.instance.pk,
            )
            .select_related(
                "shift",
            )
            .first()
        )

        if existing_assignment:
            self.add_error(
                "shift_date",
                (
                    f"{self.employee_label(employee)} already has "
                    f"{existing_assignment.shift.name} assigned on "
                    f'{shift_date.strftime("%d %B %Y")}. '
                    "Edit the existing assignment instead."
                ),
            )

        return cleaned_data


class ShiftSuggestionUpdateForm(forms.ModelForm):
    class Meta:
        model = ShiftAssignmentSuggestion

        fields = [
            "employee",
            "shift",
            "shift_date",
            "first_punch_date",
            "first_punch_time",
            "last_punch_date",
            "last_punch_time",
            "confidence",
            "detection_note",
            "status",
        ]

        labels = {
            "employee": "Employee",
            "shift": "Suggested Shift",
            "shift_date": "Shift Date",
            "first_punch_date": (
                "First Punch Date"
            ),
            "first_punch_time": (
                "First Punch Time"
            ),
            "last_punch_date": (
                "Last Punch Date"
            ),
            "last_punch_time": (
                "Last Punch Time"
            ),
            "confidence": "Confidence",
            "detection_note": (
                "Detection Note"
            ),
            "status": "Status",
        }

        help_texts = {
            "shift": (
                "This is a suggested one-day Shift only. "
                "The employee's permanent/default Shift will "
                "not be changed."
            ),
            "first_punch_time": (
                "The first punch is the main Shift-matching "
                "signal."
            ),
            "last_punch_time": (
                "The last punch is optional and is used only "
                "as additional confirmation."
            ),
            "status": (
                "Approved creates a one-day assignment. "
                "Rejected keeps the suggestion closed. "
                "Obsolete means an assignment already exists "
                "or the suggestion is no longer applicable."
            ),
        }

        widgets = {
            "employee": forms.Select(
                attrs={
                    "class": "form-control",
                }
            ),
            "shift": forms.Select(
                attrs={
                    "class": "form-control",
                }
            ),
            "shift_date": forms.DateInput(
                format="%Y-%m-%d",
                attrs={
                    "class": "form-control",
                    "type": "date",
                },
            ),
            "first_punch_date": (
                forms.DateInput(
                    format="%Y-%m-%d",
                    attrs={
                        "class": (
                            "form-control"
                        ),
                        "type": "date",
                    },
                )
            ),
            "first_punch_time": (
                forms.TimeInput(
                    format="%H:%M",
                    attrs={
                        "class": (
                            "form-control"
                        ),
                        "type": "time",
                    },
                )
            ),
            "last_punch_date": (
                forms.DateInput(
                    format="%Y-%m-%d",
                    attrs={
                        "class": (
                            "form-control"
                        ),
                        "type": "date",
                    },
                )
            ),
            "last_punch_time": (
                forms.TimeInput(
                    format="%H:%M",
                    attrs={
                        "class": (
                            "form-control"
                        ),
                        "type": "time",
                    },
                )
            ),
            "confidence": forms.Select(
                attrs={
                    "class": "form-control",
                }
            ),
            "detection_note": (
                forms.Textarea(
                    attrs={
                        "class": (
                            "form-control"
                        ),
                        "rows": 4,
                        "placeholder": (
                            "Optional detection "
                            "or review note..."
                        ),
                    }
                )
            ),
            "status": forms.Select(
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

        employee_queryset = (
            AttendanceUserMap.objects
            .select_related(
                "user",
                "user__profile",
                "user__profile__shift",
            )
            .filter(
                user__isnull=False,
            )
            .order_by(
                "machine_name",
                "user__first_name",
                "user__username",
                "device_id",
                "enrollid",
            )
        )

        shift_queryset = (
            Shift.objects
            .filter(
                is_active=True,
            )
            .order_by(
                "name",
                "category",
            )
        )

        if (
            self.instance
            and self.instance.pk
        ):
            if self.instance.employee_id:
                employee_queryset = (
                    AttendanceUserMap.objects
                    .select_related(
                        "user",
                        "user__profile",
                        "user__profile__shift",
                    )
                    .filter(
                        Q(user__isnull=False)
                        | Q(
                            pk=self.instance.employee_id
                        )
                    )
                    .distinct()
                    .order_by(
                        "machine_name",
                        "user__first_name",
                        "user__username",
                        "device_id",
                        "enrollid",
                    )
                )

            if self.instance.shift_id:
                shift_queryset = (
                    Shift.objects
                    .filter(
                        Q(is_active=True)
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
            "employee"
        ].queryset = employee_queryset

        self.fields[
            "shift"
        ].queryset = shift_queryset

        self.fields[
            "employee"
        ].label_from_instance = (
            ShiftAssignmentForm
            .employee_label
        )

        self.fields[
            "shift"
        ].label_from_instance = (
            ShiftAssignmentForm.shift_label
        )

        self.fields[
            "employee"
        ].empty_label = "Select employee"

        self.fields[
            "shift"
        ].empty_label = "Select Shift"

        date_fields = [
            "shift_date",
            "first_punch_date",
            "last_punch_date",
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
                        "%Y-%m-%d"
                    )
                )

        time_fields = [
            "first_punch_time",
            "last_punch_time",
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
                        "%H:%M"
                    )
                )

        if (
            self.instance
            and self.instance.pk
            and self.instance.status
            in [
                (
                    ShiftAssignmentSuggestion
                    .STATUS_APPROVED
                ),
                (
                    ShiftAssignmentSuggestion
                    .STATUS_REJECTED
                ),
                (
                    ShiftAssignmentSuggestion
                    .STATUS_OBSOLETE
                ),
            ]
        ):
            self.fields[
                "employee"
            ].disabled = True

            self.fields[
                "shift_date"
            ].disabled = True

        if (
            self.instance
            and self.instance.pk
            and self.instance.status
            == (
                ShiftAssignmentSuggestion
                .STATUS_APPROVED
            )
        ):
            self.fields["shift"].disabled = True
            self.fields[
                "first_punch_date"
            ].disabled = True
            self.fields[
                "first_punch_time"
            ].disabled = True
            self.fields[
                "last_punch_date"
            ].disabled = True
            self.fields[
                "last_punch_time"
            ].disabled = True
            self.fields[
                "confidence"
            ].disabled = True

    def clean_employee(self):
        employee = self.cleaned_data.get(
            "employee"
        )

        if not employee:
            return employee

        if not employee.user_id:
            raise ValidationError(
                (
                    "This attendance employee is not "
                    "linked to a user account."
                )
            )

        return employee

    def clean_shift(self):
        shift = self.cleaned_data.get(
            "shift"
        )

        if not shift:
            return shift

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
                raise ValidationError(
                    (
                        "The selected Shift "
                        "is inactive."
                    )
                )

        return shift

    def clean_detection_note(self):
        detection_note = str(
            self.cleaned_data.get(
                "detection_note",
                "",
            )
            or ""
        ).strip()

        return detection_note or None

    def clean(self):
        cleaned_data = super().clean()

        employee = cleaned_data.get(
            "employee"
        )

        shift = cleaned_data.get(
            "shift"
        )

        shift_date = cleaned_data.get(
            "shift_date"
        )

        first_punch_date = (
            cleaned_data.get(
                "first_punch_date"
            )
        )

        first_punch_time = (
            cleaned_data.get(
                "first_punch_time"
            )
        )

        last_punch_date = (
            cleaned_data.get(
                "last_punch_date"
            )
        )

        last_punch_time = (
            cleaned_data.get(
                "last_punch_time"
            )
        )

        status = cleaned_data.get(
            "status"
        )

        if not employee:
            self.add_error(
                "employee",
                "Select an employee.",
            )

        if not shift:
            self.add_error(
                "shift",
                "Select a Shift.",
            )

        if not shift_date:
            self.add_error(
                "shift_date",
                "Enter the Shift date.",
            )

        if (
            shift_date
            and first_punch_date
            and first_punch_date
            != shift_date
        ):
            self.add_error(
                "first_punch_date",
                (
                    "The first punch date must "
                    "match the Shift date."
                ),
            )

        if not first_punch_date:
            self.add_error(
                "first_punch_date",
                "Enter the first punch date.",
            )

        if not first_punch_time:
            self.add_error(
                "first_punch_time",
                "Enter the first punch time.",
            )

        if (
            last_punch_date
            and not last_punch_time
        ):
            self.add_error(
                "last_punch_time",
                (
                    "Enter the last punch time "
                    "or clear the last punch date."
                ),
            )

        if (
            last_punch_time
            and not last_punch_date
        ):
            self.add_error(
                "last_punch_date",
                (
                    "Enter the last punch date "
                    "or clear the last punch time."
                ),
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
                    (
                        "The last punch cannot "
                        "be earlier than the "
                        "first punch."
                    )
                )

        if (
            employee
            and shift_date
        ):
            duplicate_suggestion = (
                ShiftAssignmentSuggestion.objects
                .filter(
                    employee=employee,
                    shift_date=shift_date,
                )
                .exclude(
                    pk=self.instance.pk,
                )
                .first()
            )

            if duplicate_suggestion:
                self.add_error(
                    "shift_date",
                    (
                        "This employee already has "
                        "a Shift suggestion for "
                        "this date."
                    ),
                )

            active_assignment = (
                ShiftAssignment.objects
                .filter(
                    employee=employee,
                    shift_date=shift_date,
                    is_active=True,
                )
                .select_related(
                    "shift",
                )
                .first()
            )

            if active_assignment:
                if (
                    status
                    == (
                        ShiftAssignmentSuggestion
                        .STATUS_PENDING
                    )
                ):
                    self.add_error(
                        "status",
                        (
                            "This suggestion cannot "
                            "remain Pending because "
                            "the employee already has "
                            f"{active_assignment.shift.name} "
                            "assigned for this date. "
                            "Set it to Obsolete."
                        ),
                    )

                if (
                    status
                    == (
                        ShiftAssignmentSuggestion
                        .STATUS_APPROVED
                    )
                ):
                    self.add_error(
                        "status",
                        (
                            "This suggestion cannot "
                            "be approved because the "
                            "employee already has an "
                            "active Shift assignment "
                            "for this date."
                        ),
                    )

        if (
            self.instance
            and self.instance.pk
            and self.instance.status
            == (
                ShiftAssignmentSuggestion
                .STATUS_APPROVED
            )
            and status
            != (
                ShiftAssignmentSuggestion
                .STATUS_APPROVED
            )
        ):
            self.add_error(
                "status",
                (
                    "An approved suggestion cannot "
                    "be changed to another status "
                    "from this form."
                ),
            )

        if (
            self.instance
            and self.instance.pk
            and self.instance.status
            == (
                ShiftAssignmentSuggestion
                .STATUS_REJECTED
            )
            and status
            == (
                ShiftAssignmentSuggestion
                .STATUS_APPROVED
            )
        ):
            self.add_error(
                "status",
                (
                    "A rejected suggestion cannot "
                    "be approved from this form."
                ),
            )

        if (
            self.instance
            and self.instance.pk
            and self.instance.status
            == (
                ShiftAssignmentSuggestion
                .STATUS_OBSOLETE
            )
            and status
            == (
                ShiftAssignmentSuggestion
                .STATUS_APPROVED
            )
        ):
            self.add_error(
                "status",
                (
                    "An obsolete suggestion cannot "
                    "be approved from this form."
                ),
            )

        return cleaned_data