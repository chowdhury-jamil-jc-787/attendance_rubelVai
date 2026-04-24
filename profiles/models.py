from django.db import models
from django.contrib.auth.models import User


class Profile(models.Model):
    BLOOD_GROUP_CHOICES = [
        ('A+', 'A+'),
        ('A-', 'A-'),
        ('B+', 'B+'),
        ('B-', 'B-'),
        ('AB+', 'AB+'),
        ('AB-', 'AB-'),
        ('O+', 'O+'),
        ('O-', 'O-'),
    ]

    GENDER_CHOICES = [
        ('Male', 'Male'),
        ('Female', 'Female'),
        ('Other', 'Other'),
    ]

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    enrollid = models.IntegerField(unique=True)
    machine_name = models.CharField(max_length=255, blank=True, null=True)
    father_name = models.CharField(max_length=255, blank=True, null=True)
    address = models.TextField(blank=True, null=True)
    mobile_no = models.CharField(max_length=20, blank=True, null=True)
    nid_number = models.CharField(max_length=50, blank=True, null=True)
    nid_pic = models.ImageField(upload_to='profiles/nid/', blank=True, null=True)
    profile_pic = models.ImageField(upload_to='profiles/profile/', blank=True, null=True)
    factory_category = models.CharField(max_length=100, blank=True, null=True)
    factory_no = models.CharField(max_length=100, blank=True, null=True)
    blood_group = models.CharField(max_length=5, choices=BLOOD_GROUP_CHOICES, blank=True, null=True)
    designation = models.CharField(max_length=150, blank=True, null=True)
    birthday = models.DateField(blank=True, null=True)
    department = models.CharField(max_length=150, blank=True, null=True)
    joining_date = models.DateField(blank=True, null=True)
    emergency_contact_name = models.CharField(max_length=255, blank=True, null=True)
    emergency_contact_no = models.CharField(max_length=20, blank=True, null=True)
    is_active = models.BooleanField(default=True)
    gender = models.CharField(max_length=20, choices=GENDER_CHOICES, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.user.username} - {self.enrollid}"