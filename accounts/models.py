from django.db import models
from django.contrib.auth.models import User


UNKNOWN_DEVICE_ID = "UNKNOWN_DEVICE"


class AttendanceUserMap(models.Model):
    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name='attendance_map'
    )

    device_id = models.CharField(
        max_length=100,
        default=UNKNOWN_DEVICE_ID,
        db_index=True,
        help_text='Attendance machine device ID. If missing, UNKNOWN_DEVICE will be used.'
    )

    enrollid = models.IntegerField(
        db_index=True,
        help_text='Enroll ID from attendance machine. Not unique alone because same enrollid can exist in different devices.'
    )

    machine_name = models.CharField(
        max_length=255,
        blank=True,
        null=True
    )

    default_password = models.CharField(
        max_length=128,
        blank=True,
        null=True
    )

    is_synced = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['device_id', 'enrollid'],
                name='unique_attendance_map_device_enrollid'
            ),
        ]

        permissions = [
            ('view_role_management', 'Can view role management'),
            ('create_role', 'Can create role'),
            ('edit_role', 'Can edit role'),
            ('delete_role', 'Can delete role'),

            ('view_admin_dashboard', 'Can view admin dashboard'),
            ('view_hr_dashboard', 'Can view HR dashboard'),
            ('view_manager_dashboard', 'Can view manager dashboard'),
            ('view_employee_dashboard', 'Can view employee dashboard'),
        ]

    def save(self, *args, **kwargs):
        if not self.device_id:
            self.device_id = UNKNOWN_DEVICE_ID

        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.device_id} / {self.enrollid} -> {self.user.username}"


class AttendanceUserSuggestion(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('approved', 'Approved'),
        ('removed', 'Removed'),
    ]

    FACTORY_CATEGORY_CHOICES = [
        ('rice_factory', 'Rice Factory'),
        ('oil_factory', 'Oil Factory'),
    ]

    FACTORY_NO_CHOICES = [
        ('1', '1'),
        ('2', '2'),
        ('3', '3'),
        ('4', '4'),
        ('5', '5'),
    ]

    device_id = models.CharField(
        max_length=100,
        default=UNKNOWN_DEVICE_ID,
        db_index=True,
        help_text='Attendance machine device ID. If missing, UNKNOWN_DEVICE will be used.'
    )

    enrollid = models.IntegerField(
        db_index=True,
        help_text='Enroll ID from attendance machine. Not unique alone because same enrollid can exist in different devices.'
    )

    machine_name = models.CharField(max_length=255)

    suggested_username = models.CharField(max_length=150)

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='pending'
    )

    # This value will be "regular" or "special".
    # Dropdown options should come from Shift.SHIFT_CATEGORY_CHOICES in the view/template.
    shift_category = models.CharField(
        max_length=20,
        blank=True,
        null=True
    )

    # Example: rice_factory / oil_factory
    factory_category = models.CharField(
        max_length=50,
        choices=FACTORY_CATEGORY_CHOICES,
        blank=True,
        null=True
    )

    # Example: 1 / 2 / 3 / 4 / 5
    factory_no = models.CharField(
        max_length=10,
        choices=FACTORY_NO_CHOICES,
        blank=True,
        null=True
    )

    created_user = models.OneToOneField(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='attendance_user_suggestion'
    )

    created_at = models.DateTimeField(auto_now_add=True)

    reviewed_at = models.DateTimeField(
        blank=True,
        null=True
    )

    reviewed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='reviewed_attendance_user_suggestions'
    )

    class Meta:
        ordering = ['-created_at']

        constraints = [
            models.UniqueConstraint(
                fields=['device_id', 'enrollid'],
                name='unique_attendance_suggestion_device_enrollid'
            ),
        ]

        permissions = [
            ('view_user_suggestions', 'Can view user suggestions'),
            ('sync_user_suggestions', 'Can sync user suggestions'),
            ('approve_user_suggestion', 'Can approve user suggestion'),
            ('remove_user_suggestion', 'Can remove user suggestion'),
        ]

    def save(self, *args, **kwargs):
        if not self.device_id:
            self.device_id = UNKNOWN_DEVICE_ID

        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.device_id} / {self.enrollid} - {self.machine_name} ({self.status})"

    @property
    def device_display_name(self):
        return self.device_id or UNKNOWN_DEVICE_ID

    @property
    def enroll_device_display(self):
        return f"{self.device_display_name} / {self.enrollid}"

    @property
    def factory_display_name(self):
        if not self.factory_category:
            return ''

        factory_map = dict(self.FACTORY_CATEGORY_CHOICES)
        factory_name = factory_map.get(self.factory_category, self.factory_category)

        if self.factory_no:
            return f"{factory_name} {self.factory_no}"

        return factory_name