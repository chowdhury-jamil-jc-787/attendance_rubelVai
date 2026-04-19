from django.db import models
from django.contrib.auth.models import User
from accounts.models import AttendanceUserMap
from shifts.models import Shift


class ShiftAssignment(models.Model):
    employee = models.ForeignKey(
        AttendanceUserMap,
        on_delete=models.CASCADE,
        related_name='assigned_shifts'
    )
    shift = models.ForeignKey(
        Shift,
        on_delete=models.CASCADE,
        related_name='shift_assignments'
    )
    shift_date = models.DateField()
    notes = models.CharField(max_length=255, blank=True, null=True)
    assigned_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_shift_assignments'
    )
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-shift_date', 'employee__enrollid']
        unique_together = ('employee', 'shift_date')

    def __str__(self):
        return f"{self.employee.machine_name} - {self.shift.name} - {self.shift_date}"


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
        on_delete=models.CASCADE,
        related_name='shift_suggestions'
    )
    shift_date = models.DateField()

    first_punch_date = models.DateField()
    first_punch_time = models.TimeField()
    last_punch_date = models.DateField(null=True, blank=True)
    last_punch_time = models.TimeField(null=True, blank=True)

    confidence = models.CharField(
        max_length=10,
        choices=CONFIDENCE_CHOICES,
        default='medium'
    )
    status = models.CharField(
        max_length=10,
        choices=STATUS_CHOICES,
        default='pending'
    )

    detection_note = models.CharField(max_length=255, blank=True, null=True)

    has_conflict = models.BooleanField(default=False)
    conflict_reason = models.CharField(max_length=255, blank=True, null=True)

    reviewed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reviewed_shift_suggestions'
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-shift_date', 'employee__enrollid']
        unique_together = ('employee', 'shift_date', 'shift')

    def __str__(self):
        return f"{self.employee.machine_name} - {self.shift.name} - {self.shift_date} ({self.status})"