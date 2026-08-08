from decimal import Decimal

from django.db import models
from django.contrib.auth.models import User
from django.core.validators import MinValueValidator, MaxValueValidator
from django.utils import timezone


# ============================================================
# EMPLOYEE SALARY SETUP
# ============================================================

class EmployeeSalary(models.Model):
    SETUP_STATUS_CHOICES = [
        ('draft', 'Draft'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    ]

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

    # --------------------------------------------------------
    # Salary setup approval
    #
    # Existing salary setups default to approved for backward
    # compatibility. Later, the create/edit workflow can put
    # changed/new setups into Draft and require Admin approval.
    # --------------------------------------------------------

    setup_status = models.CharField(
        max_length=20,
        choices=SETUP_STATUS_CHOICES,
        default='approved'
    )

    setup_approved_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='approved_employee_salary_setups'
    )

    setup_approved_at = models.DateTimeField(
        blank=True,
        null=True
    )

    setup_rejected_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='rejected_employee_salary_setups'
    )

    setup_rejected_at = models.DateTimeField(
        blank=True,
        null=True
    )

    setup_rejection_reason = models.TextField(
        blank=True,
        null=True
    )

    # Used later for protection against two Admins editing
    # the same record at the same time.
    version = models.PositiveIntegerField(default=1)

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

            ('approve_salary_setup', 'Can approve employee salary setup'),
            ('approve_salary_attendance', 'Can approve salary attendance review'),
            ('approve_salary_calculation', 'Can approve salary calculation review'),
            ('approve_payroll_batch', 'Can approve monthly payroll batch'),
            ('post_salary_wallet', 'Can post approved salary to employee wallet'),
            ('close_payroll_batch', 'Can close monthly payroll batch'),
            ('reopen_payroll_batch', 'Can reopen monthly payroll batch'),

            ('view_employee_wallet', 'Can view employee wallet'),
            ('add_wallet_transaction', 'Can add employee wallet transaction'),
            ('delete_wallet_transaction', 'Can delete employee wallet transaction'),

            ('view_company_wallet', 'Can view company wallet'),
            ('add_company_wallet_transaction', 'Can add company wallet transaction'),
            ('delete_company_wallet_transaction', 'Can delete company wallet transaction'),

            ('export_salary_report', 'Can export salary report'),
        ]

    def __str__(self):
        return f"{self.employee.username} - {self.monthly_salary}"


# ============================================================
# MONTHLY PAYROLL BATCH
# ============================================================

