
from django.conf import settings
from django.db import models
from django.utils.text import slugify


class Company(models.Model):
    name = models.CharField(
        max_length=180,
    )

    code = models.CharField(
        max_length=40,
        unique=True,
    )

    slug = models.SlugField(
        max_length=200,
        unique=True,
        blank=True,
    )

    logo = models.ImageField(
        upload_to="companies/logos/",
        blank=True,
        null=True,
    )

    email = models.EmailField(
        blank=True,
    )

    phone = models.CharField(
        max_length=40,
        blank=True,
    )

    website = models.URLField(
        blank=True,
    )

    address = models.TextField(
        blank=True,
    )

    description = models.TextField(
        blank=True,
    )

    is_active = models.BooleanField(
        default=True,
        db_index=True,
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="created_companies",
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        ordering = [
            "name",
        ]

        indexes = [
            models.Index(
                fields=[
                    "is_active",
                    "name",
                ],
                name="company_active_name_idx",
            ),
        ]

    def __str__(self):
        return (
            f"{self.name} "
            f"({self.code})"
        )

    def save(self, *args, **kwargs):
        self.name = str(
            self.name or ""
        ).strip()

        self.code = str(
            self.code or ""
        ).strip().upper()

        if not self.slug:
            base_slug = (
                slugify(self.code)
                or slugify(self.name)
                or "company"
            )

            candidate = base_slug
            counter = 2

            while (
                Company.objects
                .filter(
                    slug=candidate,
                )
                .exclude(
                    pk=self.pk,
                )
                .exists()
            ):
                candidate = (
                    f"{base_slug}-{counter}"
                )

                counter += 1

            self.slug = candidate

        super().save(
            *args,
            **kwargs,
        )


class CompanyModule(models.Model):
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name="modules",
    )

    module_key = models.SlugField(
        max_length=100,
    )

    module_name = models.CharField(
        max_length=120,
    )

    description = models.CharField(
        max_length=255,
        blank=True,
    )

    icon_name = models.CharField(
        max_length=60,
        blank=True,
    )

    sort_order = models.PositiveIntegerField(
        default=0,
    )

    is_active = models.BooleanField(
        default=True,
        db_index=True,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        ordering = [
            "sort_order",
            "module_name",
        ]

        constraints = [
            models.UniqueConstraint(
                fields=[
                    "company",
                    "module_key",
                ],
                name=(
                    "unique_company_module_key"
                ),
            ),
        ]

        indexes = [
            models.Index(
                fields=[
                    "company",
                    "is_active",
                    "sort_order",
                ],
                name=(
                    "company_module_active_idx"
                ),
            ),
        ]

    def __str__(self):
        return (
            f"{self.company.code} - "
            f"{self.module_name}"
        )

    def save(self, *args, **kwargs):
        self.module_name = str(
            self.module_name or ""
        ).strip()

        self.module_key = slugify(
            self.module_key
            or self.module_name
        )

        super().save(
            *args,
            **kwargs,
        )


class CompanyRole(models.Model):
    """A role in one company; unrelated to Django Group and auth.Permission."""

    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name="erp_roles",
    )
    name = models.CharField(max_length=100)
    code = models.SlugField(max_length=100)
    description = models.CharField(max_length=255, blank=True)

    # Permission codes are verified against a server-owned allow-list.
    permissions = models.JSONField(default=list, blank=True)

    # Per-module grants: {"purchasing": ["view", "create"], "*": ["view"]}.
    # Wildcard grants apply only to active modules with registered routes.
    module_permissions = models.JSONField(default=dict, blank=True)

    is_system = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("name", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("company", "code"),
                name="unique_company_erp_role_code",
            ),
        ]
        indexes = [
            models.Index(
                fields=("company", "name"),
                name="co_erp_role_name_idx",
            ),
        ]

    def __str__(self):
        return f"{self.company.code}: {self.name}"

    def clean(self):
        from django.core.exceptions import ValidationError
        from .company_access import validate_role_permissions

        self.code = slugify(self.code or self.name)
        if not self.code:
            raise ValidationError({
                "code": "Role code is required."
            })

        try:
            validate_role_permissions(
                self.company,
                self.permissions,
                self.module_permissions,
            )
        except ValueError as exc:
            raise ValidationError({
                "permissions": str(exc)
            }) from exc


