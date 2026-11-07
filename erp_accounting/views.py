"""C09: Company-scoped accounting reference-data controllers.

These views operate only inside an active company with the Accounting module
explicitly enabled. They do not create ledger entries, post opening balances,
or change the legacy Django ``accounts`` app.

A01/A02 account and Sub Head numbers are issued by the models on save. A03/A04
expose report fields and company-scoped filters. A05 adds Unit/Project, Region,
Territory and Route CRUD plus company-local registration choices. Existing
account reference strings are retained to avoid changing historical data.

This is *reference data*, not a ledger; no transactions/opening balances are posted.
A06 validates and stores photos privately, and serves them only through an
authenticated, company-scoped endpoint (add its URL route separately).
"""

from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path
import logging
import re
import warnings

from django import forms
from django.conf import settings
from django.core.files.base import ContentFile
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.db.models.deletion import ProtectedError, RestrictedError
from django.http import FileResponse, Http404, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import NoReverseMatch, reverse
from django.views.decorators.http import require_GET, require_POST
from PIL import Image, ImageOps, UnidentifiedImageError

from companies.company_access import get_company_access
from companies.models import CompanyActivityEvent, CompanyModule

from .models import (
    AccountInformation,
    AccountMainHead,
    AccountSubHead,
    AccountingRegion,
    AccountingRoute,
    AccountingTerritory,
    AccountingUnitProject,
    TransportInformation,
)


MODULE_KEY = "accounting"
PAGE_SIZE = 20
ACTIVITY_PAGE_SIZE = 15
PHOTO_LOGGER = logging.getLogger(__name__)

# Form allow-lists are intentional: company, audit snapshots, generated IDs,
# and photo storage paths cannot be changed through browser-submitted fields.
KINDS = {
    "main-heads": (
        AccountMainHead,
        ("code", "name", "account_type", "description", "is_active"),
    ),
    "subheads": (
        AccountSubHead,
        ("main_head", "name", "name_bn", "short_name", "frequency", "is_active"),
    ),
    "accounts": (
        AccountInformation,
        (
            "subhead", "manual_account_number", "name", "account_is_user",
            "father_or_proprietor", "village_town", "post_office", "upazila",
            "police_station", "customer_group", "balance_type", "opening_balance",
            "unit_project_name", "route_reference", "territory_reference",
            "region_name", "interest_rate", "loan_principal", "contact_1",
            "contact_2", "is_active",
        ),
    ),
    "transports": (
        TransportInformation,
        (
            "name", "license_number", "origin", "transport_model",
            "engine_number", "chassis_number", "manufacturing_year",
            "renewal_date", "is_active",
        ),
    ),
    # A05: reference dictionaries share the existing CRUD endpoints and grants.
    "unit-projects": (
        AccountingUnitProject,
        ("name", "code", "description", "is_active"),
    ),
    "regions": (
        AccountingRegion,
        ("name", "code", "description", "is_active"),
    ),
    "territories": (
        AccountingTerritory,
        ("name", "code", "description", "is_active"),
    ),
    "routes": (
        AccountingRoute,
        ("name", "code", "description", "is_active"),
    ),
}

# AccountInformation intentionally keeps its existing text fields in A05.
# The displayed code of a reference item is metadata; its *name* is the string
# saved into the matching AccountInformation field. This avoids modifying old
# records or introducing FKs before historical values have been reconciled.
ACCOUNT_REFERENCE_FIELDS = {
    "unit_project_name": AccountingUnitProject,
    "region_name": AccountingRegion,
    "territory_reference": AccountingTerritory,
    "route_reference": AccountingRoute,
}
REFERENCE_KIND_TO_FIELD = {
    "unit-projects": "unit_project_name",
    "regions": "region_name",
    "territories": "territory_reference",
    "routes": "route_reference",
}