class PayrollBatch(models.Model):
    """
    One payroll batch represents one payroll month.

    The system prepares each phase, but an Admin must explicitly
    approve before the batch can move forward.

    Expected workflow:

        draft
            ->
        attendance_review
            ->
        salary_review
            ->
        ready_for_approval
            ->
        approved
            ->
        wallet_posted
            ->
        closed

    A closed batch cannot be edited normally.
    Super Admin can reopen it with a reason.
    """

    STATUS_CHOICES = [
        ('draft', 'Draft'),
        ('attendance_review', 'Attendance Review'),
        ('salary_review', 'Salary Review'),
        ('ready_for_approval', 'Ready for Final Approval'),
        ('approved', 'Payroll Approved'),
        ('wallet_posted', 'Wallet Posted'),
        ('closed', 'Closed'),
    ]

    year = models.PositiveIntegerField()

    month = models.PositiveIntegerField(
        validators=[
            MinValueValidator(1),
            MaxValueValidator(12),
        ]
    )

    status = models.CharField(
        max_length=30,
        choices=STATUS_CHOICES,
        default='draft'
    )

    # --------------------------------------------------------
    # GENERATION
    # --------------------------------------------------------

    generated_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='generated_payroll_batches'
    )

    generated_at = models.DateTimeField(
        blank=True,
        null=True
    )

    # --------------------------------------------------------
    # ATTENDANCE PHASE APPROVAL
    # --------------------------------------------------------

    attendance_approved_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='attendance_approved_payroll_batches'
    )

    attendance_approved_at = models.DateTimeField(
        blank=True,
        null=True
    )

    # --------------------------------------------------------
    # SALARY CALCULATION / REVIEW PHASE APPROVAL
    # --------------------------------------------------------

    salary_review_approved_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='salary_review_approved_payroll_batches'
    )

    salary_review_approved_at = models.DateTimeField(
        blank=True,
        null=True
    )

    # --------------------------------------------------------
    # FINAL PAYROLL APPROVAL
    # --------------------------------------------------------

    final_approved_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='final_approved_payroll_batches'
    )

    final_approved_at = models.DateTimeField(
        blank=True,
        null=True
    )

    # --------------------------------------------------------
    # WALLET POSTING APPROVAL
    # --------------------------------------------------------

    wallet_posted_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='wallet_posted_payroll_batches'
    )

    wallet_posted_at = models.DateTimeField(
        blank=True,
        null=True
    )

    # --------------------------------------------------------
    # MONTH CLOSE
    # --------------------------------------------------------

    closed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='closed_payroll_batches'
    )

    closed_at = models.DateTimeField(
        blank=True,
        null=True
    )

    # --------------------------------------------------------
    # REOPEN
    # --------------------------------------------------------

    reopened_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='reopened_payroll_batches'
    )

    reopened_at = models.DateTimeField(
        blank=True,
        null=True
    )

    reopen_reason = models.TextField(
        blank=True,
        null=True
    )

    # --------------------------------------------------------
    # FINAL APPROVED SNAPSHOT TOTALS
    #
    # We store the totals that Admin approved so later changes
    # cannot silently change the historical approved amount.
    # --------------------------------------------------------

    approved_employee_count = models.PositiveIntegerField(default=0)

    approved_total_base_salary = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=0
    )

    approved_total_deduction = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=0
    )

    approved_total_bonus = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=0
    )

    approved_total_final_salary = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=0
    )

    # --------------------------------------------------------
    # CONCURRENCY PROTECTION
    # --------------------------------------------------------

    version = models.PositiveIntegerField(default=1)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-year', '-month']

        constraints = [
            models.UniqueConstraint(
                fields=['year', 'month'],
                name='unique_payroll_batch_year_month'
            ),
        ]

        indexes = [
            models.Index(
                fields=['year', 'month'],
                name='payroll_batch_period_idx'
            ),
            models.Index(
                fields=['status'],
                name='payroll_batch_status_idx'
            ),
        ]

    def __str__(self):
        return f"Payroll {self.month}/{self.year} - {self.get_status_display()}"

    @property
    def is_closed(self):
        return self.status == 'closed'

    @property
    def is_wallet_posted(self):
        return self.status in ['wallet_posted', 'closed']

    @property
    def is_final_approved(self):
        return self.status in ['approved', 'wallet_posted', 'closed']


# ============================================================
# MONTHLY SALARY SHEET
# ============================================================

