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