VISIBLE_KINDS = (
    "main-heads", "subheads", "accounts", "transports",
    "unit-projects", "regions", "territories", "routes",
)
SECTION_ROUTES = {
    "accounting": "subheads",  # Existing Accounts landing page remains unchanged.
    "accounting_main_heads": "main-heads",
    "accounting_subheads": "subheads",
    "accounting_accounts": "accounts",
    "accounting_transports": "transports",
    "accounting_unit_projects": "unit-projects",
    "accounting_regions": "regions",
    "accounting_territories": "territories",
    "accounting_routes": "routes",
}
SECTION_TITLES = {
    "main-heads": "Main Heads",
    "subheads": "Sub Head",
    "accounts": "Account Information",
    "transports": "Transport Information",
    "unit-projects": "Units / Projects",
    "regions": "Regions",
    "territories": "Territories",
    "routes": "Routes",
}
LIST_ROUTE = {
    "main-heads": "companies:accounting_main_heads",
    "subheads": "companies:accounting_subheads",
    "accounts": "companies:accounting_accounts",
    "transports": "companies:accounting_transports",
    "unit-projects": "companies:accounting_unit_projects",
    "regions": "companies:accounting_regions",
    "territories": "companies:accounting_territories",
    "routes": "companies:accounting_routes",
}
SEARCH_FIELDS = {
    "main-heads": ("code", "name", "account_type"),
    "subheads": (
        "code", "name", "name_bn", "short_name", "main_head__name",
        "main_head__code", "main_head__account_type", "created_by_username",
    ),
    "accounts": (
        "account_number", "manual_account_number", "name",
        "father_or_proprietor", "village_town", "post_office", "upazila",
        "police_station", "contact_1", "contact_2", "customer_group",
        "route_reference", "territory_reference", "region_name",
        "subhead__code", "subhead__name", "subhead__short_name",
        "subhead__main_head__code", "subhead__main_head__name",
        "created_by_username",
    ),
    "transports": (
        "name", "license_number", "origin", "engine_number", "chassis_number",
    ),
    "unit-projects": ("name", "code", "description", "created_by_username"),
    "regions": ("name", "code", "description", "created_by_username"),
    "territories": ("name", "code", "description", "created_by_username"),
    "routes": ("name", "code", "description", "created_by_username"),
}

# Only these server-side order-by fields can be selected by API consumers.
# Default remains name then pk so existing frontend pagination is unchanged.
SORT_FIELDS = {
    "main-heads": {
        "name": "name", "code": "code", "account_type": "account_type",
        "created_at": "created_at",
    },
    "subheads": {
        "name": "name", "code": "code", "main_head": "main_head__name",
        "account_type": "main_head__account_type", "frequency": "frequency",
        "created_at": "created_at",
    },
    "accounts": {
        "name": "name", "account_number": "account_number",
        "subhead": "subhead__name", "main_head": "subhead__main_head__name",
        "opening_balance": "opening_balance", "created_at": "created_at",
    },
    "transports": {
        "name": "name", "license_number": "license_number",
        "renewal_date": "renewal_date", "created_at": "created_at",
    },
    "unit-projects": {
        "name": "name", "code": "code", "created_at": "created_at",
    },
    "regions": {
        "name": "name", "code": "code", "created_at": "created_at",
    },
    "territories": {
        "name": "name", "code": "code", "created_at": "created_at",
    },
    "routes": {
        "name": "name", "code": "code", "created_at": "created_at",
    },
}
RELATED_FIELDS = {
    "subheads": {"main_head": "name"},
    "accounts": {"subhead": "name"},
}
READONLY_FIELDS = {
    "subheads": ("code",),
    "accounts": ("account_number",),
}


def _access(request, slug, action="view"):
    """Require tenant membership, module activation and action permission.

    CompanyAccess.can_module() intentionally checks role grants, not the
    CompanyModule toggle, so checking the toggle here is essential.
    """
    access = get_company_access(request, slug)
    if (
        not access.company.is_active
        or not CompanyModule.objects.filter(
            company=access.company,
            module_key=MODULE_KEY,
            is_active=True,
        ).exists()
        or not access.can_module(MODULE_KEY, action)
    ):
        raise PermissionDenied
    return access


def _kind(kind):
    if kind not in KINDS:
        raise Http404("Unknown accounting section.")
    return kind


def _queryset(kind, company):
    model = KINDS[kind][0]
    qs = model.objects.filter(company=company)
    if kind == "subheads":
        return qs.select_related("main_head")
    if kind == "accounts":
        return qs.select_related("subhead", "subhead__main_head")
    return qs


def _form(kind, company, *args, instance=None):
    model, editable_fields = KINDS[kind]
    form_class = type(
        "Accounting" + model.__name__ + "Form",
        (forms.ModelForm,),
        {
            "Meta": type(
                "Meta", (), {"model": model, "fields": editable_fields}
            ),
        },
    )
    form = form_class(*args, instance=instance)
    if kind == "subheads":
        existing_id = getattr(form.instance, "main_head_id", None)
        form.fields["main_head"].queryset = (
            AccountMainHead.objects.filter(company=company)
            .filter(Q(is_active=True) | Q(pk=existing_id))
            .order_by("name", "pk")
        )
    elif kind == "accounts":
        existing_id = getattr(form.instance, "subhead_id", None)
        form.fields["subhead"].queryset = (
            AccountSubHead.objects.filter(company=company)
            .filter(Q(is_active=True) | Q(pk=existing_id))
            .order_by("name", "pk")
        )
        # Progressive enhancement: while a company has no active options for
        # a field, retain the legacy text input. Once records exist, display
        # company-local dropdown choices and disallow arbitrary new values.
        # Keep an existing historical/inactive string available when editing.
        for field_name, reference_model in ACCOUNT_REFERENCE_FIELDS.items():
            names = list(
                reference_model.objects.filter(company=company, is_active=True)
                .order_by("name", "pk")
                .values_list("name", flat=True)
            )
            if not names:
                continue
            field = form.fields[field_name]
            current = str(getattr(form.instance, field_name, "") or "").strip()
            choices = [("", f"Select {field.label}")]
            choices.extend((name, name) for name in names)
            if current and current not in names:
                choices.append((current, f"{current} (existing value)"))
            form.fields[field_name] = forms.ChoiceField(
                label=field.label,
                required=False,
                choices=choices,
                help_text=field.help_text,
            )
    return form


