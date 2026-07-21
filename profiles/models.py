from django.db import models
from django.contrib.auth.models import User


class Factory(models.Model):
    STATUS_CHOICES = [
        ('active', 'Active'),
        ('inactive', 'Inactive'),
    ]

    factory_name = models.CharField(max_length=100)
    factory_no = models.CharField(max_length=20)
    factory_status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='active'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'factory'
        ordering = ['factory_name', 'factory_no']
        unique_together = ('factory_name', 'factory_no')

    def __str__(self):
        return f"{self.factory_name} - {self.factory_no}"


class Department(models.Model):
    STATUS_CHOICES = [
        ('active', 'Active'),
        ('inactive', 'Inactive'),
    ]

    department_name = models.CharField(
        max_length=150,
        unique=True
    )

    department_status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='active'
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    updated_at = models.DateTimeField(
        auto_now=True
    )

    class Meta:
        db_table = 'department'
        ordering = ['department_name']

    def __str__(self):
        return self.department_name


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

    SHIFT_CATEGORY_CHOICES = [
        ('regular', 'Regular'),
        ('special', 'Special'),
    ]

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name='profile'
    )

    enrollid = models.IntegerField(
        unique=True
    )

    machine_name = models.CharField(
        max_length=255,
        blank=True,
        null=True
    )

    father_name = models.CharField(
        max_length=255,
        blank=True,
        null=True
    )

    father_mobile_no = models.CharField(
        max_length=20,
        blank=True,
        null=True
    )

    father_nid = models.CharField(
        max_length=50,
        blank=True,
        null=True
    )

    address = models.TextField(
        blank=True,
        null=True
    )

    mobile_no = models.CharField(
        max_length=20,
        blank=True,
        null=True
    )

    nid_number = models.CharField(
        max_length=50,
        blank=True,
        null=True
    )

    nid_pic = models.ImageField(
        upload_to='profiles/nid/',
        blank=True,
        null=True
    )

    profile_pic = models.ImageField(
        upload_to='profiles/profile/',
        blank=True,
        null=True
    )

    factory = models.ForeignKey(
        Factory,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='profiles'
    )

    department = models.ForeignKey(
        Department,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='profiles'
    )

    shift = models.ForeignKey(
        'shifts.Shift',
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='profiles'
    )

    shift_category = models.CharField(
        max_length=20,
        choices=SHIFT_CATEGORY_CHOICES,
        blank=True,
        null=True
    )

    blood_group = models.CharField(
        max_length=5,
        choices=BLOOD_GROUP_CHOICES,
        blank=True,
        null=True
    )

    designation = models.CharField(
        max_length=150,
        blank=True,
        null=True
    )

    birthday = models.DateField(
        blank=True,
        null=True
    )

    joining_date = models.DateField(
        blank=True,
        null=True
    )

    bank_account_no = models.CharField(
        max_length=100,
        blank=True,
        null=True
    )

    nominee_name = models.CharField(
        max_length=255,
        blank=True,
        null=True
    )

    nominee_phone_no = models.CharField(
        max_length=20,
        blank=True,
        null=True
    )

    emergency_contact_name = models.CharField(
        max_length=255,
        blank=True,
        null=True
    )

    emergency_contact_no = models.CharField(
        max_length=20,
        blank=True,
        null=True
    )

    is_active = models.BooleanField(
        default=True
    )

    gender = models.CharField(
        max_length=20,
        choices=GENDER_CHOICES,
        blank=True,
        null=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    updated_at = models.DateTimeField(
        auto_now=True
    )

    class Meta:
        ordering = ['enrollid']

    def __str__(self):
        return (
            f"{self.user.username} - "
            f"{self.enrollid}"
        )

    @property
    def factory_display_name(self):
        if self.factory:
            return str(self.factory)

        return ''

    @property
    def department_display_name(self):
        if self.department:
            return (
                self.department.department_name
            )

        return ''