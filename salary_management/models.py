from django.db import models
from django.contrib.auth.models import User


class EmployeeSalary(models.Model):
    employee = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name='employee_salary'
    )

    monthly_salary = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    is_active = models.BooleanField(default=True)

    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='created_employee_salaries'
    )

    updated_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='updated_employee_salaries'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['employee__username']
        permissions = [
            ('view_salary_management', 'Can view salary management'),
            ('create_salary', 'Can create salary'),
            ('edit_salary', 'Can edit salary'),
            ('approve_salary', 'Can approve salary'),
            ('delete_salary', 'Can delete salary'),
            ('unlock_salary', 'Can unlock approved salary'),
        ]

    def __str__(self):
        return f"{self.employee.username} - {self.monthly_salary}"


class MonthlySalarySheet(models.Model):
    STATUS_CHOICES = [
        ('draft', 'Draft'),
        ('approved', 'Approved'),
    ]

    employee = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='monthly_salary_sheets'
    )

    year = models.PositiveIntegerField()
    month = models.PositiveIntegerField()

    # Fixed monthly salary copied from EmployeeSalary at generation time.
    base_salary = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    month_days = models.PositiveIntegerField(default=30)

    expected_daily_hours = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=12
    )

    expected_monthly_hours = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=0
    )

    per_day_salary = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    per_hour_salary = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    # System attendance summary
    present_days = models.PositiveIntegerField(default=0)
    leave_days = models.PositiveIntegerField(default=0)
    absent_days = models.PositiveIntegerField(default=0)
    late_days = models.PositiveIntegerField(default=0)
    early_out_days = models.PositiveIntegerField(default=0)

    worked_minutes = models.PositiveIntegerField(default=0)
    expected_work_minutes = models.PositiveIntegerField(default=0)
    less_work_minutes = models.PositiveIntegerField(default=0)

    # System suggestion values.
    # These are only suggestions. They do not automatically cut salary unless admin applies/overrides them.
    suggested_absent_days = models.PositiveIntegerField(default=0)
    suggested_leave_days = models.PositiveIntegerField(default=0)
    suggested_less_work_minutes = models.PositiveIntegerField(default=0)

    suggested_absent_deduction = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    suggested_leave_deduction = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    suggested_less_work_deduction = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    # Backward-compatible fields from old version.
    # Keep these so old pages/data do not break.
    absent_deduction = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    leave_deduction = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    less_work_deduction = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    # Admin override values.
    # Admin can decide how many absent/leave days to deduct.
    admin_absent_deduct_days = models.PositiveIntegerField(default=0)
    admin_leave_deduct_days = models.PositiveIntegerField(default=0)

    admin_absent_deduction = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    admin_leave_deduction = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    admin_less_work_deduction = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    admin_override_reason = models.TextField(
        blank=True,
        null=True
    )

    admin_override_updated_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='salary_override_updates'
    )

    admin_override_updated_at = models.DateTimeField(
        blank=True,
        null=True
    )

    # Extra manual adjustment history totals from SalaryAdjustment table.
    manual_deduction = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    bonus_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    total_deduction = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    final_salary = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    # Optional exact final salary override.
    # If this is filled, it becomes the final salary.
    manual_final_salary = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        blank=True,
        null=True
    )

    manual_final_salary_reason = models.TextField(
        blank=True,
        null=True
    )

    manual_final_salary_updated_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='manual_final_salary_updates'
    )

    manual_final_salary_updated_at = models.DateTimeField(
        blank=True,
        null=True
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='draft'
    )

    generated_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='generated_salary_sheets'
    )

    approved_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='approved_salary_sheets'
    )

    approved_at = models.DateTimeField(blank=True, null=True)

    unlocked_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='unlocked_salary_sheets'
    )

    unlocked_at = models.DateTimeField(blank=True, null=True)

    unlock_reason = models.TextField(
        blank=True,
        null=True
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-year', '-month', 'employee__username']
        unique_together = ('employee', 'year', 'month')

    def __str__(self):
        return f"{self.employee.username} - {self.month}/{self.year}"

    @property
    def normal_final_salary(self):
        return (
            self.base_salary
            - self.admin_absent_deduction
            - self.admin_leave_deduction
            - self.admin_less_work_deduction
            - self.manual_deduction
            + self.bonus_amount
        )

    @property
    def total_salary_deduction(self):
        return (
            self.admin_absent_deduction
            + self.admin_leave_deduction
            + self.admin_less_work_deduction
            + self.manual_deduction
        )


class SalaryAdjustment(models.Model):
    ADJUSTMENT_TYPE_CHOICES = [
        ('deduction', 'Deduction'),
        ('bonus', 'Bonus'),
    ]

    salary_sheet = models.ForeignKey(
        MonthlySalarySheet,
        on_delete=models.CASCADE,
        related_name='adjustments'
    )

    adjustment_type = models.CharField(
        max_length=20,
        choices=ADJUSTMENT_TYPE_CHOICES
    )

    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2
    )

    reason = models.TextField()

    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='created_salary_adjustments'
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.salary_sheet} - {self.adjustment_type} - {self.amount}"