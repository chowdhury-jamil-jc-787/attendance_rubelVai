from django.db import models
from django.contrib.auth.models import User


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

    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='created_leave_applications'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        permissions = [
            ('view_leave_management', 'Can view leave management'),
            ('create_leave', 'Can create leave'),
            ('edit_leave', 'Can edit leave'),
            ('delete_leave', 'Can delete leave'),
            ('approve_leave', 'Can approve leave'),
            ('reject_leave', 'Can reject leave'),
        ]

    def __str__(self):
        return f"{self.employee.username} - Leave #{self.id}"

    @property
    def total_days(self):
        return self.leave_dates.count()

    @property
    def approved_days(self):
        return self.leave_dates.filter(
            status=LeaveApplicationDate.STATUS_APPROVED
        ).count()

    @property
    def rejected_days(self):
        return self.leave_dates.filter(
            status=LeaveApplicationDate.STATUS_REJECTED
        ).count()

    @property
    def pending_days(self):
        return self.leave_dates.filter(
            status=LeaveApplicationDate.STATUS_PENDING
        ).count()

    @property
    def date_list(self):
        return ", ".join([
            item.leave_date.strftime("%Y-%m-%d")
            for item in self.leave_dates.all().order_by('leave_date')
        ])

    @property
    def approved_date_list(self):
        return ", ".join([
            item.leave_date.strftime("%Y-%m-%d")
            for item in self.leave_dates.filter(
                status=LeaveApplicationDate.STATUS_APPROVED
            ).order_by('leave_date')
        ])

    @property
    def rejected_date_list(self):
        return ", ".join([
            item.leave_date.strftime("%Y-%m-%d")
            for item in self.leave_dates.filter(
                status=LeaveApplicationDate.STATUS_REJECTED
            ).order_by('leave_date')
        ])

    def update_status_from_dates(self):
        total = self.leave_dates.count()
        approved = self.leave_dates.filter(
            status=LeaveApplicationDate.STATUS_APPROVED
        ).count()
        rejected = self.leave_dates.filter(
            status=LeaveApplicationDate.STATUS_REJECTED
        ).count()
        pending = self.leave_dates.filter(
            status=LeaveApplicationDate.STATUS_PENDING
        ).count()

        if total == 0 or pending == total:
            self.status = self.STATUS_PENDING
        elif approved == total:
            self.status = self.STATUS_APPROVED
        elif rejected == total:
            self.status = self.STATUS_REJECTED
        else:
            self.status = self.STATUS_PARTIALLY_APPROVED

        self.save(update_fields=['status', 'updated_at'])


class LeaveApplicationDate(models.Model):
    STATUS_PENDING = 'pending'
    STATUS_APPROVED = 'approved'
    STATUS_REJECTED = 'rejected'

    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_APPROVED, 'Approved'),
        (STATUS_REJECTED, 'Rejected'),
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

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['leave_date']
        unique_together = ('leave_application', 'leave_date')

    def __str__(self):
        return f"{self.leave_application.employee.username} - {self.leave_date} - {self.status}"