def _json_value(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if value is None:
        return ""
    return value


# A06: Only files generated under the authorised company's private account
# directory may be read or deleted. Existing legacy MEDIA_ROOT paths are not
# served: those require a separate reviewed private-media migration.
_PRIVATE_PHOTO_PATTERN = r"erp_accounting/company_{company_id}/account_photos/[0-9a-f]{{32}}\.jpg"


class _AccountPhotoInputError(ValueError):
    """Validation error suitable for the existing JSON form-error contract."""


def _photo_storage():
    return AccountInformation._meta.get_field("photo").storage


def _safe_photo_name(company_id, name):
    if not company_id or not name:
        return False
    text = str(name)
    if not re.fullmatch(
        _PRIVATE_PHOTO_PATTERN.format(company_id=int(company_id)), text
    ):
        return False
    try:
        storage = _photo_storage()
        root = Path(storage.location).resolve()
        resolved = Path(storage.path(text)).resolve()
        return resolved.is_relative_to(root)
    except (OSError, TypeError, ValueError):
        return False


def _photo_download_url(item):
    """Expose only our permission-checked endpoint; never expose a file path."""
    if not item or not item.pk or not item.photo:
        return ""
    if not _safe_photo_name(item.company_id, item.photo.name):
        return ""
    try:
        return reverse("companies:accounting_photo", kwargs={
            "slug": item.company.slug, "item_id": item.pk,
        })
    except NoReverseMatch:
        # Allows deploying the updated controller before the one-file URL step.
        return ""


def _prepare_private_photo(uploaded):
    """Validate image bytes and re-encode as a JPEG without user metadata.

    No original filename, EXIF, GPS location, animation, or ICC metadata is
    retained; alpha is flattened to white for predictable display.
    """
    limit = int(getattr(settings, "ACCOUNTING_PHOTO_MAX_UPLOAD_BYTES", 5 * 1024 * 1024))
    max_pixels = int(getattr(settings, "ACCOUNTING_PHOTO_MAX_PIXELS", 16_000_000))
    max_dimension = int(getattr(settings, "ACCOUNTING_PHOTO_MAX_DIMENSION", 6000))
    output_dimension = int(getattr(settings, "ACCOUNTING_PHOTO_OUTPUT_MAX_DIMENSION", 1800))
    allowed = set(getattr(settings, "ACCOUNTING_PHOTO_ALLOWED_FORMATS", ("JPEG", "PNG", "WEBP")))
    if limit <= 0 or max_pixels <= 0 or max_dimension <= 0 or output_dimension <= 0:
        raise _AccountPhotoInputError("Account photo limits are not configured correctly.")
    size = getattr(uploaded, "size", None)
    if size is not None and (size <= 0 or size > limit):
        raise _AccountPhotoInputError("Photo must be nonempty and no larger than the allowed upload size.")

    suffix = Path(getattr(uploaded, "name", "") or "").suffix.lower()
    format_for_extension = {
        ".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP",
    }
    if suffix not in format_for_extension:
        raise _AccountPhotoInputError("Choose a JPEG, PNG, or WebP photo.")

    try:
        uploaded.seek(0)
        raw = uploaded.read(limit + 1)
    except (AttributeError, OSError, ValueError) as exc:
        raise _AccountPhotoInputError("Unable to read the selected photo.") from exc
    if not raw or len(raw) > limit:
        raise _AccountPhotoInputError("Photo must be nonempty and no larger than the allowed upload size.")

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(raw)) as probe:
                if probe.format not in allowed or probe.format != format_for_extension[suffix]:
                    raise _AccountPhotoInputError("Photo content must match a supported JPEG, PNG, or WebP file.")
                width, height = probe.size
                if (width <= 0 or height <= 0 or width > max_dimension
                        or height > max_dimension or width * height > max_pixels):
                    raise _AccountPhotoInputError("Photo dimensions exceed the configured limits.")
                if getattr(probe, "n_frames", 1) != 1:
                    raise _AccountPhotoInputError("Animated images are not supported.")
                probe.verify()

            with Image.open(BytesIO(raw)) as source:
                source.load()
                oriented = ImageOps.exif_transpose(source)
                if "A" in oriented.getbands() or "transparency" in oriented.info:
                    rgba = oriented.convert("RGBA")
                    rgb = Image.new("RGB", rgba.size, (255, 255, 255))
                    rgb.paste(rgba, mask=rgba.getchannel("A"))
                else:
                    rgb = oriented.convert("RGB")
                rgb.thumbnail((output_dimension, output_dimension), Image.Resampling.LANCZOS)
                result = BytesIO()
                rgb.save(result, "JPEG", quality=87, optimize=True)
                data = result.getvalue()
                if not data or len(data) > limit:
                    raise _AccountPhotoInputError("The processed photo exceeds the configured upload size.")
                return data
    except _AccountPhotoInputError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError,
            Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise _AccountPhotoInputError("The selected file is not a valid or safe photo.") from exc


