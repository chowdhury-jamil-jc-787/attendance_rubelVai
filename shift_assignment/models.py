from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import models

from accounts.models import AttendanceUserMap
from shifts.models import Shift


class ShiftAssignment(models.Model):
    """
    Stores a temporary, date-specific Shift override.

    Shift priority for an attendance date:

    1. Active ShiftAssignment for the employee and date.
    2. Profile.shift permanent/default Shift.
    3. No Shift.

    Creating this assignment does not change Profile.shift.
    """

    employee = models.ForeignKey(
        AttendanceUserMap,
        on_delete=models.CASCADE,
        related_name="assigned_shifts",
    )

    shift = models.ForeignKey(
        Shift,
        on_delete=models.PROTECT,
        related_name="shift_assignments",
    )

    shift_date = models.DateField(
        db_index=True,
    )

    notes = models.TextField(
        blank=True,
        null=True,
    )

    assigned_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_shift_assignments",
    )

    is_active = models.BooleanField(
        default=True,
        db_index=True,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        ordering = [
            "-shift_date",
            "employee__enrollid",
        ]

        constraints = [
            models.UniqueConstraint(
                fields=[
                    "employee",
                    "shift_date",
                ],
                name=(
                    "unique_employee_shift_"
                    "assignment_per_date"
                ),
            ),
        ]

        indexes = [
            models.Index(
                fields=[
                    "employee",
                    "shift_date",
                    "is_active",
                ],
                name="shift_emp_date_active_idx",
            ),
            models.Index(
                fields=[
                    "shift_date",
                    "is_active",
                ],
                name="shift_date_active_idx",
            ),
            models.Index(
                fields=[
                    "shift",
                    "shift_date",
                    "is_active",
                ],
                name="shift_assignment_shift_idx",
            ),
        ]

        permissions = [
            (
                "view_shift_assignment_management",
                "Can view shift assignment management",
            ),
            (
                "create_shift_assignment_management",
                "Can create shift assignment",
            ),
            (
                "edit_shift_assignment_management",
                "Can edit shift assignment",
            ),
            (
                "delete_shift_assignment_management",
                "Can delete shift assignment",
            ),
        ]

    def clean(self):
        super().clean()

        errors = {}

        if self.shift_id:
            try:
                shift_is_active = self.shift.is_active
            except Shift.DoesNotExist:
                shift_is_active = False

            if not shift_is_active:
                errors["shift"] = (
                    "An inactive Shift cannot be assigned."
                )

        if (
            self.employee_id
            and self.shift_date
        ):
            duplicate_assignment = (
                ShiftAssignment.objects
                .filter(
                    employee_id=self.employee_id,
                    shift_date=self.shift_date,
                )
                .exclude(
                    pk=self.pk,
                )
            )

            if duplicate_assignment.exists():
                errors["shift_date"] = (
                    "This employee already has a Shift "
                    "assignment for this date."
                )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()

        result = super().save(
            *args,
            **kwargs,
        )

        if self.is_active:
            ShiftAssignmentSuggestion.objects.filter(
                employee_id=self.employee_id,
                shift_date=self.shift_date,
                status=(
                    ShiftAssignmentSuggestion
                    .STATUS_PENDING
                ),
            ).update(
                status=(
                    ShiftAssignmentSuggestion
                    .STATUS_OBSOLETE
                ),
                has_conflict=True,
                conflict_reason=(
                    "A date-specific Shift assignment already "
                    "exists for this employee and date."
                ),
            )

        return result

    @classmethod
    def get_active_assignment(
        cls,
        employee,
        shift_date,
    ):
        """
        Return the active one-day assignment for an employee and date.
        """
        if (
            not employee
            or not shift_date
        ):
            return None

        return (
            cls.objects
            .select_related(
                "employee",
                "employee__user",
                "shift",
            )
            .filter(
                employee=employee,
                shift_date=shift_date,
                is_active=True,
            )
            .first()
        )

    @classmethod
    def get_effective_shift(
        cls,
        employee,
        shift_date,
    ):
        """
        Resolve the Shift for an employee and date.

        Priority:
        1. Active one-day ShiftAssignment.
        2. Employee Profile.shift.
        3. None.
        """
        if not employee:
            return None

        assignment = cls.get_active_assignment(
            employee=employee,
            shift_date=shift_date,
        )

        if assignment:
            return assignment.shift

        user = getattr(
            employee,
            "user",
            None,
        )

        profile = getattr(
            user,
            "profile",
            None,
        )

        if profile:
            return getattr(
                profile,
                "shift",
                None,
            )

        return None

    @classmethod
    def get_effective_shift_name(
        cls,
        employee,
        shift_date,
    ):
        shift = cls.get_effective_shift(
            employee=employee,
            shift_date=shift_date,
        )

        if shift:
            return shift.name

        return "Not assigned"

    @property
    def employee_user(self):
        return self.employee.user

    @property
    def employee_name(self):
        user = getattr(
            self.employee,
            "user",
            None,
        )

        if user:
            return (
                user.get_full_name()
                or self.employee.machine_name
                or user.username
            )

        return (
            self.employee.machine_name
            or str(self.employee.enrollid)
        )

    @property
    def shift_name(self):
        if self.shift:
            return self.shift.name

        return "Not assigned"

    @property
    def status_display(self):
        return (
            "Active"
            if self.is_active
            else "Inactive"
        )

    def __str__(self):
        return (
            f"{self.employee_name} - "
            f"{self.shift_name} - "
            f"{self.shift_date} - "
            f"{self.status_display}"
        )


class ShiftAssignmentSuggestion(models.Model):
    """
    Stores an attendance-based suggestion for a temporary,
    date-specific Shift assignment.

    A suggestion does not change Profile.shift and does not create
    a ShiftAssignment automatically. An administrator must approve
    it using the dedicated approval action.
    """

    STATUS_PENDING = "pending"
    STATUS_APPROVED = "approved"
    STATUS_REJECTED = "rejected"
    STATUS_OBSOLETE = "obsolete"

    STATUS_CHOICES = [
        (
            STATUS_PENDING,
            "Pending",
        ),
        (
            STATUS_APPROVED,
            "Approved",
        ),
        (
            STATUS_REJECTED,
            "Rejected",
        ),
        (
            STATUS_OBSOLETE,
            "Obsolete",
        ),
    ]

    CONFIDENCE_HIGH = "high"
    CONFIDENCE_MEDIUM = "medium"
    CONFIDENCE_LOW = "low"

    CONFIDENCE_CHOICES = [
        (
            CONFIDENCE_HIGH,
            "High",
        ),
        (
            CONFIDENCE_MEDIUM,
            "Medium",
        ),
        (
            CONFIDENCE_LOW,
            "Low",
        ),
    ]

    employee = models.ForeignKey(
        AttendanceUserMap,
        on_delete=models.CASCADE,
        related_name="shift_suggestions",
    )

    shift = models.ForeignKey(
        Shift,
        on_delete=models.PROTECT,
        related_name="shift_suggestions",
    )

    shift_date = models.DateField(
        db_index=True,
    )

    first_punch_date = models.DateField()

    first_punch_time = models.TimeField()

    last_punch_date = models.DateField(
        null=True,
        blank=True,
    )

    last_punch_time = models.TimeField(
        null=True,
        blank=True,
    )

    confidence = models.CharField(
        max_length=10,
        choices=CONFIDENCE_CHOICES,
        default=CONFIDENCE_MEDIUM,
        db_index=True,
    )

    status = models.CharField(
        max_length=10,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING,
        db_index=True,
    )

    detection_note = models.TextField(
        blank=True,
        null=True,
    )

    has_conflict = models.BooleanField(
        default=False,
        db_index=True,
    )

    conflict_reason = models.TextField(
        blank=True,
        null=True,
    )

    reviewed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_shift_suggestions",
    )

    reviewed_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        ordering = [
            "-shift_date",
            "employee__enrollid",
        ]

        constraints = [
            models.UniqueConstraint(
                fields=[
                    "employee",
                    "shift_date",
                ],
                name=(
                    "unique_employee_shift_"
                    "suggestion_per_date"
                ),
            ),
        ]

        indexes = [
            models.Index(
                fields=[
                    "employee",
                    "shift_date",
                    "status",
                ],
                name="shift_sug_emp_date_idx",
            ),
            models.Index(
                fields=[
                    "status",
                    "shift_date",
                ],
                name="shift_sug_status_date_idx",
            ),
            models.Index(
                fields=[
                    "confidence",
                    "status",
                ],
                name="shift_sug_conf_status_idx",
            ),
            models.Index(
                fields=[
                    "shift",
                    "status",
                    "shift_date",
                ],
                name="shift_sug_shift_status_idx",
            ),
        ]

        permissions = [
            (
                "view_shift_suggestion_management",
                "Can view shift suggestions",
            ),
            (
                "sync_shift_suggestion_management",
                "Can sync shift suggestions",
            ),
            (
                "edit_shift_suggestion_management",
                "Can edit shift suggestion",
            ),
            (
                "approve_shift_suggestion_management",
                "Can approve shift suggestion",
            ),
            (
                "reject_shift_suggestion_management",
                "Can reject shift suggestion",
            ),
            (
                "delete_shift_suggestion_management",
                "Can delete shift suggestion",
            ),
        ]

    def clean(self):
        super().clean()

        errors = {}

        if self.shift_id:
            try:
                shift_is_active = self.shift.is_active
            except Shift.DoesNotExist:
                shift_is_active = False

            if not shift_is_active:
                errors["shift"] = (
                    "An inactive Shift cannot be suggested."
                )

        if (
            self.first_punch_date
            and self.shift_date
            and self.first_punch_date
            != self.shift_date
        ):
            errors["first_punch_date"] = (
                "The first punch date must match the "
                "suggestion Shift date."
            )

        if (
            self.last_punch_date
            and not self.last_punch_time
        ):
            errors["last_punch_time"] = (
                "A last punch time is required when a "
                "last punch date is provided."
            )

        if (
            self.last_punch_time
            and not self.last_punch_date
        ):
            errors["last_punch_date"] = (
                "A last punch date is required when a "
                "last punch time is provided."
            )

        if (
            self.last_punch_date
            and self.first_punch_date
            and self.last_punch_date
            < self.first_punch_date
        ):
            errors["last_punch_date"] = (
                "The last punch date cannot be before "
                "the first punch date."
            )

        if (
            self.last_punch_date
            == self.first_punch_date
            and self.last_punch_time
            and self.first_punch_time
            and self.last_punch_time
            < self.first_punch_time
        ):
            errors["last_punch_time"] = (
                "The last punch time cannot be before "
                "the first punch time on the same date."
            )

        if (
            self.employee_id
            and self.shift_date
            and self.status
            == self.STATUS_PENDING
        ):
            active_assignment_exists = (
                ShiftAssignment.objects
                .filter(
                    employee_id=self.employee_id,
                    shift_date=self.shift_date,
                    is_active=True,
                )
                .exists()
            )

            if active_assignment_exists:
                errors["shift_date"] = (
                    "A pending suggestion cannot be saved "
                    "because this employee already has an "
                    "active Shift assignment for this date."
                )

        if (
            self.employee_id
            and self.shift_date
        ):
            duplicate_suggestion = (
                ShiftAssignmentSuggestion.objects
                .filter(
                    employee_id=self.employee_id,
                    shift_date=self.shift_date,
                )
                .exclude(
                    pk=self.pk,
                )
            )

            if duplicate_suggestion.exists():
                errors["shift_date"] = (
                    "This employee already has a Shift "
                    "suggestion for this date."
                )

        if (
            self.status == self.STATUS_APPROVED
            and not self.reviewed_by_id
        ):
            errors["reviewed_by"] = (
                "An approved suggestion must have a reviewer."
            )

        if (
            self.status
            in [
                self.STATUS_APPROVED,
                self.STATUS_REJECTED,
            ]
            and not self.reviewed_at
        ):
            errors["reviewed_at"] = (
                "A reviewed suggestion must have a review time."
            )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()

        return super().save(
            *args,
            **kwargs,
        )

    @property
    def employee_user(self):
        return self.employee.user

    @property
    def employee_name(self):
        user = getattr(
            self.employee,
            "user",
            None,
        )

        if user:
            return (
                user.get_full_name()
                or self.employee.machine_name
                or user.username
            )

        return (
            self.employee.machine_name
            or str(self.employee.enrollid)
        )

    @property
    def shift_name(self):
        if self.shift:
            return self.shift.name

        return "Not assigned"

    @property
    def is_pending(self):
        return (
            self.status
            == self.STATUS_PENDING
        )

    @property
    def is_approved(self):
        return (
            self.status
            == self.STATUS_APPROVED
        )

    @property
    def is_rejected(self):
        return (
            self.status
            == self.STATUS_REJECTED
        )

    @property
    def is_obsolete(self):
        return (
            self.status
            == self.STATUS_OBSOLETE
        )

    @property
    def used_first_punch_only(self):
        return not bool(
            self.last_punch_date
            and self.last_punch_time
        )

    @property
    def punch_summary(self):
        first_punch = (
            f"{self.first_punch_date} "
            f"{self.first_punch_time}"
        )

        if self.used_first_punch_only:
            return (
                f"First punch: {first_punch}; "
                f"last punch unavailable"
            )

        return (
            f"First punch: {first_punch}; "
            f"last punch: "
            f"{self.last_punch_date} "
            f"{self.last_punch_time}"
        )

    def __str__(self):
        return (
            f"{self.employee_name} - "
            f"{self.shift_name} - "
            f"{self.shift_date} "
            f"({self.get_status_display()})"
        )