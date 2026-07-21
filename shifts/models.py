from django.db import models


class Shift(models.Model):
    SHIFT_CATEGORY_CHOICES = [
        ('regular', 'Regular'),
        ('special', 'Special'),
    ]

    name = models.CharField(
        max_length=100,
        unique=True
    )

    category = models.CharField(
        max_length=20,
        choices=SHIFT_CATEGORY_CHOICES,
        default='regular'
    )

    login_start = models.TimeField()
    login_end = models.TimeField()
    logout_start = models.TimeField()
    logout_end = models.TimeField()

    duration_hours = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=12.00
    )

    crosses_midnight = models.BooleanField(
        default=False
    )

    is_active = models.BooleanField(
        default=True
    )

    description = models.TextField(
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
        ordering = ['name']

        permissions = [
            (
                'view_shift_management',
                'Can view shift management'
            ),
            (
                'create_shift_management',
                'Can create shift'
            ),
            (
                'edit_shift_management',
                'Can edit shift'
            ),
            (
                'delete_shift_management',
                'Can delete shift'
            ),
        ]

    def __str__(self):
        return (
            f"{self.name} - "
            f"{self.get_category_display()}"
        )