def _delete_private_photo(company_id, name):
    """Never delete unrecognised or cross-tenant paths; cleanup is best effort."""
    if not _safe_photo_name(company_id, name):
        return
    try:
        _photo_storage().delete(name)
    except OSError:
        PHOTO_LOGGER.warning("Unable to clean up a private account photo for company %s", company_id)


def _serialize(item, kind):
    if item is None:
        return None
    data = {
        "id": item.pk,
        "is_active": item.is_active,
        "created_at": item.created_at.isoformat() if item.created_at else "",
        "updated_at": item.updated_at.isoformat() if item.updated_at else "",
        "created_by_username": item.created_by_username or "",
        "updated_by_username": item.updated_by_username or "",
    }
    fields = KINDS[kind][1] + READONLY_FIELDS.get(kind, ())
    for field in fields:
        if field == "is_active":
            continue
        if field in RELATED_FIELDS.get(kind, {}):
            related = getattr(item, field)
            data[field] = getattr(item, field + "_id", None) or ""
            data[field + "_label"] = (
                getattr(related, RELATED_FIELDS[kind][field], "") if related else ""
            )
        else:
            data[field] = _json_value(getattr(item, field))
    # Additional report fields are additive; existing field names and related
    # labels remain exactly as before for current frontend consumers.
    if kind == "subheads":
        main_head = item.main_head
        data.update({
            "main_head_code": main_head.code,
            "main_head_name": main_head.name,
            "main_head_account_type": main_head.account_type,
            "account_type_label": main_head.account_type,
            "frequency_label": item.get_frequency_display(),
        })
    elif kind == "accounts":
        subhead = item.subhead
        main_head = subhead.main_head
        address_parts = (
            item.village_town, item.post_office, item.upazila,
            item.police_station,
        )
        data.update({
            "subhead_code": subhead.code or "",
            "subhead_name": subhead.name,
            "subhead_short_name": subhead.short_name,
            "account_type_label": subhead.name,
            "main_head_id": main_head.pk,
            "main_head_code": main_head.code,
            "main_head_name": main_head.name,
            "main_head_account_type": main_head.account_type,
            "frequency_label": subhead.get_frequency_display(),
            "address": ", ".join(str(part).strip() for part in address_parts if part and str(part).strip()),
            "has_photo": bool(item.photo),
            "photo_url": _photo_download_url(item),
        })
        # Do not expose item.photo.name or item.photo.url in API data.
    return data


def _audit(company, user, kind, action, record_id, label, before=None, after=None):
    """Append audit data in the *same* atomic transaction as the record write."""
    old = before or {}
    new = after or {}
    changed = {
        key: {"before": old.get(key), "after": new.get(key)}
        for key in sorted(set(old) | set(new))
        if old.get(key) != new.get(key)
    }
    CompanyActivityEvent.objects.create(
        company=company,
        actor=user,
        actor_username=user.get_username(),
        module_key=MODULE_KEY,
        entity_type=kind,
        record_pk=record_id,
        record_label=str(label)[:200],
        action=action,
        before=old,
        after=new,
        changed_fields=changed,
    )


def _form_errors(form):
    return form.errors.get_json_data()


def _validation_error(error):
    if hasattr(error, "message_dict"):
        return {
            field: [{"message": str(msg)} for msg in messages]
            for field, messages in error.message_dict.items()
        }
    return {"__all__": [{"message": str(msg)} for msg in error.messages]}


def _bad_request(message, errors=None, status=400):
    return JsonResponse(
        {"success": False, "message": message, "errors": errors or {}},
        status=status,
    )