class CompanyMembership(models.Model):
    """One user can belong to multiple independent company workspaces."""

    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name="erp_memberships",
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="erp_company_memberships",
    )

    role = models.ForeignKey(
        CompanyRole,
        on_delete=models.PROTECT,
        related_name="memberships",
    )

    is_active = models.BooleanField(
        default=True,
        db_index=True,
    )

    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="erp_memberships_assigned",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("user_id", "id")

        constraints = [
            models.UniqueConstraint(
                fields=("company", "user"),
                name="unique_erp_company_member",
            ),
        ]

        indexes = [
            models.Index(
                fields=("company", "is_active", "role"),
                name="co_erp_members_idx",
            ),
        ]

    def __str__(self):
        return f"{self.company.code}: {self.user.get_username()}"

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.company_id and self.role_id:
            # Never attach a role belonging to a different company.
            role_company_id = (
                CompanyRole.objects
                .filter(pk=self.role_id)
                .values_list("company_id", flat=True)
                .first()
            )

            if role_company_id != self.company_id:
                raise ValidationError({
                    "role": "Role belongs to another company."
                })

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)


class CompanyAccessEvent(models.Model):
    """Minimal audit history for ERP membership and role changes only."""

    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name="erp_access_events",
    )

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="erp_access_events",
    )

    action = models.CharField(max_length=60)
    object_type = models.CharField(max_length=30)
    object_id = models.PositiveIntegerField()
    details = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-id")

        indexes = [
            models.Index(
                fields=("company", "-created_at"),
                name="co_erp_access_evt_idx",
            ),
        ]

    def __str__(self):
        return f"{self.company.code}: {self.action} #{self.object_id}"


# C06: ERP master data. Independent of the legacy HR/payroll models.
class MasterAuditMixin(models.Model):
    """Preserve the user id AND their username at the time of the action."""

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    created_by_username = models.CharField(
        max_length=150,
        blank=True,
        default="",
    )

    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    updated_by_username = models.CharField(
        max_length=150,
        blank=True,
        default="",
    )

    class Meta:
        abstract = True


class MasterUnit(MasterAuditMixin, models.Model):
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name="master_units",
    )

    name = models.CharField(max_length=80)
    symbol = models.CharField(max_length=20)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("name", "id")

        constraints = [
            models.UniqueConstraint(
                fields=("company", "name"),
                name="erp_unit_company_name_uniq",
            )
        ]

    def __str__(self):
        return f"{self.company.code}: {self.name}"


class MasterCategory(MasterAuditMixin, models.Model):
    class ProductType(models.TextChoices):
        MAIN = "main", "Main Product"
        SUB = "sub", "Sub Product"

    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name="master_categories",
    )

    name = models.CharField(max_length=120)
    description = models.CharField(max_length=255, blank=True)

    is_bag = models.BooleanField(default=False)
    is_card = models.BooleanField(default=False)

    product_type = models.CharField(
        max_length=8,
        choices=ProductType.choices,
        default=ProductType.MAIN,
    )

    is_sale_item = models.BooleanField(default=False)

    # Reference fields from the Rice Mill Category / Item registration.
    # Stored as metadata; no interest calculation or reporting formula is inferred.
    interest_rate = models.DecimalField(
        max_digits=9,
        decimal_places=4,
        default=0,
        null=True,
        blank=True,
    )

    report_type_sl = models.CharField(
        max_length=30,
        blank=True,
    )

    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("name", "id")

        constraints = [
            models.UniqueConstraint(
                fields=("company", "name"),
                name="erp_cat_company_name_uniq",
            )
        ]

    def __str__(self):
        return f"{self.company.code}: {self.name}"


class MasterSupplier(MasterAuditMixin, models.Model):
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name="master_suppliers",
    )

    name = models.CharField(max_length=160)
    phone = models.CharField(max_length=40, blank=True)
    email = models.EmailField(blank=True)
    address = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("name", "id")

        constraints = [
            models.UniqueConstraint(
                fields=("company", "name"),
                name="erp_supplier_company_name_uniq",
            )
        ]

    def __str__(self):
        return f"{self.company.code}: {self.name}"


