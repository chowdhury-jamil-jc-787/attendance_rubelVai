from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import models


UNKNOWN_DEVICE_ID = "UNKNOWN_DEVICE"


def normalize_device_id(device_id):
    """
    Return a consistent device ID value.

    Empty, null, or whitespace-only values are stored as
    UNKNOWN_DEVICE.
    """
    if device_id is None:
        return UNKNOWN_DEVICE_ID

    normalized_value = str(device_id).strip()

    return normalized_value or UNKNOWN_DEVICE_ID


class AttendanceUserMap(models.Model):
    """
    Connects a Django user with an attendance-machine identity.

    The combination of device_id and enrollid identifies the employee
    in attendance records. The user's permanent/default Shift remains
    stored in Profile.shift.
    """

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="attendance_map",
    )

    device_id = models.CharField(
        max_length=100,
        default=UNKNOWN_DEVICE_ID,
        db_index=True,
        help_text=(
            "Attendance machine device ID. "
            "If missing, UNKNOWN_DEVICE will be used."
        ),
    )

    enrollid = models.IntegerField(
        db_index=True,
        help_text=(
            "Enroll ID from the attendance machine. "
            "The same enroll ID may exist on different devices."
        ),
    )

    machine_name = models.CharField(
        max_length=255,
        blank=True,
        null=True,
    )

    default_password = models.CharField(
        max_length=128,
        blank=True,
        null=True,
    )

    is_synced = models.BooleanField(
        default=True,
        db_index=True,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    class Meta:
        ordering = [
            "device_id",
            "enrollid",
        ]

        constraints = [
            models.UniqueConstraint(
                fields=[
                    "device_id",
                    "enrollid",
                ],
                name=(
                    "unique_attendance_map_"
                    "device_enrollid"
                ),
            ),
        ]

        indexes = [
            models.Index(
                fields=[
                    "device_id",
                    "enrollid",
                ],
                name="attendance_map_device_idx",
            ),
            models.Index(
                fields=[
                    "is_synced",
                    "device_id",
                ],
                name="attendance_map_sync_idx",
            ),
        ]

        permissions = [
            (
                "view_role_management",
                "Can view role management",
            ),
            (
                "create_role",
                "Can create role",
            ),
            (
                "edit_role",
                "Can edit role",
            ),
            (
                "delete_role",
                "Can delete role",
            ),
            (
                "view_admin_dashboard",
                "Can view admin dashboard",
            ),
            (
                "view_hr_dashboard",
                "Can view HR dashboard",
            ),
            (
                "view_manager_dashboard",
                "Can view manager dashboard",
            ),
            (
                "view_employee_dashboard",
                "Can view employee dashboard",
            ),
        ]

    def clean(self):
        super().clean()

        errors = {}

        self.device_id = normalize_device_id(
            self.device_id
        )

        if self.enrollid is None:
            errors["enrollid"] = (
                "Enroll ID is required."
            )

        if (
            self.machine_name is not None
            and not str(
                self.machine_name
            ).strip()
        ):
            self.machine_name = None

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.device_id = normalize_device_id(
            self.device_id
        )

        if self.machine_name is not None:
            self.machine_name = (
                str(self.machine_name).strip()
                or None
            )

        self.full_clean()

        return super().save(
            *args,
            **kwargs,
        )

    @property
    def normalized_device_id(self):
        return normalize_device_id(
            self.device_id
        )

    @property
    def employee_key(self):
        return (
            f"{self.normalized_device_id}"
            f"|||"
            f"{self.enrollid}"
        )

    @property
    def enroll_device_display(self):
        return (
            f"{self.enrollid} / "
            f"{self.normalized_device_id}"
        )

    @property
    def display_name(self):
        user = getattr(
            self,
            "user",
            None,
        )

        if user:
            return (
                self.machine_name
                or user.get_full_name()
                or user.first_name
                or user.username
            )

        return (
            self.machine_name
            or str(self.enrollid)
        )

    @property
    def profile(self):
        user = getattr(
            self,
            "user",
            None,
        )

        if not user:
            return None

        return getattr(
            user,
            "profile",
            None,
        )

    @property
    def default_shift(self):
        """
        Return the permanent/default Shift from Profile.shift.
        """
        profile = self.profile

        if not profile:
            return None

        return getattr(
            profile,
            "shift",
            None,
        )

    @property
    def default_shift_name(self):
        shift = self.default_shift

        if shift:
            return shift.name

        return "Not assigned"

    def get_active_shift_assignment(
        self,
        shift_date,
    ):
        """
        Return an active one-day Shift assignment for this employee.
        """
        if not shift_date:
            return None

        from shift_assignment.models import (
            ShiftAssignment,
        )

        return (
            ShiftAssignment.objects
            .select_related(
                "shift",
                "assigned_by",
            )
            .filter(
                employee=self,
                shift_date=shift_date,
                is_active=True,
            )
            .first()
        )

    def get_effective_shift(
        self,
        shift_date,
    ):
        """
        Resolve the Shift that applies on a specific date.

        Priority:
        1. Active one-day ShiftAssignment.
        2. Profile.shift permanent/default Shift.
        3. None.
        """
        assignment = (
            self.get_active_shift_assignment(
                shift_date
            )
        )

        if assignment:
            return assignment.shift

        return self.default_shift

    def get_effective_shift_name(
        self,
        shift_date,
    ):
        shift = self.get_effective_shift(
            shift_date
        )

        if shift:
            return shift.name

        return "Not assigned"

    def __str__(self):
        username = (
            self.user.username
            if self.user_id
            else "No user"
        )

        return (
            f"{self.normalized_device_id} / "
            f"{self.enrollid} -> "
            f"{username}"
        )


class AttendanceUserSuggestion(models.Model):
    STATUS_PENDING = "pending"
    STATUS_APPROVED = "approved"
    STATUS_REMOVED = "removed"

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
            STATUS_REMOVED,
            "Removed",
        ),
    ]

    FACTORY_CATEGORY_CHOICES = [
        (
            "rice_factory",
            "Rice Factory",
        ),
        (
            "oil_factory",
            "Oil Factory",
        ),
    ]

    FACTORY_NO_CHOICES = [
        ("1", "1"),
        ("2", "2"),
        ("3", "3"),
        ("4", "4"),
        ("5", "5"),
    ]

    device_id = models.CharField(
        max_length=100,
        default=UNKNOWN_DEVICE_ID,
        db_index=True,
        help_text=(
            "Attendance machine device ID. "
            "If missing, UNKNOWN_DEVICE will be used."
        ),
    )

    enrollid = models.IntegerField(
        db_index=True,
        help_text=(
            "Enroll ID from the attendance machine. "
            "It is unique only together with the device ID."
        ),
    )

    machine_name = models.CharField(
        max_length=255,
    )

    suggested_username = models.CharField(
        max_length=150,
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING,
        db_index=True,
    )

    shift = models.ForeignKey(
        "shifts.Shift",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name=(
            "attendance_user_suggestions"
        ),
        help_text=(
            "Exact permanent/default Shift to assign "
            "to the employee after approval."
        ),
    )

    shift_category = models.CharField(
        max_length=20,
        blank=True,
        null=True,
        help_text=(
            "Legacy Shift category. New approvals should "
            "use the exact Shift field."
        ),
    )

    factory_category = models.CharField(
        max_length=50,
        choices=FACTORY_CATEGORY_CHOICES,
        blank=True,
        null=True,
    )

    factory_no = models.CharField(
        max_length=10,
        choices=FACTORY_NO_CHOICES,
        blank=True,
        null=True,
    )

    created_user = models.OneToOneField(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name=(
            "attendance_user_suggestion"
        ),
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    reviewed_at = models.DateTimeField(
        blank=True,
        null=True,
    )

    reviewed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name=(
            "reviewed_attendance_user_suggestions"
        ),
    )

    class Meta:
        ordering = [
            "-created_at",
        ]

        constraints = [
            models.UniqueConstraint(
                fields=[
                    "device_id",
                    "enrollid",
                ],
                name=(
                    "unique_attendance_suggestion_"
                    "device_enrollid"
                ),
            ),
        ]

        indexes = [
            models.Index(
                fields=[
                    "status",
                    "created_at",
                ],
                name="attendance_sug_status_idx",
            ),
            models.Index(
                fields=[
                    "shift",
                    "status",
                ],
                name="attendance_sug_shift_idx",
            ),
            models.Index(
                fields=[
                    "device_id",
                    "enrollid",
                    "status",
                ],
                name="attendance_sug_device_idx",
            ),
        ]

        permissions = [
            (
                "view_user_suggestions",
                "Can view user suggestions",
            ),
            (
                "sync_user_suggestions",
                "Can sync user suggestions",
            ),
            (
                "approve_user_suggestion",
                "Can approve user suggestion",
            ),
            (
                "remove_user_suggestion",
                "Can remove user suggestion",
            ),
        ]

    def clean(self):
        super().clean()

        errors = {}

        self.device_id = normalize_device_id(
            self.device_id
        )

        if self.enrollid is None:
            errors["enrollid"] = (
                "Enroll ID is required."
            )

        if not str(
            self.machine_name or ""
        ).strip():
            errors["machine_name"] = (
                "Machine name is required."
            )

        if not str(
            self.suggested_username or ""
        ).strip():
            errors["suggested_username"] = (
                "Suggested username is required."
            )

        if (
            self.shift_id
            and not self.shift.is_active
        ):
            errors["shift"] = (
                "An inactive Shift cannot be selected "
                "as the employee's default Shift."
            )

        if (
            self.status
            == self.STATUS_APPROVED
            and not self.created_user_id
        ):
            errors["created_user"] = (
                "An approved suggestion must be linked "
                "to the created user."
            )

        if (
            self.status
            in [
                self.STATUS_APPROVED,
                self.STATUS_REMOVED,
            ]
            and not self.reviewed_at
        ):
            errors["reviewed_at"] = (
                "A reviewed suggestion must have a "
                "review date and time."
            )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.device_id = normalize_device_id(
            self.device_id
        )

        self.machine_name = str(
            self.machine_name or ""
        ).strip()

        self.suggested_username = str(
            self.suggested_username or ""
        ).strip()

        if (
            self.shift
            and not self.shift_category
        ):
            self.shift_category = (
                self.shift.category
            )

        self.full_clean()

        return super().save(
            *args,
            **kwargs,
        )

    @property
    def normalized_device_id(self):
        return normalize_device_id(
            self.device_id
        )

    @property
    def device_display_name(self):
        return self.normalized_device_id

    @property
    def enroll_device_display(self):
        return (
            f"{self.enrollid} / "
            f"{self.device_display_name}"
        )

    @property
    def shift_display_name(self):
        if self.shift:
            return self.shift.name

        if self.shift_category:
            return (
                str(self.shift_category)
                .replace("_", " ")
                .title()
            )

        return "Not assigned"

    @property
    def factory_display_name(self):
        if not self.factory_category:
            return ""

        factory_map = dict(
            self.FACTORY_CATEGORY_CHOICES
        )

        factory_name = factory_map.get(
            self.factory_category,
            self.factory_category,
        )

        if self.factory_no:
            return (
                f"{factory_name} "
                f"{self.factory_no}"
            )

        return factory_name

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
    def is_removed(self):
        return (
            self.status
            == self.STATUS_REMOVED
        )

    def __str__(self):
        return (
            f"{self.normalized_device_id} / "
            f"{self.enrollid} - "
            f"{self.machine_name} "
            f"({self.get_status_display()})"
        )