def _wants_html(request):
    return (
        "text/html" in request.headers.get("Accept", "")
        and request.headers.get("X-Requested-With") != "XMLHttpRequest"
    )


def _reference_options(model, company):
    """Return names suitable for existing text fields, never cross-tenant IDs.

    The `value` field is intentionally the name, not the code/primary key:
    AccountInformation still stores strings and does not have new foreign keys.
    """
    records = model.objects.filter(company=company, is_active=True).order_by(
        "name", "pk"
    ).values("id", "code", "name")
    return [
        {
            "id": record["id"],
            "code": record["code"] or "",
            "name": record["name"],
            "value": record["name"],
        }
        for record in records
    ]


def _reference_in_use(kind, item):
    """Protect string-based account links until FK migration is designed.

    Imported accounts may have stored either a reference name or a code. Check
    both. Lock the source record in the caller's atomic transaction.
    """
    account_field = REFERENCE_KIND_TO_FIELD.get(kind)
    if account_field is None:
        return False
    values = [str(value).strip() for value in (item.name, item.code) if value]
    if not values:
        return False
    return AccountInformation.objects.filter(
        company_id=item.company_id,
        **{f"{account_field}__in": values},
    ).exists()


def _lookups(company):
    """Company-local options for registration forms and report filters."""
    return {
        "main_heads": list(
            AccountMainHead.objects.filter(company=company, is_active=True)
            .order_by("name", "pk")
            .values("id", "code", "name", "account_type")
        ),
        "subheads": list(
            AccountSubHead.objects.filter(company=company, is_active=True)
            .order_by("name", "pk")
            .values("id", "code", "name", "short_name", "main_head_id", "frequency")
        ),
        "account_types": list(
            AccountMainHead.objects.filter(company=company, is_active=True)
            .exclude(account_type="")
            .order_by("account_type")
            .values_list("account_type", flat=True)
            .distinct()
        ),
        "frequencies": [
            {"value": value, "label": label}
            for value, label in AccountSubHead.Frequency.choices
        ],
        "balance_types": [
            {"value": value, "label": label}
            for value, label in AccountInformation.BalanceType.choices
        ],
        # Additive keys: old API consumers retain all previous lookup names.
        "unit_projects": _reference_options(AccountingUnitProject, company),
        "regions": _reference_options(AccountingRegion, company),
        "territories": _reference_options(AccountingTerritory, company),
        "routes": _reference_options(AccountingRoute, company),
    }


def _positive_id(raw, label):
    """Parse a tenant-scoped FK filter without SQL-type coercion or exceptions."""
    value = str(raw or "").strip()
    if not value:
        return None
    if not value.isascii() or not value.isdecimal() or int(value) <= 0:
        raise ValueError(f"Invalid {label} filter.")
    return int(value)


def _filter_queryset(request, kind, queryset):
    """Apply explicit report filters; never accept arbitrary ORM field names."""
    if kind in ("subheads", "accounts"):
        main_head = _positive_id(request.GET.get("main_head"), "Main Head")
        if main_head is not None:
            field = "main_head_id" if kind == "subheads" else "subhead__main_head_id"
            queryset = queryset.filter(**{field: main_head})

        classification = request.GET.get("classification", "").strip()[:80]
        if kind == "subheads":
            classification = (request.GET.get("account_type") or classification).strip()[:80]
        if classification:
            field = (
                "main_head__account_type__iexact" if kind == "subheads"
                else "subhead__main_head__account_type__iexact"
            )
            queryset = queryset.filter(**{field: classification})

    if kind == "subheads":
        frequency = request.GET.get("frequency", "").strip()
        if frequency:
            allowed = {value for value, _ in AccountSubHead.Frequency.choices}
            if frequency not in allowed:
                raise ValueError("Invalid account frequency filter.")
            queryset = queryset.filter(frequency=frequency)

    if kind == "accounts":
        # The reference Account Type dropdown selects a Sub Head. Accept
        # 'account_type' as an alias while keeping 'subhead' unambiguous.
        subhead = _positive_id(request.GET.get("subhead"), "Sub Head")
        account_type = _positive_id(request.GET.get("account_type"), "Account Type")
        if subhead is not None and account_type is not None and subhead != account_type:
            raise ValueError("Account Type and Sub Head filters do not match.")
        selected_subhead = subhead if subhead is not None else account_type
        if selected_subhead is not None:
            queryset = queryset.filter(subhead_id=selected_subhead)

        balance_type = request.GET.get("balance_type", "").strip().upper()
        if balance_type:
            allowed = {value for value, _ in AccountInformation.BalanceType.choices}
            if balance_type not in allowed:
                raise ValueError("Invalid opening balance type filter.")
            queryset = queryset.filter(balance_type=balance_type)

        account_is_user = request.GET.get("account_is_user", "").strip().lower()
        if account_is_user:
            if account_is_user not in ("yes", "no", "true", "false", "1", "0"):
                raise ValueError("Invalid Account Is User filter.")
            queryset = queryset.filter(account_is_user=account_is_user in ("yes", "true", "1"))

        has_photo = request.GET.get("has_photo", "").strip().lower()
        if has_photo:
            if has_photo not in ("yes", "no", "true", "false", "1", "0"):
                raise ValueError("Invalid photo filter.")
            populated = Q(photo__isnull=False) & ~Q(photo="")
            if has_photo in ("yes", "true", "1"):
                queryset = queryset.filter(populated)
            else:
                queryset = queryset.filter(Q(photo__isnull=True) | Q(photo=""))

        group = request.GET.get("customer_group", "").strip()[:120]
        if group:
            queryset = queryset.filter(customer_group__iexact=group)

    return queryset