class MasterGodown(MasterAuditMixin, models.Model):
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name="master_godowns",
    )

    number = models.CharField(max_length=40)
    name = models.CharField(max_length=140)
    address = models.TextField(blank=True)
    incharge = models.CharField(max_length=140, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("number", "id")

        constraints = [
            models.UniqueConstraint(
                fields=("company", "number"),
                name="erp_godown_company_no_uniq",
            )
        ]

    def __str__(self):
        return f"{self.company.code}: {self.number} - {self.name}"


class MasterProduct(MasterAuditMixin, models.Model):
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        related_name="master_products",
    )

    name = models.CharField(max_length=160)

    # A stable internal code is still required by the database.
    # The Product registration backend generates it when the user leaves
    # Short Name / ID blank.
    code = models.CharField(max_length=60)

    category = models.ForeignKey(
        MasterCategory,
        on_delete=models.PROTECT,
        related_name="products",
    )

    unit = models.ForeignKey(
        MasterUnit,
        on_delete=models.PROTECT,
        related_name="products",
    )

    # Legacy association retained for existing products and APIs.
    # Additional Category is no longer displayed in the registration form.
    additional_category = models.ForeignKey(
        MasterCategory,
        on_delete=models.PROTECT,
        related_name="additional_products",
        blank=True,
        null=True,
    )

    secondary_unit = models.CharField(max_length=80, blank=True)

    units_per_bag = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        default=1,
    )

    # Unit / Mon is a unit conversion field, not Kg Weight.
    units_per_mon = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        default=40,
    )

    kg_weight = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        null=True,
        blank=True,
    )

    minimum_price = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        null=True,
        blank=True,
    )

    alert_quantity = models.DecimalField(
        max_digits=14,
        decimal_places=3,
        null=True,
        blank=True,
    )

    unit_project_name = models.CharField(
        max_length=140,
        blank=True,
    )

    # The Empty Bag is another company-specific MasterProduct.
    # Its Category must be marked Bag? = Yes for new selections.
    empty_bag_product = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="filled_bag_products",
    )

    insert_card = models.BooleanField(default=False)
    insert_bag = models.BooleanField(default=False)

    purchase_rate_bag = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=0,
        null=True,
        blank=True,
    )

    sales_rate_bag = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=0,
        null=True,
        blank=True,
    )

    bag_size = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        null=True,
        blank=True,
    )

    purchase_rate = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=0,
    )

    sales_rate = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=0,
    )

    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("name", "id")

        constraints = [
            models.UniqueConstraint(
                fields=("company", "code"),
                name="erp_prod_company_code_uniq",
            )
        ]

    def clean(self):
        from django.core.exceptions import ValidationError

        errors = {}

        # Category belongs to the selected company.
        if (
            self.category_id
            and self.company_id
            and not MasterCategory.objects.filter(
                pk=self.category_id,
                company_id=self.company_id,
            ).exists()
        ):
            errors["category"] = (
                "Category must belong to the selected company."
            )

        # Unit belongs to the selected company.
        if (
            self.unit_id
            and self.company_id
            and not MasterUnit.objects.filter(
                pk=self.unit_id,
                company_id=self.company_id,
            ).exists()
        ):
            errors["unit"] = (
                "Unit must belong to the selected company."
            )

        # Preserve legacy additional-category validation.
        if (
            self.additional_category_id
            and self.company_id
            and not MasterCategory.objects.filter(
                pk=self.additional_category_id,
                company_id=self.company_id,
            ).exists()
        ):
            errors["additional_category"] = (
                "Additional category must belong to this company."
            )

        # Empty Bag product relationship:
        # 1. Must belong to the current company.
        # 2. Cannot reference the same product.
        # 3. New selections must be active bag products.
        # 4. Existing legacy links can remain unchanged.
        if self.empty_bag_product_id and self.company_id:

            if self.pk and self.empty_bag_product_id == self.pk:
                errors["empty_bag_product"] = (
                    "A product cannot reference itself."
                )

            else:
                bag = (
                    MasterProduct.objects.filter(
                        pk=self.empty_bag_product_id,
                        company_id=self.company_id,
                    )
                    .select_related("category")
                    .first()
                )

                if bag is None:
                    errors["empty_bag_product"] = (
                        "Empty bag product must belong to this company."
                    )

                elif not (
                    bag.is_active
                    and bag.category.is_active
                    and bag.category.is_bag
                ):
                    # The existing product may already reference an
                    # inactive bag or one subsequently reclassified.
                    # Preserve the unchanged historical relationship.
                    #
                    # A newly assigned or changed Empty Bag must satisfy
                    # the current Bag? and Enabled rules.
                    previous_bag_id = None

                    if self.pk:
                        previous_bag_id = (
                            MasterProduct.objects.filter(
                                pk=self.pk,
                                company_id=self.company_id,
                            )
                            .values_list(
                                "empty_bag_product_id",
                                flat=True,
                            )
                            .first()
                        )

                    if previous_bag_id != self.empty_bag_product_id:
                        errors["empty_bag_product"] = (
                            "Select an active product from a category "
                            "marked Bag? = Yes."
                        )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.company.code}: {self.code} - {self.name}"


