from django.core.exceptions import ValidationError
from django.db import models
from django.contrib.auth.models import User

from accounts.models import AttendanceUserMap
from shifts.models import Shift


class ShiftAssignment(models.Model):
    """
    Stores a temporary, date-specific shift override.

    The employee's normal/default shift remains stored in Profile.shift.
    This assignment applies only on shift_date.
    """

    employee = models.ForeignKey(
        AttendanceUserMap,
        on_delete=models.CASCADE,
        related_name='assigned_shifts'
    )

    shift = models.ForeignKey(
        Shift,
        on_delete=models.PROTECT,
        related_name='shift_assignments'
    )

    shift_date = models.DateField(
        db_index=True
    )

    notes = models.CharField(
        max_length=255,
        blank=True,
        null=True
    )

    assigned_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_shift_assignments'
    )

    is_active = models.BooleanField(
        default=True,
        db_index=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    updated_at = models.DateTimeField(
        auto_now=True
    )

    class Meta:
        ordering = [
            '-shift_date',
            'employee__enrollid'
        ]

        constraints = [
            models.UniqueConstraint(
                fields=[
                    'employee',
                    'shift_date'
                ],
                name='unique_employee_shift_assignment_per_date'
            )
        ]

        indexes = [
            models.Index(
                fields=[
                    'employee',
                    'shift_date',
                    'is_active'
                ],
                name='shift_emp_date_active_idx'
            ),
            models.Index(
                fields=[
                    'shift_date',
                    'is_active'
                ],
                name='shift_date_active_idx'
            ),
        ]

        permissions = [
            (
                'view_shift_assignment_management',
                'Can view shift assignment management'
            ),
            (
                'create_shift_assignment_management',
                'Can create shift assignment'
            ),
            (
                'edit_shift_assignment_management',
                'Can edit shift assignment'
            ),
            (
                'delete_shift_assignment_management',
                'Can delete shift assignment'
            ),
        ]

    def clean(self):
        super().clean()

        if self.shift_id and not self.shift.is_active:
            raise ValidationError({
                'shift': (
                    'An inactive shift cannot be assigned.'
                )
            })

        duplicate_assignment = (
            ShiftAssignment.objects
            .filter(
                employee=self.employee,
                shift_date=self.shift_date
            )
            .exclude(pk=self.pk)
        )

        if duplicate_assignment.exists():
            raise ValidationError({
                'shift_date': (
                    'This employee already has a shift '
                    'assignment for this date.'
                )
            })

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    @property
    def employee_user(self):
        return self.employee.user

    @property
    def employee_name(self):
        user = self.employee.user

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

    def __str__(self):
        status = (
            'Active'
            if self.is_active
            else 'Inactive'
        )

        return (
            f'{self.employee_name} - '
            f'{self.shift.name} - '
            f'{self.shift_date} - '
            f'{status}'
        )


class ShiftAssignmentSuggestion(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    ]

    CONFIDENCE_CHOICES = [
        ('high', 'High'),
        ('medium', 'Medium'),
        ('low', 'Low'),
    ]

    employee = models.ForeignKey(
        AttendanceUserMap,
        on_delete=models.CASCADE,
        related_name='shift_suggestions'
    )

    shift = models.ForeignKey(
        Shift,
        on_delete=models.PROTECT,
        related_name='shift_suggestions'
    )

    shift_date = models.DateField(
        db_index=True
    )

    first_punch_date = models.DateField()

    first_punch_time = models.TimeField()

    last_punch_date = models.DateField(
        null=True,
        blank=True
    )

    last_punch_time = models.TimeField(
        null=True,
        blank=True
    )

    confidence = models.CharField(
        max_length=10,
        choices=CONFIDENCE_CHOICES,
        default='medium'
    )

    status = models.CharField(
        max_length=10,
        choices=STATUS_CHOICES,
        default='pending',
        db_index=True
    )

    detection_note = models.CharField(
        max_length=255,
        blank=True,
        null=True
    )

    has_conflict = models.BooleanField(
        default=False
    )

    conflict_reason = models.CharField(
        max_length=255,
        blank=True,
        null=True
    )

    reviewed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reviewed_shift_suggestions'
    )

    reviewed_at = models.DateTimeField(
        null=True,
        blank=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    updated_at = models.DateTimeField(
        auto_now=True
    )

    class Meta:
        ordering = [
            '-shift_date',
            'employee__enrollid'
        ]

        constraints = [
            models.UniqueConstraint(
                fields=[
                    'employee',
                    'shift_date',
                    'shift'
                ],
                name='unique_employee_shift_suggestion'
            )
        ]

        indexes = [
            models.Index(
                fields=[
                    'employee',
                    'shift_date',
                    'status'
                ],
                name='shift_sug_emp_date_idx'
            ),
        ]

    def __str__(self):
        employee_name = (
            self.employee.machine_name
            or str(self.employee.enrollid)
        )

        return (
            f'{employee_name} - '
            f'{self.shift.name} - '
            f'{self.shift_date} '
            f'({self.get_status_display()})'
        )