def _sort_queryset(request, kind, queryset):
    key = request.GET.get("sort", "").strip()
    if not key:
        return queryset.order_by("name", "pk")
    field = SORT_FIELDS[kind].get(key)
    if not field:
        raise ValueError("Invalid sort field.")
    direction = request.GET.get("direction", "asc").strip().lower()
    if direction not in ("asc", "desc"):
        raise ValueError("Invalid sort direction.")
    prefix = "-" if direction == "desc" else ""
    return queryset.order_by(prefix + field, "pk")


@login_required
@require_GET
def accounting_home(request, slug):
    access = _access(request, slug, "view")
    url_name = getattr(request.resolver_match, "url_name", "accounting")
    kind = SECTION_ROUTES.get(url_name, "subheads")
    return render(request, "erp_accounting/accounting.html", {
        "company": access.company,
        "initial_tab": kind,
        "section_title": SECTION_TITLES[kind],
        "can_create_accounting": access.can_module(MODULE_KEY, "create"),
        "can_edit_accounting": access.can_module(MODULE_KEY, "edit"),
        "can_delete_accounting": access.can_module(MODULE_KEY, "delete"),
        "server_notice": (
            "Record created successfully."
            if request.GET.get("result") == "created"
            else "Record updated successfully."
            if request.GET.get("result") == "updated"
            else ""
        ),
    })


@login_required
@require_GET
def accounting_list(request, slug, kind):
    access = _access(request, slug, "view")
    kind = _kind(kind)
    queryset = _queryset(kind, access.company)
    status_filter = request.GET.get("status", "all").strip().lower()
    if status_filter == "active":
        queryset = queryset.filter(is_active=True)
    elif status_filter == "inactive":
        queryset = queryset.filter(is_active=False)
    elif status_filter != "all":
        return _bad_request("Invalid status filter.")

    query = request.GET.get("q", "").strip()[:120]
    if query:
        matches = Q()
        for name in SEARCH_FIELDS[kind]:
            matches |= Q(**{name + "__icontains": query})
        queryset = queryset.filter(matches)

    try:
        queryset = _filter_queryset(request, kind, queryset)
        queryset = _sort_queryset(request, kind, queryset)
    except ValueError as exc:
        return _bad_request(str(exc))

    page = Paginator(queryset, PAGE_SIZE).get_page(request.GET.get("page", "1"))
    return JsonResponse({
        "success": True,
        "items": [_serialize(item, kind) for item in page.object_list],
        "count": page.paginator.count,
        "has_more": page.has_next(),
        "next_page": page.next_page_number() if page.has_next() else None,
        "lookups": _lookups(access.company) if request.GET.get("lookups") == "1" else {},
    })


@login_required
@require_GET
def accounting_create(request, slug, kind):
    access = _access(request, slug, "create")
    kind = _kind(kind)
    return render(request, "erp_accounting/accounting_form.html", {
        "company": access.company,
        "kind": kind,
        "section_title": SECTION_TITLES[kind],
        "form": _form(kind, access.company),
        "is_edit": False,
        "list_url": reverse(LIST_ROUTE[kind], kwargs={"slug": slug}),
    })


@login_required
@require_GET
def accounting_edit(request, slug, kind, item_id):
    access = _access(request, slug, "edit")
    kind = _kind(kind)
    item = get_object_or_404(_queryset(kind, access.company), pk=item_id)
    return render(request, "erp_accounting/accounting_form.html", {
        "company": access.company,
        "kind": kind,
        "section_title": SECTION_TITLES[kind],
        "form": _form(kind, access.company, instance=item),
        "is_edit": True,
        "item": item,
        "photo_preview_url": _photo_download_url(item) if kind == "accounts" else "",
        "list_url": reverse(LIST_ROUTE[kind], kwargs={"slug": slug}),
    })


