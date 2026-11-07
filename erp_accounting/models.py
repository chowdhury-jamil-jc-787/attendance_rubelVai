"""Company-scoped accounting master data for the multi-tenant ERP.

This app is intentionally separate from the legacy ``accounts`` authentication app.
These models represent registration/reference data only: they do not post
journals, mutate stock balances, or calculate live account balances.

All writes through Django models validate parent ownership. API/views must also
scope queries to the authorised company and must not use bulk_update() or
QuerySet.update() to bypass model validation.
"""

from pathlib import Path
from uuid import uuid4
import re
import warnings

from PIL import Image, UnidentifiedImageError

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.files.storage import FileSystemStorage
from django.core.validators import MinValueValidator
from django.db import models, router, transaction
from django.utils.deconstruct import deconstructible

from companies.models import Company, MasterAuditMixin


_NONNEGATIVE = MinValueValidator(0)


def _numbering_database(instance, kwargs):
    """Use the same database alias as the upcoming model save."""
    return (
        kwargs.get("using")
        or router.db_for_write(type(instance), instance=instance)
    )


def _include_generated_field(kwargs, field_name):
    """Ensure that save(update_fields=...) also persists a new number."""
    if kwargs.get("update_fields") is not None:
        kwargs["update_fields"] = set(kwargs["update_fields"]) | {field_name}


def _sequence_suffix(value, prefix):
    """Return a positive numeric suffix, ignoring unrelated legacy codes."""
    raw = str(value or "")
    if not raw.upper().startswith(prefix.upper()):
        return None
    suffix = raw[len(prefix):]
    if not suffix or not suffix.isascii() or not suffix.isdecimal():
        return None
    number = int(suffix)
    return number if number > 0 else None


def account_photo_upload_path(instance, filename):
    """Place photos under their company prefix using a non-guessable filename.

    The serving endpoint/storage still needs tenant-aware access control;
    an ordinary public MEDIA_URL must not expose private account photos.
    """
    extension = Path(filename or "").suffix.lower()
    if extension not in {".jpg", ".jpeg", ".png", ".webp"}:
        extension = ".bin"
    return (
        f"erp_accounting/company_{instance.company_id}/account_photos/"
        f"{uuid4().hex}{extension}"
    )


@deconstructible
class PrivateAccountPhotoStorage(FileSystemStorage):
    """Private on-disk storage; never exposes a direct public media URL.

    The location comes from A06 settings, not MEDIA_ROOT. A later, authenticated
    view must check company access and read photos via this storage object.
    Django can serialize this no-argument class into a migration state.
    """

    def __init__(self):
        root = getattr(settings, "ACCOUNTING_PRIVATE_MEDIA_ROOT", None)
        if not root:
            raise ImproperlyConfigured(
                "Set ACCOUNTING_PRIVATE_MEDIA_ROOT before enabling Account photos."
            )
        private_root = Path(root).expanduser().resolve()
        public_roots = [
            getattr(settings, "MEDIA_ROOT", None),
            getattr(settings, "STATIC_ROOT", None),
            *getattr(settings, "STATICFILES_DIRS", ()),
        ]
        for public in public_roots:
            if not public:
                continue
            # Django also permits (prefix, path) entries in STATICFILES_DIRS.
            if isinstance(public, (tuple, list)):
                public = public[-1]
            public_path = Path(public).expanduser().resolve()
            if private_root == public_path or public_path in private_root.parents:
                raise ImproperlyConfigured(
                    "Private account photo storage must be outside all public "
                    "media and static file directories."
                )

        super().__init__(
            location=str(private_root),
            base_url=None,
            file_permissions_mode=0o600,
            directory_permissions_mode=0o700,
            allow_overwrite=False,
        )

    @property
    def base_url(self):
        # FileSystemStorage otherwise falls back to settings.MEDIA_URL.
        return None

    def url(self, name):
        raise ValueError(
            "Account photos are private. Use a company-authorized photo endpoint."
        )


