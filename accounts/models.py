from django.db import models
from django.contrib.auth.models import User


class AttendanceUserMap(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='attendance_map')
    enrollid = models.IntegerField(unique=True)
    machine_name = models.CharField(max_length=255, blank=True, null=True)
    default_password = models.CharField(max_length=128, blank=True, null=True)
    is_synced = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.enrollid} -> {self.user.username}"