@login_required
@require_POST
def accounting_save(request, slug, kind):
    access = _access(request, slug, "view")
    kind = _kind(kind)
    raw_id = str(request.POST.get("id", "")).strip()
    if raw_id and (not raw_id.isascii() or not raw_id.isdecimal()):
        return _bad_request("Invalid record identifier.")
    is_edit = bool(raw_id)
    if not access.can_module(MODULE_KEY, "edit" if is_edit else "create"):
        raise PermissionDenied

    # A06: Account photo is not a general-purpose form field: its upload,
    # replacement and removal are explicitly handled here. Other KINDS retain
    # their exact original form field allow-lists and save behaviour.
    uploaded_photo = request.FILES.get("photo") if kind == "accounts" else None
    remove_photo = kind == "accounts" and str(
        request.POST.get("remove_photo", "")
    ).strip().lower() in ("1", "true", "yes", "on")
    if uploaded_photo is not None and remove_photo:
        return _bad_request(
            "Choose either a replacement photo or Remove photo, not both.",
            {"photo": [{"message": "Choose upload or removal."}]},
        )
    prepared_photo = None
    if uploaded_photo is not None:
        try:
            prepared_photo = _prepare_private_photo(uploaded_photo)
        except _AccountPhotoInputError as exc:
            return _bad_request(
                "Please correct the highlighted fields.",
                {"photo": [{"message": str(exc)}]},
            )

    model = KINDS[kind][0]
    data = request.POST.copy()
    if not is_edit and "is_active" not in data:
        data["is_active"] = "on"

    written_photo_name = ""  # Remove new file on DB failure/rollback.
    try:
        with transaction.atomic():
            item = (
                get_object_or_404(
                    model.objects.select_for_update(),
                    company=access.company,
                    pk=int(raw_id),
                ) if is_edit else None
            )
            before = _serialize(item, kind) if item is not None else None
            old_photo_name = (
                str(item.photo.name or "") if kind == "accounts" and item else ""
            )
            form = _form(kind, access.company, data, instance=item)
            if not form.is_valid():
                return _bad_request(
                    "Please correct the highlighted fields.", _form_errors(form)
                )
            item = form.save(commit=False)
            item.company = access.company
            if kind in REFERENCE_KIND_TO_FIELD:
                # The current AccountInformation fields are bounded strings.
                # Do not create a selectable reference which cannot be saved
                # by the Account form (e.g. an 110-char Route name).
                account_field = REFERENCE_KIND_TO_FIELD[kind]
                limit = AccountInformation._meta.get_field(account_field).max_length
                if len(item.name) > limit:
                    return _bad_request(
                        "Please correct the highlighted fields.",
                        {"name": [{"message": (
                            f"Name cannot exceed {limit} characters when used "
                            f"as an Account {account_field.replace('_', ' ')}."
                        )}]},
                    )
                if is_edit and before is not None:
                    changed_identity = (
                        before.get("name") != item.name
                        or (before.get("code") or "") != (item.code or "")
                    )
                    if changed_identity and _reference_in_use(kind, model.objects.get(
                        pk=item.pk, company=access.company
                    )):
                        return _bad_request(
                            "This reference is used by existing accounts. "
                            "Keep its name/code unchanged or update those "
                            "accounts before renaming it.",
                            status=409,
                        )
            # All regular fields are valid before writing a file. Re-encoded
            # images use the existing ImageField's private storage and the
            # existing upload_to function. Never write to MEDIA_ROOT directly.
            if kind == "accounts":
                if prepared_photo is not None:
                    item.photo.save(
                        "account-photo.jpg", ContentFile(prepared_photo), save=False
                    )
                    written_photo_name = str(item.photo.name or "")
                    if not _safe_photo_name(access.company.pk, written_photo_name):
                        raise OSError("Private storage generated an invalid file path.")
                elif remove_photo:
                    item.photo = None
            username = request.user.get_username()
            if not is_edit:
                item.created_by = request.user
                item.created_by_username = username
            item.updated_by = request.user
            item.updated_by_username = username
            item.save()  # CompanyAccountingRecord.save() invokes full_clean().
            after = _serialize(item, kind)
            audit_after = dict(after)
            if kind == "accounts" and (prepared_photo is not None or remove_photo):
                audit_after["photo_change"] = (
                    "uploaded" if prepared_photo is not None else "removed"
                )
            _audit(
                access.company, request.user, kind,
                "update" if is_edit else "create",
                item.pk, getattr(item, "name", str(item.pk)),
                before=before, after=audit_after,
            )
            if kind == "accounts" and old_photo_name and (
                prepared_photo is not None or remove_photo
            ):
                transaction.on_commit(
                    lambda company_pk=access.company.pk, name=old_photo_name:
                        _delete_private_photo(company_pk, name)
                )
    except ValidationError as exc:
        if written_photo_name:
            _delete_private_photo(access.company.pk, written_photo_name)
        return _bad_request(
            "Please correct the highlighted fields.", _validation_error(exc)
        )
    except IntegrityError:
        if written_photo_name:
            _delete_private_photo(access.company.pk, written_photo_name)
        return _bad_request(
            "A record with the same identifying information already exists.",
            status=409,
        )
    except OSError:
        if written_photo_name:
            _delete_private_photo(access.company.pk, written_photo_name)
        return _bad_request(
            "Secure photo storage is unavailable. Please retry or contact an administrator.",
            status=503,
        )
    except Exception:
        if written_photo_name:
            _delete_private_photo(access.company.pk, written_photo_name)
        raise

    if _wants_html(request):
        target = reverse(LIST_ROUTE[kind], kwargs={"slug": slug})
        return HttpResponseRedirect(target + ("?result=updated" if is_edit else "?result=created"))
    return JsonResponse({
        "success": True,
        "message": "Record updated successfully." if is_edit else "Record created successfully.",
        "item": after,
    }, status=200 if is_edit else 201)