class MonthlySalarySheet(models.Model):
    STATUS_CHOICES = [
        ('draft', 'Draft'),
        ('approved', 'Approved'),
    ]

    ATTENDANCE_REVIEW_STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('ready', 'Ready for Admin Review'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    ]

    CALCULATION_REVIEW_STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('ready', 'Ready for Admin Review'),
        ('exception', 'Exception'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
        ('recalculation_required', 'Recalculation Required'),
    ]

    DEDUCTION_DECISION_CHOICES = [
        ('system', 'Use System Calculation'),
        ('no_deduction', 'No Deduction'),
        ('custom', 'Custom Deduction'),
    ]

    WALLET_STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('ready', 'Ready to Credit'),
        ('credited', 'Credited'),
        ('reversed', 'Reversed'),
    ]

    batch = models.ForeignKey(
        PayrollBatch,
        on_delete=models.PROTECT,
        blank=True,
        null=True,
        related_name='salary_sheets'
    )

    employee = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='monthly_salary_sheets'
    )

    year = models.PositiveIntegerField()

    month = models.PositiveIntegerField(
        validators=[
            MinValueValidator(1),
            MaxValueValidator(12),
        ]
    )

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

    present_days = models.PositiveIntegerField(default=0)
    leave_days = models.PositiveIntegerField(default=0)
    absent_days = models.PositiveIntegerField(default=0)
    late_days = models.PositiveIntegerField(default=0)
    early_out_days = models.PositiveIntegerField(default=0)

    worked_minutes = models.PositiveIntegerField(default=0)
    expected_work_minutes = models.PositiveIntegerField(default=0)
    less_work_minutes = models.PositiveIntegerField(default=0)

    attendance_review_status = models.CharField(
        max_length=20,
        choices=ATTENDANCE_REVIEW_STATUS_CHOICES,
        default='pending'
    )

    attendance_pending_reason = models.TextField(
        blank=True,
        null=True
    )

    attendance_exception_reason = models.TextField(
        blank=True,
        null=True
    )

    attendance_snapshot = models.TextField(
        blank=True,
        default=''
    )

    attendance_snapshot_hash = models.CharField(
        max_length=128,
        blank=True,
        default='',
        db_index=True
    )

    attendance_approved_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='approved_salary_attendance_records'
    )

    attendance_approved_at = models.DateTimeField(
        blank=True,
        null=True
    )

    attendance_rejected_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='rejected_salary_attendance_records'
    )

    attendance_rejected_at = models.DateTimeField(
        blank=True,
        null=True
    )

    attendance_rejection_reason = models.TextField(
        blank=True,
        null=True
    )

    suggested_absent_days = models.PositiveIntegerField(default=0)
    suggested_leave_days = models.PositiveIntegerField(default=0)
    suggested_late_days = models.PositiveIntegerField(default=0)
    suggested_early_out_days = models.PositiveIntegerField(default=0)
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

    suggested_late_deduction = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    suggested_early_out_deduction = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    suggested_less_work_deduction = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    system_free_day_allowance = models.PositiveIntegerField(default=2)

    system_eligible_non_working_days = models.PositiveIntegerField(default=0)

    system_chargeable_days = models.PositiveIntegerField(default=0)

    system_total_deduction = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    system_final_salary = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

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

    admin_late_deduction = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    admin_early_out_deduction = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    admin_less_work_deduction = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=0
    )

    deduction_decision = models.CharField(
        max_length=20,
        choices=DEDUCTION_DECISION_CHOICES,
        default='system'
    )

    custom_deduction_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        blank=True,
        null=True
    )

    deduction_decision_reason = models.TextField(
        blank=True,
        null=True
    )

    deduction_decision_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='salary_deduction_decisions'
    )

    deduction_decision_at = models.DateTimeField(
        blank=True,
        null=True
    )

    effective_deduction = models.DecimalField(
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

    calculation_review_status = models.CharField(
        max_length=30,
        choices=CALCULATION_REVIEW_STATUS_CHOICES,
        default='pending',
        db_index=True
    )

    calculation_exception_reason = models.TextField(
        blank=True,
        null=True
    )

    review_message = models.TextField(
        blank=True,
        null=True
    )

    calculated_at = models.DateTimeField(
        blank=True,
        null=True
    )

    calculation_reviewed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='reviewed_salary_calculations'
    )

    calculation_reviewed_at = models.DateTimeField(
        blank=True,
        null=True
    )

    calculation_rejected_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='rejected_salary_calculations'
    )

    calculation_rejected_at = models.DateTimeField(
        blank=True,
        null=True
    )

    calculation_rejection_reason = models.TextField(
        blank=True,
        null=True
    )

    is_recalculation_required = models.BooleanField(default=False)

    recalculation_reason = models.TextField(
        blank=True,
        null=True
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='draft',
        db_index=True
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

    approved_at = models.DateTimeField(
        blank=True,
        null=True
    )

    approved_base_salary = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        blank=True,
        null=True
    )

    approved_total_deduction = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        blank=True,
        null=True
    )

    approved_bonus_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        blank=True,
        null=True
    )

    approved_final_salary = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        blank=True,
        null=True
    )

    is_wallet_credited = models.BooleanField(default=False)

    wallet_status = models.CharField(
        max_length=20,
        choices=WALLET_STATUS_CHOICES,
        default='pending',
        db_index=True
    )

    wallet_ready_at = models.DateTimeField(
        blank=True,
        null=True
    )

    wallet_credited_at = models.DateTimeField(
        blank=True,
        null=True
    )

    wallet_reversed_at = models.DateTimeField(
        blank=True,
        null=True
    )

    wallet_reference = models.CharField(
        max_length=150,
        blank=True,
        default='',
        db_index=True
    )

    unlocked_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='unlocked_salary_sheets'
    )

    unlocked_at = models.DateTimeField(
        blank=True,
        null=True
    )

    unlock_reason = models.TextField(
        blank=True,
        null=True
    )

    deleted_note = models.TextField(
        blank=True,
        null=True
    )

    deleted_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='deleted_salary_sheets'
    )

    deleted_at = models.DateTimeField(
        blank=True,
        null=True
    )

    version = models.PositiveIntegerField(default=1)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = [
            '-year',
            '-month',
            'employee__username',
        ]

        constraints = [
            models.UniqueConstraint(
                fields=[
                    'employee',
                    'year',
                    'month',
                ],
                name='unique_employee_monthly_salary'
            ),
        ]

        indexes = [
            models.Index(
                fields=[
                    'year',
                    'month',
                ],
                name='salary_period_idx'
            ),

            models.Index(
                fields=[
                    'year',
                    'month',
                    'status',
                ],
                name='salary_period_status_idx'
            ),

            models.Index(
                fields=[
                    'year',
                    'month',
                    'attendance_review_status',
                ],
                name='salary_attn_review_idx'
            ),

            models.Index(
                fields=[
                    'year',
                    'month',
                    'calculation_review_status',
                ],
                name='salary_calc_review_idx'
            ),
        ]

    def __str__(self):
        return f"{self.employee.username} - {self.month}/{self.year}"

    @property
    def normal_final_salary(self):
        return (
            self.base_salary
            - self.admin_absent_deduction
            - self.admin_leave_deduction
            - self.admin_late_deduction
            - self.admin_early_out_deduction
            - self.admin_less_work_deduction
            - self.manual_deduction
            + self.bonus_amount
        )

    @property
    def total_salary_deduction(self):
        return (
            self.admin_absent_deduction
            + self.admin_leave_deduction
            + self.admin_late_deduction
            + self.admin_early_out_deduction
            + self.admin_less_work_deduction
            + self.manual_deduction
        )

    @property
    def attendance_is_ready(self):
        return self.attendance_review_status == 'ready'

    @property
    def attendance_is_approved(self):
        return self.attendance_review_status == 'approved'

    @property
    def calculation_is_ready(self):
        return self.calculation_review_status == 'ready'

    @property
    def calculation_is_exception(self):
        return self.calculation_review_status == 'exception'

    @property
    def calculation_is_approved(self):
        return self.calculation_review_status == 'approved'

    @property
    def can_be_finally_approved(self):
        return (
            self.status == 'draft'
            and self.attendance_review_status == 'approved'
            and self.calculation_review_status == 'approved'
            and not self.is_recalculation_required
        )

    @property
    def is_locked(self):
        return self.status == 'approved'

    @property
    def effective_final_salary(self):
        if self.manual_final_salary is not None:
            return self.manual_final_salary

        return self.final_salary

    @property
    def has_manual_override(self):
        return (
            self.deduction_decision != 'system'
            or self.manual_final_salary is not None
            or bool(self.admin_override_reason)
        )