def validate_new_account_photo(photo):
    """Validate newly assigned uploads before any storage write.

    Already-committed files are not reopened on unrelated account edits. The
    photo-serving view must still enforce tenant permissions and safe response
    headers; this validator is not a replacement for private media delivery.
    """
    if not photo or getattr(photo, "_committed", True):
        return

    uploaded = photo.file
    try:
        byte_size = int(uploaded.size)
    except (TypeError, ValueError, AttributeError):
        raise ValidationError({"photo": "Unable to determine the photo file size."})

    max_bytes = int(getattr(settings, "ACCOUNTING_PHOTO_MAX_UPLOAD_BYTES", 5 * 1024 * 1024))
    if byte_size <= 0 or byte_size > max_bytes:
        raise ValidationError({
            "photo": f"Photo must be larger than 0 bytes and no more than {max_bytes // (1024 * 1024)} MB."
        })

    extension = Path(getattr(uploaded, "name", "") or "").suffix.lower()
    expected_format = {
        ".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP"
    }.get(extension)
    if expected_format is None:
        raise ValidationError({"photo": "Use a JPEG, PNG, or WebP image file."})

    allowed_formats = set(getattr(
        settings, "ACCOUNTING_PHOTO_ALLOWED_FORMATS", ("JPEG", "PNG", "WEBP")
    ))
    max_dimension = int(getattr(settings, "ACCOUNTING_PHOTO_MAX_DIMENSION", 6000))
    max_pixels = int(getattr(settings, "ACCOUNTING_PHOTO_MAX_PIXELS", 16_000_000))
    try:
        original_position = uploaded.tell()
    except (AttributeError, OSError, ValueError):
        original_position = None
    try:
        uploaded.seek(0)
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(uploaded) as image:
                if image.format not in allowed_formats or image.format != expected_format:
                    raise ValidationError({
                        "photo": "Photo format does not match its JPEG, PNG, or WebP extension."
                    })
                width, height = image.size
                if (
                    width <= 0 or height <= 0
                    or width > max_dimension or height > max_dimension
                    or width * height > max_pixels
                ):
                    raise ValidationError({
                        "photo": "Photo dimensions exceed the configured image limits."
                    })
                image.verify()
    except ValidationError:
        raise
    except (
        UnidentifiedImageError, OSError, ValueError, TypeError,
        Image.DecompressionBombError, Image.DecompressionBombWarning,
    ) as exc:
        raise ValidationError({
            "photo": "The uploaded file is not a valid or safe image."
        }) from exc
    finally:
        try:
            uploaded.seek(original_position if original_position is not None else 0)
        except (AttributeError, OSError, ValueError):
            pass


class CompanyAccountingRecord(MasterAuditMixin, models.Model):
    """Shared tenant, lifecycle and actor snapshot fields for new ERP records."""

    company = models.ForeignKey(
        "companies.Company",
        on_delete=models.PROTECT,
        related_name="%(app_label)s_%(class)s_records",
    )
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class AccountMainHead(CompanyAccountingRecord):
    """Account classification referenced by the Sub Head registration form.

    Main Head registration was not included in the supplied APEX pages. Keep
    classification as recorded text until the source code list is confirmed.
    """

    code = models.CharField(max_length=32)
    name = models.CharField(max_length=160)
    account_type = models.CharField(
        max_length=80,
        blank=True,
        help_text="For example Asset, Liability, Income or Expense.",
    )
    description = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ("name", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("company", "code"),
                name="erp_acc_main_code_uniq",
            ),
            models.UniqueConstraint(
                fields=("company", "name"),
                name="erp_acc_main_name_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=("company", "is_active", "name"),
                name="erp_acc_main_lookup_idx",
            )
        ]

    def clean(self):
        super().clean()
        self.code = (self.code or "").strip()
        self.name = (self.name or "").strip()
        self.account_type = (self.account_type or "").strip()
        self.description = (self.description or "").strip()
        errors = {}
        if not self.code:
            errors["code"] = "Main Head code is required."
        if not self.name:
            errors["name"] = "Main Head name is required."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.company.code}: {self.code} - {self.name}"


