from django.contrib.auth.models import User
from django.db import models


class Factory(models.Model):
    STATUS_ACTIVE = "active"
    STATUS_INACTIVE = "inactive"

    STATUS_CHOICES = [
        (STATUS_ACTIVE, "Active"),
        (STATUS_INACTIVE, "Inactive"),
    ]

    factory_name = models.CharField(
        max_length=100,
    )

    factory_no = models.CharField(
        max_length=20,
    )

    factory_status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_ACTIVE,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        db_table = "factory"
        ordering = [
            "factory_name",
            "factory_no",
        ]
        unique_together = (
            "factory_name",
            "factory_no",
        )
        indexes = [
            models.Index(
                fields=[
                    "factory_status",
                    "factory_name",
                ],
                name="factory_status_name_idx",
            ),
        ]

    def __str__(self):
        return (
            f"{self.factory_name} - "
            f"{self.factory_no}"
        )


class Department(models.Model):
    STATUS_ACTIVE = "active"
    STATUS_INACTIVE = "inactive"

    STATUS_CHOICES = [
        (STATUS_ACTIVE, "Active"),
        (STATUS_INACTIVE, "Inactive"),
    ]

    department_name = models.CharField(
        max_length=150,
        unique=True,
    )

    department_status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_ACTIVE,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        db_table = "department"
        ordering = [
            "department_name",
        ]
        indexes = [
            models.Index(
                fields=[
                    "department_status",
                    "department_name",
                ],
                name="department_status_name_idx",
            ),
        ]

    def __str__(self):
        return self.department_name


class Profile(models.Model):
    BLOOD_GROUP_CHOICES = [
        ("A+", "A+"),
        ("A-", "A-"),
        ("B+", "B+"),
        ("B-", "B-"),
        ("AB+", "AB+"),
        ("AB-", "AB-"),
        ("O+", "O+"),
        ("O-", "O-"),
    ]

    GENDER_CHOICES = [
        ("Male", "Male"),
        ("Female", "Female"),
        ("Other", "Other"),
    ]

    SHIFT_CATEGORY_REGULAR = "regular"
    SHIFT_CATEGORY_SPECIAL = "special"

    SHIFT_CATEGORY_CHOICES = [
        (
            SHIFT_CATEGORY_REGULAR,
            "Regular",
        ),
        (
            SHIFT_CATEGORY_SPECIAL,
            "Special",
        ),
    ]

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="profile",
    )

    enrollid = models.IntegerField(
        unique=True,
    )

    machine_name = models.CharField(
        max_length=255,
        blank=True,
        null=True,
    )

    father_name = models.CharField(
        max_length=255,
        blank=True,
        null=True,
    )

    father_mobile_no = models.CharField(
        max_length=20,
        blank=True,
        null=True,
    )

    father_nid = models.CharField(
        max_length=50,
        blank=True,
        null=True,
    )

    address = models.TextField(
        blank=True,
        null=True,
    )

    mobile_no = models.CharField(
        max_length=20,
        blank=True,
        null=True,
    )

    nid_number = models.CharField(
        max_length=50,
        blank=True,
        null=True,
    )

    nid_pic = models.ImageField(
        upload_to="profiles/nid/",
        blank=True,
        null=True,
    )

    profile_pic = models.ImageField(
        upload_to="profiles/profile/",
        blank=True,
        null=True,
    )

    factory = models.ForeignKey(
        Factory,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="profiles",
    )

    department = models.ForeignKey(
        Department,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="profiles",
    )

    shift = models.ForeignKey(
        "shifts.Shift",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="profiles",
        help_text=(
            "The employee's permanent/default Shift. "
            "A one-day Shift assignment can override this Shift "
            "for a specific date."
        ),
    )

    shift_category = models.CharField(
        max_length=20,
        choices=SHIFT_CATEGORY_CHOICES,
        blank=True,
        null=True,
        help_text=(
            "Legacy Shift category used only when required. "
            "The exact default Shift should be stored in the Shift field."
        ),
    )

    blood_group = models.CharField(
        max_length=5,
        choices=BLOOD_GROUP_CHOICES,
        blank=True,
        null=True,
    )

    designation = models.CharField(
        max_length=150,
        blank=True,
        null=True,
    )

    birthday = models.DateField(
        blank=True,
        null=True,
    )

    joining_date = models.DateField(
        blank=True,
        null=True,
    )

    bank_account_no = models.CharField(
        max_length=100,
        blank=True,
        null=True,
    )

    nominee_name = models.CharField(
        max_length=255,
        blank=True,
        null=True,
    )

    nominee_phone_no = models.CharField(
        max_length=20,
        blank=True,
        null=True,
    )

    emergency_contact_name = models.CharField(
        max_length=255,
        blank=True,
        null=True,
    )

    emergency_contact_no = models.CharField(
        max_length=20,
        blank=True,
        null=True,
    )

    is_active = models.BooleanField(
        default=True,
    )

    gender = models.CharField(
        max_length=20,
        choices=GENDER_CHOICES,
        blank=True,
        null=True,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        ordering = [
            "enrollid",
        ]
        indexes = [
            models.Index(
                fields=[
                    "is_active",
                    "enrollid",
                ],
                name="profile_active_enroll_idx",
            ),
            models.Index(
                fields=[
                    "shift",
                    "is_active",
                ],
                name="profile_shift_active_idx",
            ),
            models.Index(
                fields=[
                    "factory",
                    "is_active",
                ],
                name="profile_factory_active_idx",
            ),
        ]

    def __str__(self):
        return (
            f"{self.user.username} - "
            f"{self.enrollid}"
        )

    @property
    def factory_display_name(self):
        if self.factory:
            return str(self.factory)

        return ""

    @property
    def department_display_name(self):
        if self.department:
            return self.department.department_name

        return ""

    @property
    def default_shift(self):
        """
        Return the employee's permanent/default Shift.

        This does not include a date-specific ShiftAssignment.
        """
        return self.shift

    @property
    def default_shift_name(self):
        if self.shift:
            return self.shift.name

        return ""

    @property
    def default_shift_display(self):
        if self.shift:
            return str(self.shift)

        if self.shift_category:
            try:
                return self.get_shift_category_display()
            except Exception:
                return (
                    str(self.shift_category)
                    .replace("_", " ")
                    .title()
                )

        return "Not assigned"

    def get_effective_shift(
        self,
        shift_date,
        employee_map=None,
    ):
        """
        Resolve the Shift that applies to this employee on a specific date.

        Priority:
        1. Active one-day ShiftAssignment for the employee map and date.
        2. Profile.shift permanent/default Shift.
        3. None.

        Pass the correct AttendanceUserMap as employee_map when an employee
        can have attendance identities on multiple devices.
        """
        if not shift_date:
            return self.shift

        if employee_map is not None:
            from shift_assignment.models import ShiftAssignment

            assignment = (
                ShiftAssignment.objects
                .select_related("shift")
                .filter(
                    employee=employee_map,
                    shift_date=shift_date,
                    is_active=True,
                )
                .first()
            )

            if assignment:
                return assignment.shift

        return self.shift

    def get_effective_shift_name(
        self,
        shift_date,
        employee_map=None,
    ):
        effective_shift = self.get_effective_shift(
            shift_date=shift_date,
            employee_map=employee_map,
        )

        if effective_shift:
            return effective_shift.name

        return "Not assigned"