# ============================================================
# SALARY ADJUSTMENT
# ============================================================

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

        indexes = [
            models.Index(
                fields=['salary_sheet', 'adjustment_type'],
                name='salary_adjustment_type_idx'
            ),
        ]

    def __str__(self):
        return f"{self.salary_sheet} - {self.adjustment_type} - {self.amount}"


# ============================================================
# SALARY AUDIT LOG
# ============================================================

class SalaryAuditLog(models.Model):
    """
    Permanent audit history for important payroll actions.

    Do not use this as the current state. The current state remains
    on EmployeeSalary / PayrollBatch / MonthlySalarySheet.

    This model records who changed what and why.
    """

    ACTION_CHOICES = [
        ('salary_setup_created', 'Salary Setup Created'),
        ('salary_setup_updated', 'Salary Setup Updated'),
        ('salary_setup_approved', 'Salary Setup Approved'),
        ('salary_setup_rejected', 'Salary Setup Rejected'),

        ('payroll_generated', 'Payroll Generated'),

        ('attendance_ready', 'Attendance Marked Ready'),
        ('attendance_approved', 'Attendance Approved'),
        ('attendance_rejected', 'Attendance Rejected'),
        ('attendance_changed', 'Attendance Changed'),

        ('salary_calculated', 'Salary Calculated'),
        ('salary_recalculated', 'Salary Recalculated'),
        ('salary_exception', 'Salary Exception'),
        ('salary_review_approved', 'Salary Review Approved'),
        ('salary_review_rejected', 'Salary Review Rejected'),

        ('deduction_system', 'System Deduction Accepted'),
        ('deduction_no_deduction', 'No Deduction Approved'),
        ('deduction_custom', 'Custom Deduction Approved'),

        ('final_salary_override', 'Final Salary Overridden'),
        ('adjustment_added', 'Adjustment Added'),
        ('adjustment_deleted', 'Adjustment Deleted'),

        ('salary_approved', 'Salary Approved'),
        ('salary_unlocked', 'Salary Unlocked'),
        ('salary_deleted', 'Salary Deleted'),

        ('payroll_batch_approved', 'Payroll Batch Approved'),

        ('wallet_ready', 'Wallet Ready'),
        ('wallet_credited', 'Wallet Credited'),
        ('wallet_reversed', 'Wallet Reversed'),

        ('payroll_closed', 'Payroll Closed'),
        ('payroll_reopened', 'Payroll Reopened'),
    ]

    payroll_batch = models.ForeignKey(
        PayrollBatch,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='audit_logs'
    )

    salary_sheet = models.ForeignKey(
        MonthlySalarySheet,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='audit_logs'
    )

    employee_salary = models.ForeignKey(
        EmployeeSalary,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='audit_logs'
    )

    employee = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='salary_audit_employee_logs'
    )

    action = models.CharField(
        max_length=50,
        choices=ACTION_CHOICES,
        db_index=True
    )

    old_values = models.TextField(
        blank=True,
        default=''
    )

    new_values = models.TextField(
        blank=True,
        default=''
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
        related_name='created_salary_audit_logs'
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

        indexes = [
            models.Index(
                fields=['salary_sheet', 'created_at'],
                name='salary_audit_sheet_idx'
            ),

            models.Index(
                fields=['payroll_batch', 'created_at'],
                name='salary_audit_batch_idx'
            ),

            models.Index(
                fields=['employee', 'created_at'],
                name='salary_audit_employee_idx'
            ),
        ]

    def __str__(self):
        return f"{self.get_action_display()} - {self.created_at}"


# ============================================================
# EMPLOYEE WALLET
# ============================================================

class EmployeeWallet(models.Model):
    employee = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name='employee_wallet'
    )

    current_balance = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=0
    )

    total_salary_credit = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=0
    )

    total_external_deposit = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=0
    )

    total_paid = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=0
    )

    total_advance = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=0
    )

    total_manual_credit = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=0
    )

    total_manual_debit = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=0
    )

    last_transaction_at = models.DateTimeField(
        blank=True,
        null=True
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['employee__username']

    def __str__(self):
        return f"{self.employee.username} wallet - {self.current_balance}"


# ============================================================
# EMPLOYEE WALLET TRANSACTION
# ============================================================

class EmployeeWalletTransaction(models.Model):
    TRANSACTION_TYPE_CHOICES = [
        ('salary_credit', 'Salary Credit'),
        ('salary_reversal', 'Salary Reversal'),
        ('external_deposit', 'External Deposit'),
        ('cash_payment', 'Cash Payment'),
        ('advance_payment', 'Advance Payment'),
        ('manual_credit', 'Manual Credit'),
        ('manual_debit', 'Manual Debit'),
        ('correction_credit', 'Correction Credit'),
        ('correction_debit', 'Correction Debit'),
    ]

    DIRECTION_CHOICES = [
        ('credit', 'Credit'),
        ('debit', 'Debit'),
    ]

    employee = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='wallet_transactions'
    )

    wallet = models.ForeignKey(
        EmployeeWallet,
        on_delete=models.CASCADE,
        related_name='transactions'
    )

    salary_sheet = models.ForeignKey(
        MonthlySalarySheet,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='wallet_transactions'
    )

    transaction_type = models.CharField(
        max_length=30,
        choices=TRANSACTION_TYPE_CHOICES
    )

    direction = models.CharField(
        max_length=10,
        choices=DIRECTION_CHOICES
    )

    amount = models.DecimalField(
        max_digits=14,
        decimal_places=2
    )

    balance_before = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=0
    )

    balance_after = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=0
    )

    # --------------------------------------------------------
    # IDEMPOTENCY / DUPLICATE PROTECTION
    #
    # reference already has db_index=True.
    # Do NOT also add another standalone Meta index for reference,
    # otherwise MySQL receives two indexes for the same field.
    # --------------------------------------------------------

    reference = models.CharField(
        max_length=150,
        blank=True,
        default='',
        db_index=True
    )

    comment = models.TextField()

    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='created_employee_wallet_transactions'
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

        indexes = [
            models.Index(
                fields=[
                    'salary_sheet',
                    'transaction_type',
                ],
                name='wallet_salary_tx_type_idx'
            ),
        ]

    def __str__(self):
        sign = '+' if self.direction == 'credit' else '-'
        return f"{self.employee.username} {self.transaction_type} {sign}{self.amount}"