class AccountSubHead(CompanyAccountingRecord):
    """Sub Head (including Bengali name, short name and account frequency)."""

    class Frequency(models.TextChoices):
        APPLICATION = "1", "This Application"
        CLIENT = "2", "This Client"
        PROJECT = "3", "This Project"

    main_head = models.ForeignKey(
        AccountMainHead,
        on_delete=models.PROTECT,
        related_name="subheads",
    )
    # Generated automatically when missing: Main Head code + sequence.
    # Example: main head 105 -> 10501, 10502, ...
    # Existing/imported codes are preserved.
    code = models.CharField(max_length=32, blank=True, null=True)
    name = models.CharField(max_length=180)
    name_bn = models.CharField(max_length=180, blank=True)
    short_name = models.CharField(max_length=40, blank=True)
    frequency = models.CharField(
        max_length=1,
        choices=Frequency.choices,
        default=Frequency.APPLICATION,
    )

    class Meta:
        ordering = ("name", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("company", "code"),
                name="erp_acc_sub_code_uniq",
            ),
            models.UniqueConstraint(
                fields=("company", "main_head", "name"),
                name="erp_acc_sub_name_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=("company", "main_head", "is_active"),
                name="erp_acc_sub_lookup_idx",
            ),
        ]

    def clean(self):
        super().clean()
        self.code = (self.code or "").strip() or None
        self.name = (self.name or "").strip()
        self.name_bn = (self.name_bn or "").strip()
        self.short_name = (self.short_name or "").strip()
        errors = {}
        if not self.name:
            errors["name"] = "Sub Head name is required."
        if self.company_id and self.main_head_id:
            if not AccountMainHead.objects.filter(
                pk=self.main_head_id,
                company_id=self.company_id,
            ).exists():
                errors["main_head"] = (
                    "Main Head must belong to the selected company."
                )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        # Do not assign a new code when editing an already-numbered record.
        # An empty update_fields is a Django no-op and must remain one.
        if self.code or not self.company_id or not self.main_head_id or (
            kwargs.get("update_fields") is not None and not kwargs["update_fields"]
        ):
            return super().save(*args, **kwargs)

        using = _numbering_database(self, kwargs)
        original_code = self.code
        try:
            with transaction.atomic(using=using):
                # Serialise number allocation for this company. The locking
                # read of existing codes also avoids stale repeatable-read
                # snapshots when called inside the view's outer transaction.
                Company.objects.using(using).select_for_update().only("pk").get(
                    pk=self.company_id
                )
                main_head = AccountMainHead.objects.using(using).filter(
                    pk=self.main_head_id,
                    company_id=self.company_id,
                ).first()
                if main_head is None:
                    # Preserve the model's existing tenant-validation errors.
                    return super().save(*args, **kwargs)

                prefix = str(main_head.code or "").strip()
                # Numeric Main Heads use the reference format 10501. For a
                # non-numeric Main Head, separate the code and the suffix.
                prefix = prefix if prefix.isdecimal() else f"{prefix}-"
                rows = list(
                    type(self).objects.using(using).select_for_update()
                    .filter(company_id=self.company_id)
                    .exclude(code__isnull=True)
                    .values_list("code", "main_head_id")
                )
                used_codes = {code for code, _ in rows if code}
                previous = [
                    _sequence_suffix(code, prefix)
                    for code, main_head_id in rows
                    if main_head_id == self.main_head_id
                ]
                next_number = max((n for n in previous if n is not None), default=0) + 1
                while True:
                    candidate = f"{prefix}{next_number:02d}"
                    if len(candidate) > 32:
                        raise ValidationError({
                            "code": "The Main Head code is too long for Sub Head numbering."
                        })
                    if candidate not in used_codes:
                        break
                    next_number += 1

                self.code = candidate
                _include_generated_field(kwargs, "code")
                return super().save(*args, **kwargs)
        except Exception:
            # A failed transaction must not leave an unsaved generated code
            # on the in-memory instance, which could be reused by a caller.
            self.code = original_code
            raise

    def __str__(self):
        identifier = self.code or str(self.pk or "New")
        return f"{self.company.code}: {identifier} - {self.name}"


