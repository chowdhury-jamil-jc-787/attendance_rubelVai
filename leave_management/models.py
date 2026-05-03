from django.db import models
from django.contrib.auth.models import User


class LeaveApplication(models.Model):
    employee = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='leave_applications'
    )

    reason = models.TextField(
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
        ]

    def __str__(self):
        return f"{self.employee.username} - Leave #{self.id}"

    @property
    def total_days(self):
        return self.leave_dates.count()

    @property
    def date_list(self):
        return ", ".join([
            item.leave_date.strftime("%Y-%m-%d")
            for item in self.leave_dates.all().order_by('leave_date')
        ])


class LeaveApplicationDate(models.Model):
    leave_application = models.ForeignKey(
        LeaveApplication,
        on_delete=models.CASCADE,
        related_name='leave_dates'
    )

    leave_date = models.DateField()

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['leave_date']
        unique_together = ('leave_application', 'leave_date')

    def __str__(self):
        return f"{self.leave_application.employee.username} - {self.leave_date}"