# ============================================================
# COMPANY WALLET
# ============================================================

class CompanyWallet(models.Model):
    """
    Company/Admin cash wallet.

    Default opening balance is 1 crore.
    1 crore = 10,000,000
    """

    name = models.CharField(
        max_length=100,
        default='Company Wallet'
    )

    opening_balance = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=10000000
    )

    current_balance = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=10000000
    )

    total_in = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=0
    )

    total_out = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=0
    )

    is_active = models.BooleanField(default=True)

    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='created_company_wallets'
    )

    updated_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='updated_company_wallets'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['id']

    def __str__(self):
        return f"{self.name} - {self.current_balance}"


# ============================================================
# COMPANY WALLET TRANSACTION
# ============================================================

class CompanyWalletTransaction(models.Model):
    TRANSACTION_TYPE_CHOICES = [
        ('opening_balance', 'Opening Balance'),
        ('external_deposit_received', 'External Deposit Received'),
        ('salary_cash_payment', 'Salary Cash Payment'),
        ('advance_cash_payment', 'Advance Cash Payment'),
        ('manual_cash_in', 'Manual Cash In'),
        ('manual_cash_out', 'Manual Cash Out'),
        ('correction_in', 'Correction In'),
        ('correction_out', 'Correction Out'),
    ]

    DIRECTION_CHOICES = [
        ('in', 'In'),
        ('out', 'Out'),
    ]

    company_wallet = models.ForeignKey(
        CompanyWallet,
        on_delete=models.CASCADE,
        related_name='transactions'
    )

    employee = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='company_wallet_transactions'
    )

    employee_wallet_transaction = models.OneToOneField(
        EmployeeWalletTransaction,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='company_wallet_transaction'
    )

    salary_sheet = models.ForeignKey(
        MonthlySalarySheet,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='company_wallet_transactions'
    )

    transaction_type = models.CharField(
        max_length=40,
        choices=TRANSACTION_TYPE_CHOICES
    )

    direction = models.CharField(
        max_length=10,
        choices=DIRECTION_CHOICES
    )

    amount = models.DecimalField(
        max_digits=16,
        decimal_places=2
    )

    balance_before = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=0
    )

    balance_after = models.DecimalField(
        max_digits=16,
        decimal_places=2,
        default=0
    )

    comment = models.TextField()

    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name='created_company_wallet_transactions'
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        sign = '+' if self.direction == 'in' else '-'
        return f"{self.company_wallet.name} {self.transaction_type} {sign}{self.amount}"