class AccountInformation(CompanyAccountingRecord):
    """Company account registration, not an accounting ledger balance.

    Balance Type uses the original application's Payment / Receive values.
    ``opening_balance`` is a source value only; posting rules must be added
    later with idempotent transactions and append-only financial journals.
    """

    class BalanceType(models.TextChoices):
        PAYMENT = "P", "Payment"
        RECEIVE = "R", "Receive"

    subhead = models.ForeignKey(
        AccountSubHead,
        on_delete=models.PROTECT,
        related_name="accounts",
    )
    # Generated on save from the Sub Head short name and a sequence.
    # Example: WC-1, WC-2; existing/imported numbers are preserved.
    account_number = models.CharField(max_length=40, blank=True, null=True)
    manual_account_number = models.CharField(max_length=60, blank=True)
    name = models.CharField(max_length=200)
    account_is_user = models.BooleanField(
        default=False,
        help_text="Reference form flag only; never creates a Django login.",
    )
    father_or_proprietor = models.CharField(max_length=180, blank=True)
    village_town = models.CharField(max_length=255, blank=True)
    post_office = models.CharField(max_length=160, blank=True)
    upazila = models.CharField(max_length=160, blank=True)
    police_station = models.CharField(max_length=160, blank=True)
    customer_group = models.CharField(max_length=120, blank=True)
    balance_type = models.CharField(
        max_length=1,
        choices=BalanceType.choices,
        default=BalanceType.PAYMENT,
    )
    opening_balance = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        default=0,
        validators=[_NONNEGATIVE],
    )
    # The supplied ZIP has selectors for these but no registration screens.
    # Store the original references; add tenant-scoped FKs only after
    # confirming their existing master-data models and business rules.
    unit_project_name = models.CharField(max_length=160, blank=True)
    route_reference = models.CharField(max_length=80, blank=True)
    territory_reference = models.CharField(max_length=80, blank=True)
    region_name = models.CharField(max_length=120, blank=True)
    interest_rate = models.DecimalField(
        max_digits=9,
        decimal_places=4,
        null=True,
        blank=True,
    )
    loan_principal = models.DecimalField(
        max_digits=18,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[_NONNEGATIVE],
    )
    contact_1 = models.CharField(max_length=60, blank=True)
    contact_2 = models.CharField(max_length=60, blank=True)
    # Private storage is separate from public MEDIA_ROOT. Never use photo.url;
    # expose it only through a permission-checked company-scoped endpoint.
    photo = models.ImageField(
        upload_to=account_photo_upload_path,
        storage=PrivateAccountPhotoStorage(),
        null=True,
        blank=True,
    )

    class Meta:
        ordering = ("name", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("company", "account_number"),
                name="erp_acc_number_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=("company", "subhead", "is_active"),
                name="erp_acc_account_sub_idx",
            ),
            models.Index(
                fields=("company", "name"),
                name="erp_acc_account_name_idx",
            ),
        ]

    def clean(self):
        super().clean()
        self.name = (self.name or "").strip()
        self.account_number = (self.account_number or "").strip() or None
        self.manual_account_number = (
            self.manual_account_number or ""
        ).strip()
        self.contact_1 = (self.contact_1 or "").strip()
        self.contact_2 = (self.contact_2 or "").strip()
        errors = {}
        if not self.name:
            errors["name"] = "Account name is required."
        if self.company_id and self.subhead_id:
            if not AccountSubHead.objects.filter(
                pk=self.subhead_id,
                company_id=self.company_id,
            ).exists():
                errors["subhead"] = (
                    "Account Type / Sub Head must belong to this company."
                )
        # Only newly assigned files are validated. Existing records must remain
        # editable without reopening old media or changing generated numbers.
        try:
            validate_new_account_photo(self.photo)
        except ValidationError as exc:
            if hasattr(exc, "message_dict"):
                errors.update(exc.message_dict)
            else:
                errors["photo"] = exc.messages
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        # Once assigned, an account number is never recalculated on edit or
        # when the account is moved to a different Sub Head.
        if self.account_number or not self.company_id or not self.subhead_id or (
            kwargs.get("update_fields") is not None and not kwargs["update_fields"]
        ):
            return super().save(*args, **kwargs)

        using = _numbering_database(self, kwargs)
        original_number = self.account_number
        try:
            with transaction.atomic(using=using):
                Company.objects.using(using).select_for_update().only("pk").get(
                    pk=self.company_id
                )
                subhead = AccountSubHead.objects.using(using).filter(
                    pk=self.subhead_id,
                    company_id=self.company_id,
                ).first()
                if subhead is None:
                    # Preserve the model's existing tenant-validation errors.
                    return super().save(*args, **kwargs)

                # Follow the reference format WC-1654 / RE-383. Strip spaces
                # and punctuation from short names; use a stable fallback
                # for Sub Heads without a short name.
                prefix = re.sub(
                    r"[^A-Za-z0-9]", "", subhead.short_name or ""
                ).upper()
                if not prefix:
                    prefix = f"SH{subhead.code or subhead.pk}"
                number_prefix = f"{prefix}-"

                # Match all accounts with this prefix, including existing
                # legacy codes. The sequence is shared by the prefix inside
                # the company to avoid duplicates across Sub Heads.
                existing = list(
                    type(self).objects.using(using).select_for_update()
                    .filter(
                        company_id=self.company_id,
                        account_number__istartswith=number_prefix,
                    )
                    .values_list("account_number", flat=True)
                )
                used_numbers = {str(number).upper() for number in existing if number}
                previous = [
                    _sequence_suffix(number, number_prefix)
                    for number in existing
                ]
                next_number = max((n for n in previous if n is not None), default=0) + 1
                while True:
                    candidate = f"{number_prefix}{next_number}"
                    if len(candidate) > 40:
                        raise ValidationError({
                            "subhead": (
                                "Sub Head short name is too long to generate "
                                "an account number."
                            )
                        })
                    if candidate.upper() not in used_numbers:
                        break
                    next_number += 1

                self.account_number = candidate
                _include_generated_field(kwargs, "account_number")
                return super().save(*args, **kwargs)
        except Exception:
            self.account_number = original_number
            raise

    def __str__(self):
        identifier = self.account_number or str(self.pk or "New")
        return f"{self.company.code}: {identifier} - {self.name}"


