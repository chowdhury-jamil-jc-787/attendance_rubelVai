from datetime import datetime, timedelta

from django.core.exceptions import ValidationError
from django.db import models


class Shift(models.Model):
    CATEGORY_REGULAR = "regular"
    CATEGORY_SPECIAL = "special"

    SHIFT_CATEGORY_CHOICES = [
        (
            CATEGORY_REGULAR,
            "Regular",
        ),
        (
            CATEGORY_SPECIAL,
            "Special",
        ),
    ]

    name = models.CharField(
        max_length=100,
        unique=True,
    )

    category = models.CharField(
        max_length=20,
        choices=SHIFT_CATEGORY_CHOICES,
        default=CATEGORY_REGULAR,
    )

    login_start = models.TimeField()

    login_end = models.TimeField()

    logout_start = models.TimeField()

    logout_end = models.TimeField()

    duration_hours = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=12.00,
    )

    crosses_midnight = models.BooleanField(
        default=False,
    )

    is_active = models.BooleanField(
        default=True,
    )

    description = models.TextField(
        blank=True,
        null=True,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        ordering = [
            "name",
        ]

        indexes = [
            models.Index(
                fields=[
                    "is_active",
                    "name",
                ],
                name="shift_active_name_idx",
            ),
            models.Index(
                fields=[
                    "category",
                    "is_active",
                ],
                name="shift_category_active_idx",
            ),
        ]

        permissions = [
            (
                "view_shift_management",
                "Can view shift management",
            ),
            (
                "create_shift_management",
                "Can create shift",
            ),
            (
                "edit_shift_management",
                "Can edit shift",
            ),
            (
                "delete_shift_management",
                "Can delete shift",
            ),
        ]

    def __str__(self):
        return (
            f"{self.name} - "
            f"{self.get_category_display()}"
        )

    def clean(self):
        super().clean()

        errors = {}

        if (
            self.login_start
            and self.login_end
            and self.login_start > self.login_end
        ):
            errors["login_end"] = (
                "Login end time must be after or equal to "
                "login start time."
            )

        if (
            self.logout_start
            and self.logout_end
            and self.logout_start > self.logout_end
        ):
            errors["logout_end"] = (
                "Logout end time must be after or equal to "
                "logout start time."
            )

        if (
            self.duration_hours is not None
            and self.duration_hours <= 0
        ):
            errors["duration_hours"] = (
                "Shift duration must be greater than zero."
            )

        if (
            not self.crosses_midnight
            and self.login_start
            and self.logout_end
            and self.logout_end < self.login_start
        ):
            errors["crosses_midnight"] = (
                "Enable crosses midnight when the logout window "
                "falls on the following day."
            )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.name = str(
            self.name or ""
        ).strip()

        self.full_clean()

        return super().save(
            *args,
            **kwargs,
        )

    @property
    def display_name(self):
        return self.name

    @property
    def category_display(self):
        return self.get_category_display()

    @property
    def login_window_display(self):
        return (
            f"{self.login_start.strftime('%I:%M %p')} - "
            f"{self.login_end.strftime('%I:%M %p')}"
        )

    @property
    def logout_window_display(self):
        suffix = (
            " next day"
            if self.crosses_midnight
            else ""
        )

        return (
            f"{self.logout_start.strftime('%I:%M %p')} - "
            f"{self.logout_end.strftime('%I:%M %p')}"
            f"{suffix}"
        )

    @property
    def timing_display(self):
        return (
            f"{self.login_window_display} / "
            f"{self.logout_window_display}"
        )

    def get_login_start_datetime(
        self,
        shift_date,
    ):
        if (
            not shift_date
            or not self.login_start
        ):
            return None

        return datetime.combine(
            shift_date,
            self.login_start,
        )

    def get_login_end_datetime(
        self,
        shift_date,
    ):
        if (
            not shift_date
            or not self.login_end
        ):
            return None

        return datetime.combine(
            shift_date,
            self.login_end,
        )

    def get_logout_date(
        self,
        shift_date,
    ):
        if not shift_date:
            return None

        if self.crosses_midnight:
            return (
                shift_date
                + timedelta(days=1)
            )

        return shift_date

    def get_logout_start_datetime(
        self,
        shift_date,
    ):
        logout_date = self.get_logout_date(
            shift_date
        )

        if (
            not logout_date
            or not self.logout_start
        ):
            return None

        return datetime.combine(
            logout_date,
            self.logout_start,
        )

    def get_logout_end_datetime(
        self,
        shift_date,
    ):
        logout_date = self.get_logout_date(
            shift_date
        )

        if (
            not logout_date
            or not self.logout_end
        ):
            return None

        return datetime.combine(
            logout_date,
            self.logout_end,
        )

    def get_scheduled_start_datetime(
        self,
        shift_date,
    ):
        """
        Return the scheduled start boundary used for attendance
        calculations.

        The current attendance rules use login_end as the latest
        allowed arrival time. Therefore, attendance after this
        datetime is considered late.
        """
        return self.get_login_end_datetime(
            shift_date
        )

    def get_scheduled_end_datetime(
        self,
        shift_date,
    ):
        """
        Return the earliest permitted logout boundary.

        Attendance logout before this datetime is considered early.
        """
        return self.get_logout_start_datetime(
            shift_date
        )

    def contains_login_datetime(
        self,
        punch_datetime,
        shift_date,
    ):
        if (
            not punch_datetime
            or not shift_date
        ):
            return False

        login_start_datetime = (
            self.get_login_start_datetime(
                shift_date
            )
        )

        login_end_datetime = (
            self.get_login_end_datetime(
                shift_date
            )
        )

        if (
            not login_start_datetime
            or not login_end_datetime
        ):
            return False

        return (
            login_start_datetime
            <= punch_datetime
            <= login_end_datetime
        )

    def contains_logout_datetime(
        self,
        punch_datetime,
        shift_date,
    ):
        if (
            not punch_datetime
            or not shift_date
        ):
            return False

        logout_start_datetime = (
            self.get_logout_start_datetime(
                shift_date
            )
        )

        logout_end_datetime = (
            self.get_logout_end_datetime(
                shift_date
            )
        )

        if (
            not logout_start_datetime
            or not logout_end_datetime
        ):
            return False

        return (
            logout_start_datetime
            <= punch_datetime
            <= logout_end_datetime
        )

    def calculate_late_minutes(
        self,
        shift_date,
        login_datetime,
    ):
        if (
            not shift_date
            or not login_datetime
        ):
            return 0

        allowed_login_datetime = (
            self.get_scheduled_start_datetime(
                shift_date
            )
        )

        if (
            not allowed_login_datetime
            or login_datetime
            <= allowed_login_datetime
        ):
            return 0

        return max(
            0,
            int(
                (
                    login_datetime
                    - allowed_login_datetime
                ).total_seconds()
                // 60
            ),
        )

    def calculate_early_minutes(
        self,
        shift_date,
        logout_datetime,
    ):
        if (
            not shift_date
            or not logout_datetime
        ):
            return 0

        allowed_logout_datetime = (
            self.get_scheduled_end_datetime(
                shift_date
            )
        )

        if (
            not allowed_logout_datetime
            or logout_datetime
            >= allowed_logout_datetime
        ):
            return 0

        return max(
            0,
            int(
                (
                    allowed_logout_datetime
                    - logout_datetime
                ).total_seconds()
                // 60
            ),
        )