from django.db import models
from django.contrib.auth.models import User
from accounts.models import AttendanceUserMap


class Shift(models.Model):
    name = models.CharField(max_length=100, unique=True)
    login_start = models.TimeField()
    login_end = models.TimeField()
    logout_start = models.TimeField()
    logout_end = models.TimeField()
    duration_hours = models.DecimalField(max_digits=5, decimal_places=2, default=12.00)
    crosses_midnight = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    description = models.TextField(blank=True, null=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name