class TransportInformation(CompanyAccountingRecord):
    """Transport registration from the supplied Transport Information page."""

    name = models.CharField(max_length=180)
    license_number = models.CharField(
        max_length=100,
        blank=True,
        null=True,
    )
    origin = models.CharField(max_length=180, blank=True)
    transport_model = models.CharField(max_length=160, blank=True)
    engine_number = models.CharField(max_length=120, blank=True)
    chassis_number = models.CharField(max_length=120, blank=True)
    manufacturing_year = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
    )
    renewal_date = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ("name", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("company", "license_number"),
                name="erp_acc_transport_license_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=("company", "is_active", "name"),
                name="erp_acc_transport_idx",
            ),
        ]

    def clean(self):
        super().clean()
        self.name = (self.name or "").strip()
        self.license_number = (self.license_number or "").strip() or None
        self.engine_number = (self.engine_number or "").strip()
        self.chassis_number = (self.chassis_number or "").strip()
        if not self.name:
            raise ValidationError({
                "name": "Transport name is required."
            })

    def __str__(self):
        return f"{self.company.code}: {self.name}"


# A05: Accounts-owned master references used by the Account Information form.
# These are deliberately separate from companies.MasterUnit (a product unit).
# Existing AccountInformation text fields are retained for backwards compatibility;
# the upcoming views/forms change will populate dropdown choices from these models.
class AccountingReferenceRecord(CompanyAccountingRecord):
    """Shared company-scoped fields for Accounts dropdown reference records.

    Each concrete reference model has its own independent company-level codes and
    names. Optional codes remain NULL when omitted so multiple uncoded records
    are permitted while assigned codes remain unique within a company.
    """

    name = models.CharField(max_length=160)
    code = models.CharField(max_length=40, blank=True, null=True)
    description = models.CharField(max_length=255, blank=True)

    class Meta:
        abstract = True

    def clean(self):
        super().clean()
        self.name = (self.name or "").strip()
        self.code = (self.code or "").strip() or None
        self.description = (self.description or "").strip()
        if not self.name:
            raise ValidationError({"name": "Name is required."})

    def __str__(self):
        identifier = f"{self.code} - " if self.code else ""
        return f"{self.company.code}: {identifier}{self.name}"


class AccountingUnitProject(AccountingReferenceRecord):
    """Named unit/project reference for account registration; not a stock unit."""

    class Meta:
        ordering = ("name", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("company", "name"),
                name="erp_acc_unitproj_name_uniq",
            ),
            models.UniqueConstraint(
                fields=("company", "code"),
                name="erp_acc_unitproj_code_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=("company", "is_active", "name"),
                name="erp_acc_unitproj_lookup_idx",
            ),
        ]


class AccountingRegion(AccountingReferenceRecord):
    """Company-specific region choices for registered accounts."""

    class Meta:
        ordering = ("name", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("company", "name"),
                name="erp_acc_region_name_uniq",
            ),
            models.UniqueConstraint(
                fields=("company", "code"),
                name="erp_acc_region_code_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=("company", "is_active", "name"),
                name="erp_acc_region_lookup_idx",
            ),
        ]


class AccountingTerritory(AccountingReferenceRecord):
    """Company-specific territory choices for registered accounts."""

    class Meta:
        ordering = ("name", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("company", "name"),
                name="erp_acc_territory_name_uniq",
            ),
            models.UniqueConstraint(
                fields=("company", "code"),
                name="erp_acc_territory_code_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=("company", "is_active", "name"),
                name="erp_acc_territory_lookup_idx",
            ),
        ]


class AccountingRoute(AccountingReferenceRecord):
    """Company-specific route choices for registered accounts."""

    class Meta:
        ordering = ("name", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("company", "name"),
                name="erp_acc_route_name_uniq",
            ),
            models.UniqueConstraint(
                fields=("company", "code"),
                name="erp_acc_route_code_uniq",
            ),
        ]
        indexes = [
            models.Index(
                fields=("company", "is_active", "name"),
                name="erp_acc_route_lookup_idx",
            ),
        ]
