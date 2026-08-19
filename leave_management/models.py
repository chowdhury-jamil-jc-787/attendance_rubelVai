from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone


class LeaveApplication(models.Model):
    STATUS_PENDING = 'pending'
    STATUS_APPROVED = 'approved'
    STATUS_REJECTED = 'rejected'
    STATUS_PARTIALLY_APPROVED = 'partially_approved'

    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_APPROVED, 'Approved'),
        (STATUS_REJECTED, 'Rejected'),
        (STATUS_PARTIALLY_APPROVED, 'Partially Approved'),
    ]

    employee = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='leave_applications'
    )

    reason = models.TextField(
        blank=True,
        null=True
    )

    status = models.CharField(
        max_length=30,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING
    )

    admin_note = models.TextField(
        blank=True,
        null=True
    )

    reviewed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='reviewed_leave_applications'
    )

    reviewed_at = models.DateTimeField(
        blank=True,
        null=True
    )

    is_locked = models.BooleanField(
        default=False,
        db_index=True
    )

    locked_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='locked_leave_applications'
    )

    locked_at = models.DateTimeField(
        blank=True,
        null=True
    )

    unlocked_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='unlocked_leave_applications'
    )

    unlocked_at = models.DateTimeField(
        blank=True,
        null=True
    )

    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='created_leave_applications'
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    updated_at = models.DateTimeField(
        auto_now=True
    )

    class Meta:
        ordering = ['-created_at']
        permissions = [
            (
                'view_leave_management',
                'Can view leave management'
            ),
            (
                'create_leave',
                'Can create leave'
            ),
            (
                'edit_leave',
                'Can edit leave'
            ),
            (
                'delete_leave',
                'Can delete leave'
            ),
            (
                'approve_leave',
                'Can approve leave'
            ),
            (
                'reject_leave',
                'Can reject leave'
            ),
            (
                'lock_leave',
                'Can lock leave'
            ),
            (
                'unlock_leave',
                'Can unlock finalized leave'
            ),
        ]

    def __str__(self):
        return (
            f"{self.employee.username} - "
            f"Leave #{self.id}"
        )

    @property
    def total_days(self):
        return self.leave_dates.count()

    @property
    def approved_days(self):
        return self.leave_dates.filter(
            status=(
                LeaveApplicationDate
                .STATUS_APPROVED
            )
        ).count()

    @property
    def rejected_days(self):
        return self.leave_dates.filter(
            status=(
                LeaveApplicationDate
                .STATUS_REJECTED
            )
        ).count()

    @property
    def pending_days(self):
        return self.leave_dates.filter(
            status=(
                LeaveApplicationDate
                .STATUS_PENDING
            )
        ).count()

    @property
    def is_finalized(self):
        return self.status in {
            self.STATUS_APPROVED,
            self.STATUS_REJECTED,
            self.STATUS_PARTIALLY_APPROVED,
        }

    @property
    def can_be_edited(self):
        return not self.is_locked

    @property
    def date_list(self):
        return ", ".join([
            item.leave_date.strftime(
                "%Y-%m-%d"
            )
            for item in (
                self.leave_dates
                .all()
                .order_by(
                    'leave_date'
                )
            )
        ])

    @property
    def approved_date_list(self):
        return ", ".join([
            item.leave_date.strftime(
                "%Y-%m-%d"
            )
            for item in (
                self.leave_dates
                .filter(
                    status=(
                        LeaveApplicationDate
                        .STATUS_APPROVED
                    )
                )
                .order_by(
                    'leave_date'
                )
            )
        ])

    @property
    def rejected_date_list(self):
        return ", ".join([
            item.leave_date.strftime(
                "%Y-%m-%d"
            )
            for item in (
                self.leave_dates
                .filter(
                    status=(
                        LeaveApplicationDate
                        .STATUS_REJECTED
                    )
                )
                .order_by(
                    'leave_date'
                )
            )
        ])

    def lock(
        self,
        user=None
    ):
        """
        Lock the leave application after any approval
        or rejection action.

        A locked leave cannot be edited or reviewed again
        until an administrator explicitly unlocks it.
        """
        current_time = timezone.now()

        self.is_locked = True

        self.locked_at = current_time

        self.locked_by = (
            user
            if (
                user
                and user.is_authenticated
            )
            else None
        )

        self.unlocked_at = None
        self.unlocked_by = None

        self.save(
            update_fields=[
                'is_locked',
                'locked_at',
                'locked_by',
                'unlocked_at',
                'unlocked_by',
                'updated_at',
            ]
        )

    def unlock(
        self,
        user
    ):
        """
        Unlock the leave application.

        The view must ensure that only an administrator
        or a user with the unlock_leave permission can
        call this method.
        """
        if (
            not user
            or not user.is_authenticated
        ):
            raise ValueError(
                (
                    'An authenticated administrator '
                    'is required to unlock leave.'
                )
            )

        current_time = timezone.now()

        self.is_locked = False

        self.unlocked_at = current_time

        self.unlocked_by = user

        self.save(
            update_fields=[
                'is_locked',
                'unlocked_at',
                'unlocked_by',
                'updated_at',
            ]
        )

    def update_status_from_dates(
        self,
        reviewed_by=None,
        lock_after_review=False
    ):
        total = self.leave_dates.count()

        approved = (
            self.leave_dates
            .filter(
                status=(
                    LeaveApplicationDate
                    .STATUS_APPROVED
                )
            )
            .count()
        )

        rejected = (
            self.leave_dates
            .filter(
                status=(
                    LeaveApplicationDate
                    .STATUS_REJECTED
                )
            )
            .count()
        )

        pending = (
            self.leave_dates
            .filter(
                status=(
                    LeaveApplicationDate
                    .STATUS_PENDING
                )
            )
            .count()
        )

        if (
            total == 0
            or pending == total
        ):
            new_status = (
                self.STATUS_PENDING
            )

        elif approved == total:
            new_status = (
                self.STATUS_APPROVED
            )

        elif rejected == total:
            new_status = (
                self.STATUS_REJECTED
            )

        else:
            new_status = (
                self.STATUS_PARTIALLY_APPROVED
            )

        current_time = timezone.now()

        self.status = new_status

        update_fields = [
            'status',
            'updated_at',
        ]

        if (
            reviewed_by
            and reviewed_by.is_authenticated
        ):
            self.reviewed_by = (
                reviewed_by
            )

            self.reviewed_at = (
                current_time
            )

            update_fields.extend([
                'reviewed_by',
                'reviewed_at',
            ])

        if (
            lock_after_review
            and new_status
            != self.STATUS_PENDING
        ):
            self.is_locked = True

            self.locked_at = (
                current_time
            )

            self.locked_by = (
                reviewed_by
                if (
                    reviewed_by
                    and reviewed_by
                    .is_authenticated
                )
                else None
            )

            self.unlocked_at = None
            self.unlocked_by = None

            update_fields.extend([
                'is_locked',
                'locked_at',
                'locked_by',
                'unlocked_at',
                'unlocked_by',
            ])

        self.save(
            update_fields=list(
                dict.fromkeys(
                    update_fields
                )
            )
        )


class LeaveApplicationDate(models.Model):
    STATUS_PENDING = 'pending'
    STATUS_APPROVED = 'approved'
    STATUS_REJECTED = 'rejected'

    STATUS_CHOICES = [
        (
            STATUS_PENDING,
            'Pending'
        ),
        (
            STATUS_APPROVED,
            'Approved'
        ),
        (
            STATUS_REJECTED,
            'Rejected'
        ),
    ]

    leave_application = models.ForeignKey(
        LeaveApplication,
        on_delete=models.CASCADE,
        related_name='leave_dates'
    )

    leave_date = models.DateField()

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING
    )

    admin_note = models.TextField(
        blank=True,
        null=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    class Meta:
        ordering = [
            'leave_date'
        ]

        constraints = [
            models.UniqueConstraint(
                fields=[
                    'leave_application',
                    'leave_date',
                ],
                name=(
                    'unique_leave_application_date'
                )
            )
        ]

    def __str__(self):
        return (
            f"{self.leave_application.employee.username} - "
            f"{self.leave_date} - "
            f"{self.status}"
        )