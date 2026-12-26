from decimal import Decimal

from django import template

from mill.words import bangla, in_words_bn, tr as translate

register = template.Library()
ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
        "seventeen eighteen nineteen").split()
TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def group(value, places=2):
    """1234567.5 -> 12,34,567.50 (lakh / crore commas)."""
    value = Decimal(value or 0)
    sign, text = "-" if value < 0 else "", f"{abs(value):.{places}f}"
    whole, _, rest = text.partition(".")
    head, tail = whole[:-3], whole[-3:]
    parts = []
    while head:
        parts.insert(0, head[-2:])
        head = head[:-2]
    return sign + ",".join(parts + [tail]) + ("." + rest if rest else "")


@register.filter
def taka(value):
    return group(value)


@register.filter
def qty(value):
    text = group(value, 3).rstrip("0").rstrip(".")
    return text or "0"


@register.filter
def drcr(value):
    value = Decimal(value or 0)
    return "0.00" if not value else f"{group(abs(value))} {translate('Dr' if value > 0 else 'Cr')}"


def _words(n):
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS[n // 10] + ("-" + ONES[n % 10] if n % 10 else "")
    for size, name in ((10 ** 7, "crore"), (10 ** 5, "lakh"), (1000, "thousand"), (100, "hundred")):
        if n >= size:
            return f"{_words(n // size)} {name}" + (f" {_words(n % size)}" if n % size else "")


@register.filter
def in_words(value):
    value = abs(Decimal(value or 0))
    if bangla():
        return in_words_bn(value)
    taka_part, paisa = int(value), int((value % 1) * 100)
    text = _words(taka_part) + " taka"
    if paisa:
        text += f" and {_words(paisa)} paisa"
    return text[0].upper() + text[1:] + " only"


PREFIX = {"purchase": "PU", "sale": "SL", "production": "PR", "receive": "CR", "payment": "CP", "transfer": "CT", "rate_fix": "RF",
          "godown_transfer": "GT", "open_stock": "OS", "open_balance": "OB", "purchase_return": "RP", "sale_return": "RS", "stock_adjust": "SA"}


@register.filter
def vno(voucher):
    """Purchase 12 -> PU-0012"""
    return f"{PREFIX.get(voucher.kind, 'EN')}-{voucher.number:04d}"


@register.simple_tag
def t(text):
    return translate(text)


@register.filter
def tr(text):
    return translate(text)


@register.filter
def owe(value):
    return -Decimal(value or 0)


@register.simple_tag(takes_context=True)
def mill_menu(context, company):
    """The simple menu replaces the long company menu once the Rice Mill is ready."""
    from mill.access import MODULE_KEY, mill_is_open
    request = context.get("request")
    access = getattr(request, "company_access", None)
    if access is None or access.company.pk != company.pk:
        from companies.company_access import get_company_access
        access = get_company_access(request, company.slug)
    if not mill_is_open(company, access):
        return None
    name = (request.resolver_match.url_name or "").removeprefix("mill_")
    group = {"home": "home", "purchase": "purchase", "purchase_new": "purchase", "rate_fixing": "purchase", "production": "production",
             "production_new": "production", "sale": "sale", "sale_new": "sale", "cash": "cash", "cash_new": "cash", "stock": "stock",
             "product_ledger": "stock", "godown_transfer": "stock", "day_end": "day_end", "masters": "settings", "setup": "settings",
             "open_balance": "settings", "open_stock": "settings"}
    kind = getattr(context.get("v"), "kind", "")
    active = {"purchase": "purchase", "sale": "sale", "production": "production", "receive": "cash", "payment": "cash",
              "transfer": "cash", "godown_transfer": "stock"}.get(kind) if name == "entry" else None
    active = active or group.get(name) or ("reports" if request.resolver_match.url_name.startswith("mill_") else "settings")
    return {"active": active, "manage": access.can_module(MODULE_KEY, "delete"), "platform": access.is_platform_admin}