@login_required
@require_POST
def accounting_delete(request, slug, kind, item_id):
    access = _access(request, slug, "delete")
    kind = _kind(kind)
    try:
        with transaction.atomic():
            item = get_object_or_404(
                KINDS[kind][0].objects.select_for_update(),
                company=access.company, pk=item_id,
            )
            before = _serialize(item, kind)
            photo_to_delete = (
                str(item.photo.name or "") if kind == "accounts" else ""
            )
            if kind in REFERENCE_KIND_TO_FIELD and _reference_in_use(kind, item):
                return _bad_request(
                    "This reference is used by existing accounts and cannot be deleted.",
                    status=409,
                )
            name = item.name
            item.delete()
            _audit(
                access.company, request.user, kind,
                "delete", item_id, name, before=before,
            )
            if photo_to_delete:
                transaction.on_commit(
                    lambda company_pk=access.company.pk, stored=photo_to_delete:
                        _delete_private_photo(company_pk, stored)
                )
    except (ProtectedError, RestrictedError, IntegrityError):
        return _bad_request("This record is in use and cannot be deleted.", status=409)
    return JsonResponse({"success": True, "message": "Record deleted successfully."})


@login_required
@require_GET
def accounting_activity(request, slug):
    access = _access(request, slug, "view")
    kind = request.GET.get("kind", "").strip()
    if kind:
        kind = _kind(kind)
    queryset = CompanyActivityEvent.objects.filter(
        company=access.company, module_key=MODULE_KEY,
    )
    if kind:
        queryset = queryset.filter(entity_type=kind)
    page = Paginator(
        queryset.order_by("-created_at", "-pk"), ACTIVITY_PAGE_SIZE
    ).get_page(request.GET.get("page", "1"))
    return JsonResponse({
        "success": True,
        "items": [
            {
                "id": event.pk,
                "action": event.action,
                "entity_type": event.entity_type,
                "record_id": event.record_pk,
                "record_label": event.record_label,
                "username": event.actor_username,
                "date": event.created_at.isoformat(),
                "changed_fields": list(event.changed_fields.keys()),
            }
            for event in page.object_list
        ],
        "count": page.paginator.count,
        "has_more": page.has_next(),
        "next_page": page.next_page_number() if page.has_next() else None,
    })


@login_required
@require_GET
def accounting_photo(request, slug, item_id):
    """Stream one Account Information photo only to an authorised tenant member.

    Do not serve private files with django.views.static.serve or MEDIA_URL;
    never accept an untrusted filename from the request.
    """
    access = _access(request, slug, "view")
    item = get_object_or_404(
        AccountInformation.objects.filter(company=access.company), pk=item_id
    )
    stored_name = str(item.photo.name or "") if item.photo else ""
    if not _safe_photo_name(access.company.pk, stored_name):
        raise Http404("Account photo not found.")
    try:
        photo_file = _photo_storage().open(stored_name, "rb")
    except (OSError, ValueError):
        raise Http404("Account photo not found.")

    response = FileResponse(photo_file, content_type="image/jpeg")
    response["Content-Disposition"] = 'inline; filename="account-photo.jpg"'
    response["Cache-Control"] = "private, no-store, max-age=0"
    response["Vary"] = "Cookie"
    response["X-Content-Type-Options"] = "nosniff"
    response["Cross-Origin-Resource-Policy"] = "same-origin"
    response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    response["Referrer-Policy"] = "no-referrer"
    return response