class PurchaseOrder(models.Model):
    """A company-scoped purchase; C07 does not post inventory or accounting."""

    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        CONFIRMED = "confirmed", "Confirmed"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="erp_purchases",
    )

    number = models.CharField(max_length=32)

    supplier = models.ForeignKey(
        "MasterSupplier",
        on_delete=models.PROTECT,
        related_name="purchase_orders",
    )

    godown = models.ForeignKey(
        "MasterGodown",
        on_delete=models.PROTECT,
        related_name="purchase_orders",
    )

    purchase_date = models.DateField()
    reference = models.CharField(max_length=120, blank=True)
    notes = models.TextField(blank=True)

    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.DRAFT,
    )

    total = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        default=0,
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="erp_purchases_created",
    )

    created_by_username = models.CharField(
        max_length=150,
        blank=True,
        default="",
    )

    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="erp_purchases_updated",
    )

    updated_by_username = models.CharField(
        max_length=150,
        blank=True,
        default="",
    )

    confirmed_by_username = models.CharField(
        max_length=150,
        blank=True,
        default="",
    )

    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="erp_purchases_confirmed",
    )

    confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at", "-pk")

        constraints = [
            models.UniqueConstraint(
                fields=("company", "number"),
                name="erp_purchase_company_number_uniq",
            )
        ]

        indexes = [
            models.Index(
                fields=("company", "status", "-created_at"),
                name="erp_purchase_status_idx",
            )
        ]

    def clean(self):
        from django.core.exceptions import ValidationError

        errors = {}

        if (
            self.company_id
            and self.supplier_id
            and not MasterSupplier.objects.filter(
                company_id=self.company_id,
                pk=self.supplier_id,
            ).exists()
        ):
            errors["supplier"] = (
                "Supplier must belong to this company."
            )

        if (
            self.company_id
            and self.godown_id
            and not MasterGodown.objects.filter(
                company_id=self.company_id,
                pk=self.godown_id,
            ).exists()
        ):
            errors["godown"] = (
                "Godown must belong to this company."
            )

        if errors:
            raise ValidationError(errors)


class PurchaseOrderItem(models.Model):
    purchase = models.ForeignKey(
        PurchaseOrder,
        on_delete=models.CASCADE,
        related_name="items",
    )

    product = models.ForeignKey(
        "MasterProduct",
        on_delete=models.PROTECT,
        related_name="purchase_items",
    )

    product_name = models.CharField(max_length=180)
    product_code = models.CharField(max_length=90)
    unit_name = models.CharField(max_length=100)

    quantity = models.DecimalField(
        max_digits=16,
        decimal_places=3,
    )

    rate = models.DecimalField(
        max_digits=16,
        decimal_places=2,
    )

    line_total = models.DecimalField(
        max_digits=18,
        decimal_places=2,
    )

    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("sort_order", "pk")

    def clean(self):
        from django.core.exceptions import ValidationError

        if (
            self.purchase_id
            and self.product_id
            and not MasterProduct.objects.filter(
                pk=self.product_id,
                company_id=self.purchase.company_id,
            ).exists()
        ):
            raise ValidationError({
                "product": "Product belongs to another company."
            })


class StockBalance(models.Model):
    """One locked balance per company, godown and product."""

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="erp_stock_balances",
    )

    godown = models.ForeignKey(
        MasterGodown,
        on_delete=models.PROTECT,
        related_name="erp_stock_balances",
    )

    product = models.ForeignKey(
        MasterProduct,
        on_delete=models.PROTECT,
        related_name="erp_stock_balances",
    )

    quantity = models.DecimalField(
        max_digits=20,
        decimal_places=3,
        default=0,
    )

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("company", "godown", "product"),
                name="erp_stock_balance_unique",
            ),

            models.CheckConstraint(
                condition=models.Q(quantity__gte=0),
                name="erp_stock_balance_nonnegative",
            ),
        ]

        indexes = [
            models.Index(
                fields=("company", "godown", "product"),
                name="erp_stock_balance_lookup",
            )
        ]

    def clean(self):
        from django.core.exceptions import ValidationError

        if (
            self.company_id
            and self.godown_id
            and not MasterGodown.objects.filter(
                pk=self.godown_id,
                company_id=self.company_id,
            ).exists()
        ):
            raise ValidationError({
                "godown": "Godown belongs to another company."
            })

        if (
            self.company_id
            and self.product_id
            and not MasterProduct.objects.filter(
                pk=self.product_id,
                company_id=self.company_id,
            ).exists()
        ):
            raise ValidationError({
                "product": "Product belongs to another company."
            })


class StockMovement(models.Model):
    """
    Append-only quantity ledger.
    Posted rows must never be edited or deleted.
    """

    class Kind(models.TextChoices):
        OPENING = "opening", "Opening balance"
        PURCHASE = "purchase", "Purchase receipt"
        ADJUSTMENT_IN = "adjustment_in", "Positive adjustment"
        ADJUSTMENT_OUT = "adjustment_out", "Negative adjustment"
        TRANSFER_IN = "transfer_in", "Transfer received"
        TRANSFER_OUT = "transfer_out", "Transfer dispatched"

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="erp_stock_movements",
    )

    godown = models.ForeignKey(
        MasterGodown,
        on_delete=models.PROTECT,
        related_name="erp_stock_movements",
    )

    product = models.ForeignKey(
        MasterProduct,
        on_delete=models.PROTECT,
        related_name="erp_stock_movements",
    )

    kind = models.CharField(
        max_length=20,
        choices=Kind.choices,
    )

    quantity_delta = models.DecimalField(
        max_digits=20,
        decimal_places=3,
    )

    reference = models.CharField(max_length=100)

    # Stable event key guarantees one posting per source item/event.
    event_key = models.CharField(max_length=160)

    notes = models.TextField(blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="erp_stock_movements_created",
    )

    created_by_username = models.CharField(
        max_length=150,
        blank=True,
        default="",
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-pk")

        constraints = [
            models.UniqueConstraint(
                fields=("company", "event_key"),
                name="erp_stock_event_once",
            ),

            models.CheckConstraint(
                condition=~models.Q(quantity_delta=0),
                name="erp_stock_delta_not_zero",
            ),
        ]

        indexes = [
            models.Index(
                fields=("company", "godown", "-created_at"),
                name="erp_stock_movements_idx",
            )
        ]

    def clean(self):
        from django.core.exceptions import ValidationError

        if (
            self.company_id
            and self.godown_id
            and not MasterGodown.objects.filter(
                pk=self.godown_id,
                company_id=self.company_id,
            ).exists()
        ):
            raise ValidationError({
                "godown": "Godown belongs to another company."
            })

        if (
            self.company_id
            and self.product_id
            and not MasterProduct.objects.filter(
                pk=self.product_id,
                company_id=self.company_id,
            ).exists()
        ):
            raise ValidationError({
                "product": "Product belongs to another company."
            })

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValueError("Stock movements are immutable.")

        self.full_clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Stock movements cannot be deleted.")


class CompanyActivityEvent(models.Model):
    """
    Append-only activity history for company ERP data writes.

    A username snapshot survives account rename/removal. Model-level controls
    prevent normal save/delete changes; business code must not bulk-update
    or bulk-delete these events.
    """

    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        related_name="erp_activity_events",
    )

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="erp_data_activity_events",
    )

    actor_username = models.CharField(max_length=150)
    module_key = models.SlugField(max_length=100)
    entity_type = models.CharField(max_length=50)
    record_pk = models.PositiveBigIntegerField()
    record_label = models.CharField(max_length=200)
    action = models.CharField(max_length=30)

    before = models.JSONField(default=dict, blank=True)
    after = models.JSONField(default=dict, blank=True)
    changed_fields = models.JSONField(default=dict, blank=True)

    created_at = models.DateTimeField(
        auto_now_add=True,
        db_index=True,
    )

    class Meta:
        ordering = ("-created_at", "-id")

        indexes = [
            models.Index(
                fields=("company", "module_key", "-created_at"),
                name="erp_activity_company_idx",
            )
        ]

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValueError(
                "Company activity events cannot be modified."
            )

        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError(
            "Company activity events cannot be deleted."
        )

    def __str__(self):
        return (
            f"{self.company.code}: {self.actor_username} "
            f"{self.action} {self.entity_type} #{self.record_pk}"
        )
