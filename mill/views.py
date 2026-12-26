import json
import re
import uuid
from datetime import date as Date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.core.paginator import Paginator
from django.db.models import F, Q, Sum
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from companies.models import MasterCategory, MasterGodown, MasterProduct, MasterUnit
from erp_accounting.models import AccountInformation, AccountSubHead

from . import posting, queries
from .access import mill_view, page
from .dashboard import figures
from .models import (AccountBalance, Bank, CashParty, DayClose, ProductRate, VoucherLine, LedgerEntry, StockCost, StockEntry, StockPosition, SystemAccount, Voucher, VoucherRevision)
from .posting import Line, PostingError
from .setup import MODULE_KEY, is_ready, prepare_company
from .templatetags.mill_format import PREFIX, vno
from .words import tr, tr_message

K = Voucher.Kind
ZERO = Decimal("0")
MEMO = {
    K.PURCHASE: {"title": "Purchase", "party_label": "Supplier", "side": "in", "save": "Save purchase"},
    K.SALE: {"title": "Sale", "party_label": "Customer", "side": "out", "save": "Save sale"},
}


# ---------------------------------------------------------------- helpers
def number(value, label="Number"):
    if value in (None, ""):
        return None
    try:
        result = Decimal(str(value).replace(",", "").strip())
    except InvalidOperation:
        raise PostingError(f"{label} is not a number.")
    if not result.is_finite() or abs(result) >= Decimal("1e14"):
        raise PostingError(f"{label} is too large.")
    return result


def day(value, default):
    try:
        return Date.fromisoformat(value or "")
    except ValueError:
        return default


def period(request):
    today = request.mill.business_date
    start = day(request.GET.get("from"), today.replace(day=1))
    end = day(request.GET.get("to"), today)
    return (start, end) if start <= end else (end, start)


def find(model, company, pk, label):
    try:
        item = model.objects.filter(company=company, pk=int(pk)).first()
    except (TypeError, ValueError):
        item = None
    if item is None:
        raise PostingError(f"Choose the {label}.")
    return item


def unit_of(product):
    return product.unit.name if product.unit_id else "kg"


def is_kg(product):
    return unit_of(product).strip().lower() in ("kg", "kgs", "kilogram", "কেজি")


def is_bag(product):
    return unit_of(product).strip().lower() in ("bag", "bags", "বস্তা", "ব্যাগ")


def describe(lines, mill):
    """Quantities and rates of saved lines, for the view page and the printed memo."""
    for l in lines:
        l.uom, l.kgs = unit_of(l.product), is_kg(l.product)
        weight = l.kg if l.kgs else (l.bags * l.bag_kg if is_bag(l.product) else ZERO)   # real kg
        l.mon_qty = weight / mill.mon_kg
        if not weight:
            l.mon_rate = ZERO
        l.per_bag = l.bag_rate or (l.amount / l.bags if l.bags and l.amount else ZERO)
    return len({l.uom for l in lines}) == 1


def read_lines(company, rows, side, mill):
    if not isinstance(rows, list) or len(rows) > 200:
        raise PostingError("Too many lines in one entry.")
    products = MasterProduct.objects.filter(company=company).select_related("category", "unit").in_bulk(
        [int(r["product"]) for r in rows if str(r.get("product") or "").isdigit()])
    godowns = MasterGodown.objects.filter(company=company).in_bulk(
        [int(r["godown"]) for r in rows if str(r.get("godown") or "").isdigit()])
    lines = []
    for i, r in enumerate(rows, 1):
        product = products.get(int(r["product"])) if str(r.get("product") or "").isdigit() else None
        godown = godowns.get(int(r["godown"])) if str(r.get("godown") or "").isdigit() else None
        if product is None:
            raise PostingError(f"Line {i}: choose the product.")
        if godown is None:
            raise PostingError(f"Line {i}: choose the godown.")
        bags, bag_kg, qty = number(r.get("bags"), "Bags") or 0, number(r.get("bag_kg"), "Bag size") or 0, number(r.get("kg"), "Kg")
        rate, per = number(r.get("rate"), "Rate"), r.get("rate_per") if r.get("rate_per") in ("mon", "kg", "bag") else "mon"
        if is_bag(product):   # the unit is the bag itself: quantity and bags are the same number
            bags = bags or qty or 0
            qty = bags
            if per == "mon" and rate:   # a mon rate is turned into a rate for one bag
                if bag_kg <= 0:
                    raise PostingError(f"Line {i}: enter kg per bag to use a mon rate.")
                rate, per = (rate * bag_kg / mill.mon_kg).quantize(Decimal("0.0001")), "bag"
        line = Line(product, godown, side, bags=bags, bag_kg=bag_kg, kg=qty, rate=rate,
                    note=str(r.get("note") or "").strip()[:160], rate_per=per, mon_kg=mill.mon_kg)
        if is_bag(product):
            line.mon_rate = line.amount / (bags * bag_kg) * mill.mon_kg if bags and bag_kg else ZERO
        lines.append(line)
    return lines


def read_entry(company, kind, d, mill):
    """Turn the browser's JSON into arguments for the posting rule."""
    text = lambda key, size: str(d.get(key) or "").strip()[:size]
    amount = lambda key: number(d.get(key), key.replace("_", " ").capitalize()) or ZERO
    if kind in (K.PURCHASE, K.SALE):
        mode = "cash" if d.get("mode") == "cash" else "credit"
        party = find(AccountInformation, company, d.get("party"), "party") if d.get("party") or mode == "credit" else None
        cash = mode == "cash"
        advance = amount("rent_advance")
        if advance < 0:
            raise PostingError("Check discount, vehicle rent and load/unload.")
        return dict(
            party_name=party.name if party else text("party_name", 200), contact=text("contact", 60) if cash else "",
            address=text("address", 255) if cash else "", rent_advance=advance,
            lines=read_lines(company, d.get("lines"), MEMO[kind]["side"], mill), party=party, mode=mode,
            discount=amount("discount"), transport=amount("transport"), loading=amount("loading"), paid=amount("paid"),
            manual_memo=text("manual_memo", 60), vehicle_no=text("vehicle_no", 60), comment=text("comment", 255))
    if kind == K.OPEN_STOCK:
        return dict(lines=read_lines(company, d.get("lines"), "in", mill), comment=text("comment", 255))
    if kind == K.PRODUCTION:
        return dict(
            inputs=read_lines(company, d.get("inputs"), "out", mill), outputs=read_lines(company, d.get("outputs"), "in", mill),
            dryer_no=text("dryer_no", 40), unit_name=text("unit_name", 80), extra_cost=amount("extra_cost"),
            accept_difference=d.get("accept_difference") is True, comment=text("comment", 255))
    if kind == K.GODOWN_TRANSFER:
        return dict(lines=read_lines(company, d.get("lines"), "out", mill),
                    to_godown=find(MasterGodown, company, d.get("to_godown"), "godown to send to"), comment=text("comment", 255))
    if kind == K.RATE_FIX:
        purchase = find(Voucher, company, d.get("purchase"), "purchase")
        return dict(purchase=purchase, comment=text("comment", 255),
                    rates={int(k): number(v, "Rate") for k, v in (d.get("rates") or {}).items() if str(k).isdigit()})
    if kind == K.TRANSFER and d.get("direction") == "receive":   # "receive": money leaves this account to the contra
        d = {**d, "party": d.get("other"), "other": d.get("party")}
    party = find(AccountInformation, company, d.get("party"), "account")
    if kind == K.OPEN_BALANCE:
        return dict(party=party, amount=amount("amount"), side="dr" if d.get("side") == "dr" else "cr")
    other = find(AccountInformation, company, d.get("other"), "second account") if d.get("other") or kind == K.TRANSFER else None
    return dict(party=party, amount=amount("amount"), other=other, comment=text("comment", 255))


def fail(message, status=400):
    return JsonResponse({"ok": False, "message": tr_message(message), "ask": "The limit is" in str(message)}, status=status)


def voucher_json(v):
    """Fill a form again when an entry is edited."""
    row = lambda l: {
        "product": l.product_id, "product_text": l.product.name, "godown": l.godown_id, "godown_text": l.godown.name,
        "bags": str(l.bags.normalize()) if l.bags else "", "bag_kg": str(l.bag_kg.normalize()) if l.bag_kg else "",
        "kg": f"{l.kg:f}", "rate": f"{l.mon_rate:.4f}" if l.amount and not l.is_main and not (v.kind == K.PRODUCTION and l.side == "out") else "",
        "rate_per": "mon", "side": l.side, "note": l.note,
        "uom": unit_of(l.product),
        **({"bag_kg": f"{l.product.bag_size.normalize():f}"} if is_bag(l.product) and not l.bag_kg and l.product.bag_size else {}),
        **({"rate": f"{l.rate_kg.normalize():f}", "rate_per": "kg"} if l.rate_kg and not is_kg(l.product) else {}),
        **({"rate": f"{l.bag_rate:f}", "rate_per": "bag"} if l.bag_rate else {})}
    data = {k: str(getattr(v, k) or "") for k in (
        "manual_memo", "vehicle_no", "dryer_no", "unit_name", "comment", "mode", "discount", "transport", "loading",
        "paid", "extra_cost", "contact", "address", "rent_advance")}
    if v.kind in (K.PURCHASE, K.SALE) and v.party_id:
        # balance as it was without this memo
        now = getattr(AccountBalance.objects.filter(account_id=v.party_id).first(), "balance", ZERO)
        data["party_balance"] = str(now - (v.total - v.paid) * (1 if v.kind == K.SALE else -1))
    data.update(id=v.pk, revision=v.revision, number=v.number, amount=str(v.total), party=v.party_id or "",
                party_text=v.party_name, other=v.other_account_id or "", side="dr" if v.comment == "Owes us" else "cr",
                other_text=v.other_account.name if v.other_account else "",
                lines=[row(l) for l in v.lines.select_related("product__unit", "godown")])
    return data


def form_page(request, company, template, kind, **context):
    old = None
    if request.GET.get("edit"):
        v = get_object_or_404(Voucher.objects.select_related("other_account"), company=company, pk=request.GET["edit"], kind=kind)
        if not request.company_access.can_module(MODULE_KEY, "edit"):
            return page(request, company, "mill/message.html", title="Not allowed", text="Your role cannot edit entries.")
        old = voucher_json(v)
        context["title"] = context["title"].replace("New ", "Change ")
    godowns = list(MasterGodown.objects.filter(company=company, is_active=True).values("id", "name")[:300])
    if kind in (K.PURCHASE, K.SALE):
        seen = Voucher.objects.filter(company=company).exclude(vehicle_no="").order_by("-pk").values_list("vehicle_no", flat=True)[:300]
        context["vehicles"] = list(dict.fromkeys(seen))[:40]
    return page(request, company, template, kind=kind, token=uuid.uuid4().hex, old=old, godowns=godowns,
                save_url=reverse("companies:mill_save", args=[company.slug, kind]), **context)


# ------------------------------------------------------------------ setup
@mill_view(needs_ready=False)
def setup(request, company):
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "prepare":
                prepare_company(company, request.user, day(request.POST.get("start_date"), None))
                return redirect("companies:mill_setup", company.slug)
            if action == "rules" and request.mill:
                m = request.mill
                mon, limit = number(request.POST.get("mon_kg")), number(request.POST.get("limit"))
                if not mon or mon <= 0 or limit is None or not 0 <= limit <= 100:
                    raise PostingError("Check the mon weight and the difference limit.")
                if mon != m.mon_kg and Voucher.objects.filter(company=company).exclude(kind=K.OPEN_BALANCE).exists():
                    raise PostingError("1 mon cannot change after goods are entered, because old rates would change.")
                m.mon_kg, m.output_rate_diff_pct = mon, limit
                m.memo_note, m.updated_by_username = request.POST.get("memo_note", "")[:255], request.user.get_username()
                m.save()
                return redirect(reverse("companies:mill_setup", args=[company.slug]) + "?saved=1")
        except PostingError as error:
            return page(request, company, "mill/setup.html", tabs="settings", tab="rules", title="Settings", ready=is_ready(company), error=tr_message(error))
    system = SystemAccount.objects.filter(company=company).select_related("account")
    return page(request, company, "mill/setup.html", tabs="settings", tab="rules", title="Settings", ready=is_ready(company), system=system,
                saved=request.GET.get("saved"), has_entries=Voucher.objects.filter(company=company).exists())


@mill_view("delete")
def masters(request, company):
    """One simple place for products, categories, parties and godowns."""
    tab = request.GET.get("tab") if request.GET.get("tab") in ("product", "party", "godown", "category") else "product"
    q = request.GET.get("q", "").strip()[:80]
    system = SystemAccount.objects.filter(company=company).values("account")
    if tab == "product":
        rows = MasterProduct.objects.filter(company=company).exclude(category__name__startswith="__").select_related("category").order_by(
            "category__name", "name")
        rows = rows.filter(Q(name__icontains=q) | Q(code__icontains=q)) if q else rows
    elif tab == "party":
        rows = AccountInformation.objects.filter(company=company).exclude(pk__in=system).select_related("subhead").order_by("name")
        rows = rows.filter(Q(name__icontains=q) | Q(account_number__istartswith=q) | Q(contact_1__startswith=q)) if q else rows
    elif tab == "category":
        rows = MasterCategory.objects.filter(company=company).exclude(name__startswith="__").order_by("name")
        rows = rows.filter(name__icontains=q) if q else rows
    else:
        rows = MasterGodown.objects.filter(company=company).order_by("number")
        rows = rows.filter(name__icontains=q) if q else rows
    item = rows.filter(pk=request.GET["edit"]).first() if request.GET.get("edit", "").isdigit() else None
    return page(request, company, "mill/masters.html", tabs="settings", tab=tab, title="Settings", q=q, item=item, show=tab,
                rows=Paginator(rows, 50).get_page(request.GET.get("page")),
                categories=MasterCategory.objects.filter(company=company, is_active=True).exclude(name__startswith="__").order_by("name"),
                subheads=AccountSubHead.objects.filter(company=company, is_active=True).select_related("main_head").order_by(
                    "main_head__name", "name"))


@mill_view("create")
@require_POST
def master_add(request, company, tab):
    """Add one item, or change it when the form sends its id (managers only)."""
    d = request.POST
    name = d.get("name", "").strip()[:160]
    who = {"created_by": request.user, "created_by_username": request.user.get_username()}
    manager = request.company_access.can_module(MODULE_KEY, "delete")
    quick = d.get("quick") in ("supplier", "customer") and tab == "party" and not d.get("id")
    if not manager and not quick:
        return fail("Your role does not allow this.", 403)
    try:
        if not name:
            raise PostingError("Write the name.")
        model = {"godown": MasterGodown, "party": AccountInformation, "category": MasterCategory}.get(tab, MasterProduct)
        old = find(model, company, d["id"], "item") if d.get("id") else None
        same = model.objects.filter(company=company, name__iexact=name).exclude(pk=old.pk if old else None)
        if same.exists():
            raise PostingError("This name already exists.")
        active = d.get("is_active") != "0"
        if tab == "godown":
            number_ = d.get("number", "").strip()[:40] or (old.number if old else str(MasterGodown.objects.filter(company=company).count() + 1))
            item = old or MasterGodown(company=company, **who)
            item.name, item.number, item.is_active = name, number_, active
        elif tab == "category":
            item = old or MasterCategory(company=company, **who)
            item.name, item.is_active = name[:120], active
        elif tab == "party":
            if quick:
                sub = AccountSubHead.objects.filter(
                    company=company, main_head__name="Suppliers" if d["quick"] == "supplier" else "Customer").order_by(
                    "-short_name" if d["quick"] == "customer" else "pk").first()
                if sub is None:
                    raise PostingError("Choose the account type.")
            else:
                sub = find(AccountSubHead, company, d.get("subhead"), "account type")
            item = old or AccountInformation(company=company, **who)
            if old:
                if SystemAccount.objects.filter(company=company, account=old).exists():
                    raise PostingError("This account is kept by the system.")
                if old.subhead.main_head_id != sub.main_head_id and LedgerEntry.objects.filter(company=company, account=old).exists():
                    raise PostingError("The account type cannot change after entries are made.")
            item.name, item.subhead, item.is_active = name, sub, active
            item.contact_1, item.village_town = d.get("phone", "").strip()[:60], d.get("address", "").strip()[:255]
        else:
            item = old
            if item is None:
                n = MasterProduct.objects.filter(company=company).count() + 1
                while MasterProduct.objects.filter(company=company, code=f"P{n:04d}").exists():
                    n += 1
                unit = MasterUnit.objects.get_or_create(company=company, name="Kilogram", defaults={"symbol": "kg"})[0]
                item = MasterProduct(company=company, code=f"P{n:04d}", unit=unit, **who)
            item.name, item.category, item.is_active = name, find(MasterCategory, company, d.get("category"), "category"), active
            item.bag_size, item.alert_quantity = number(d.get("bag_size"), "Bag size"), number(d.get("alert"), "Alert quantity")
        item.save()
    except (PostingError, ValidationError) as error:
        return fail(" ".join(error.messages) if isinstance(error, ValidationError) else str(error))
    return JsonResponse({"ok": True, "id": item.pk, "text": item.name, "message": f"{item.name} {tr('saved.')}",
                         "url": reverse("companies:mill_masters", args=[company.slug]) + f"?tab={tab}" if manager else ""})


@mill_view("delete")
@require_http_methods(["GET", "POST"])
def banks(request, company):
    here = reverse("companies:mill_banks", args=[company.slug])
    pick = request.GET.get("edit", "")
    item = Bank.objects.filter(company=company, pk=pick).first() if pick.isdigit() else None
    error = ""
    if request.method == "POST":
        d = request.POST
        item = item or Bank(company=company)
        item.name, item.branch = d.get("name", "").strip()[:120], d.get("branch", "").strip()[:120]
        item.contact, item.enabled = d.get("contact", "").strip()[:120], d.get("enabled") == "on"
        if not item.name:
            error = tr("Write the name.")
        elif Bank.objects.filter(company=company, name__iexact=item.name, branch__iexact=item.branch).exclude(pk=item.pk).exists():
            error = tr("This bank branch already exists.")
        else:
            item.save()
            return redirect(here + "?done=saved")
    done = {"saved": "Bank saved.", "deleted": "Bank deleted."}.get(request.GET.get("done"))
    return page(request, company, "mill/banks.html", tabs="settings", tab="banks", title="Banks", item=item, error=error,
                done=done, rows=Paginator(Bank.objects.filter(company=company), 50).get_page(request.GET.get("page")))


@mill_view("delete")
@require_POST
def bank_delete(request, company, pk):
    get_object_or_404(Bank, company=company, pk=pk).delete()
    return redirect(reverse("companies:mill_banks", args=[company.slug]) + "?done=deleted")


# ------------------------------------------------------------- daily work
@mill_view()
def home(request, company):
    today = request.mill.business_date
    d = queries.dashboard(company, today)
    d["recent"] = list(d["recent"])
    _figures(d["recent"])
    f = figures(company, request.GET, today, request.mill_lang) if request.company_access.can_module(MODULE_KEY, "delete") else None
    return page(request, company, "mill/home.html", title="Dashboard", d=d, f=f)


def _ratio(company, start, end):
    rows = dict(VoucherLine.objects.filter(voucher__company=company, voucher__kind=K.PRODUCTION, voucher__status="posted",
                                           voucher__date__range=(start, end)).values_list("side").annotate(Sum("kg")).order_by())
    return f"{rows.get('in', 0) * 100 / rows['out']:.2f}" if rows.get("out") else ""


def _figures(vouchers):
    for v in vouchers:
        v.kg_total = sum((l.kg for l in v.lines.all()), ZERO)
        v.left = v.total - v.paid
        if v.kind == K.PRODUCTION:
            queries.add_yield(v)


def _rows(request, company, kinds):
    """Newest first, read by cursor: page 5,000 is as quick as page 1."""
    start, end = day(request.GET.get("from"), None), day(request.GET.get("to"), None)
    q, status = request.GET.get("q", "").strip()[:80], request.GET.get("status", "")
    rows = Voucher.objects.filter(company=company)
    if kinds:
        rows = rows.filter(kind=kinds[0]) if len(kinds) == 1 else rows.filter(kind__in=kinds)
    if start:
        rows = rows.filter(date__gte=start)
    if end:
        rows = rows.filter(date__lte=end)
    if status == "cancelled":
        rows = rows.filter(status="cancelled")
    elif status == "pending":
        rows = rows.filter(rate_pending=True, status="posted")
    elif status == "due":
        rows = rows.filter(status="posted", rate_pending=False, total__gt=F("paid"))
    elif status == "paid":
        rows = rows.filter(status="posted", rate_pending=False, total__lte=F("paid"))
    if q:
        code = re.fullmatch(r"([A-Za-z]{2})-?0*(\d{1,17})", q)
        kind = next((k for k, p in PREFIX.items() if code and p == code[1].upper()), None)
        if kind:
            rows = rows.filter(kind=kind, number=int(code[2]))
        else:
            parties = list(AccountInformation.objects.filter(company=company).filter(
                Q(name__icontains=q) | Q(account_number__iexact=q)).values_list("pk", flat=True)[:300])
            match = Q(party__in=parties) | Q(dryer_no=q) | Q(manual_memo=q) | Q(vehicle_no__iexact=q)
            if q.isdigit():
                match |= Q(number=int(q)) if len(q) < 18 else Q()
            rows = rows.filter(match)
    cursor = request.GET.get("after", "").split("_")
    if len(cursor) == 2 and cursor[1].isdigit() and day(cursor[0], None):
        at, pk = day(cursor[0], None), int(cursor[1])
        rows = rows.filter(Q(date__lt=at) | Q(date=at, pk__lt=pk))
    found = list(rows.select_related("other_account").prefetch_related("lines__product__category").order_by("-date", "-id")[:41])
    more, found = len(found) == 41, found[:40]
    _figures(found)
    return dict(rows=found, more=f"{found[-1].date.isoformat()}_{found[-1].pk}" if more else "", start=start, end=end, q=q, status=status)


def _list(part, title, text, *kinds):
    @mill_view()
    @require_GET
    def view(request, company):
        context = _rows(request, company, kinds)
        if request.GET.get("part"):
            return page(request, company, "mill/_rows.html", part=part, **context)
        context["waiting"] = Voucher.objects.filter(
            company=company, rate_pending=True, status="posted").count() if part == "purchase" else 0
        return page(request, company, "mill/list.html", title=title, text=text, part=part,
                    new_url=reverse(f"companies:mill_{part}_new", args=[company.slug]), **context)
    return view


purchase_list = _list("purchase", "Purchase", "Paddy and goods bought from suppliers", K.PURCHASE)
sale_list = _list("sale", "Sale", "Rice and goods sold to customers", K.SALE)
production_list = _list("production", "Production", "One entry for one dryer slip", K.PRODUCTION)
cash_list = _list("cash", "Cash", "Money received and paid", K.RECEIVE, K.PAYMENT, K.TRANSFER)


def _memo(kind):
    @mill_view("create")
    def view(request, company):
        return form_page(request, company, "mill/memo.html", kind, meta=MEMO[kind], title="New " + MEMO[kind]["title"].lower())
    return view


purchase, sale = _memo(K.PURCHASE), _memo(K.SALE)


@mill_view("create")
def production(request, company):
    return form_page(request, company, "mill/production.html", K.PRODUCTION, title="New production")


@mill_view("create")
def cash(request, company):
    kind = request.GET.get("kind") if request.GET.get("kind") in (K.RECEIVE, K.PAYMENT, K.TRANSFER) else K.RECEIVE
    recent = Voucher.objects.filter(company=company, kind__in=[K.RECEIVE, K.PAYMENT, K.TRANSFER]).select_related("other_account").order_by("-id")[:20]
    cash_account = queries.sys_account(company, SystemAccount.Role.CASH)
    balance = AccountBalance.objects.filter(account=cash_account).first()
    return form_page(request, company, "mill/cash.html", kind, title="Cash Transaction", recent=recent,
                     cash_id=cash_account.pk, cash_balance=balance.balance if balance else ZERO)


@mill_view("create")
def godown_transfer(request, company):
    return form_page(request, company, "mill/goods.html", K.GODOWN_TRANSFER, title="Godown transfer")


@mill_view("delete")
def open_stock(request, company):
    return form_page(request, company, "mill/goods.html", K.OPEN_STOCK, title="Opening stock", tabs="settings", tab="open_stock")


@mill_view("delete")
def open_balance(request, company):
    rows = Voucher.objects.filter(company=company, kind=K.OPEN_BALANCE, status="posted").select_related("party").order_by("-id")
    opening = queries.sys_account(company, SystemAccount.Role.OPENING)
    balance = AccountBalance.objects.filter(account=opening).first()
    return form_page(request, company, "mill/open_balance.html", K.OPEN_BALANCE, title="Opening balance", tabs="settings", tab="open_balance",
                     rows=Paginator(rows, 30).get_page(request.GET.get("page")), capital=-(balance.balance if balance else ZERO))


@mill_view()
def rate_fixing(request, company):
    rows = Voucher.objects.filter(company=company, rate_pending=True, status="posted").prefetch_related(
        "lines__product", "lines__godown").order_by("date", "id")
    return page(request, company, "mill/rate_fixing.html", title="Rate fixing", token=uuid.uuid4().hex,
                rows=Paginator(rows, 20).get_page(request.GET.get("page")),
                save_url=reverse("companies:mill_save", args=[company.slug, K.RATE_FIX]))


@mill_view("create")
@require_POST
def save(request, company, kind):
    if kind not in posting.RULES:
        return fail("Unknown entry type.", 404)
    try:
        d = json.loads(request.body)
        if not isinstance(d, dict):
            raise ValueError
    except ValueError:
        return fail("The form could not be read. Open it again.")
    try:
        data = read_entry(company, kind, d, request.mill)
        if d.get("id"):
            if not request.company_access.can_module(MODULE_KEY, "edit"):
                return fail("Your role cannot edit entries.", 403)
            old = find(Voucher, company, d["id"], "entry")
            if old.kind != kind:
                raise PostingError("This entry has another type.")
            if old.authorized_at and not request.company_access.can_module(MODULE_KEY, "delete"):
                return fail("This entry is authorized. Only an admin can change it.", 403)
            v = posting.edit(company, request.user, old.pk, int(d.get("revision") or 0), **data)
        else:
            v = posting.post(company, request.user, kind, str(d.get("token") or "")[:40], **data)
        if kind in (K.PURCHASE, K.SALE) and v.mode == "cash" and not v.party_id:
            CashParty.remember(company, data["party_name"], data["contact"], data["address"])
    except PostingError as error:
        return fail(str(error))
    except (TypeError, ValueError, InvalidOperation):
        return fail("Some value in the form is not correct.")
    return JsonResponse({
        "ok": True, "id": v.pk, "message": f"{vno(v)} {tr('saved.')}", "token": uuid.uuid4().hex,
        "url": reverse("companies:mill_entry", args=[company.slug, v.pk]),
        "print": reverse("companies:mill_print", args=[company.slug, v.pk])})


# ----------------------------------------------------------------- entries
@mill_view()
@require_GET
def entries(request, company):
    kind = request.GET.get("kind", "")
    context = _rows(request, company, [kind] if kind in K.values else [])
    if request.GET.get("part"):
        return page(request, company, "mill/_rows.html", part="all", **context)
    used = [K.PURCHASE, K.SALE, K.PRODUCTION, K.RECEIVE, K.PAYMENT, K.TRANSFER, K.GODOWN_TRANSFER, K.RATE_FIX, K.OPEN_STOCK, K.OPEN_BALANCE]
    return page(request, company, "mill/list.html", tabs="reports", tab="entries", title="All entries", text="Every entry, newest first",
                part="all", kinds=[(k.value, k.label) for k in used], kind=kind, **context)


@mill_view()
def entry(request, company, pk):
    v = get_object_or_404(Voucher.objects.select_related("party", "related", "other_account"), company=company, pk=pk)
    edit_urls = {K.PURCHASE: "mill_purchase_new", K.SALE: "mill_sale_new", K.PRODUCTION: "mill_production_new", K.RECEIVE: "mill_cash_new",
                 K.PAYMENT: "mill_cash_new", K.TRANSFER: "mill_cash_new", K.OPEN_STOCK: "mill_open_stock",
                 K.OPEN_BALANCE: "mill_open_balance", K.GODOWN_TRANSFER: "mill_godown_transfer"}
    open_day = posting.is_open(request.mill, v)
    edit_url = ""
    locked = bool(v.authorized_at) and not request.company_access.can_module(MODULE_KEY, "delete")
    if v.kind in edit_urls and open_day and v.status == "posted" and not locked:
        edit_url = reverse(f"companies:{edit_urls[v.kind]}", args=[company.slug]) + f"?edit={v.pk}&kind={v.kind}"
    lines = list(v.lines.select_related("product__unit", "godown"))
    same_unit = describe(lines, request.mill)
    memo = v.kind in (K.PURCHASE, K.SALE)
    totals = {"bags": sum(l.bags for l in lines), "kg": sum(l.kg for l in lines), "mon": sum(l.mon_qty for l in lines)}
    return page(request, company, "mill/entry.html", same_unit=same_unit, totals=totals, memo=memo,
                due=v.total - v.paid if memo else ZERO,
                contact=v.contact or (v.party.contact_1 if v.party_id else ""),
                address=v.address or (v.party.village_town if v.party_id else ""), title=v.get_kind_display(), v=v, lines=lines, locked=locked,
                inputs=[l for l in lines if l.side == "out"], outputs=[l for l in lines if l.side == "in"],
                ledger=v.ledger.select_related("account").order_by("id"), revisions=v.revisions.all(), open_day=open_day,
                edit_url=edit_url, followups=v.followups.all(), kg_in=sum(l.kg for l in lines if l.side == "in"),
                kg_out=sum(l.kg for l in lines if l.side == "out"))


@mill_view("edit")
@require_POST
def entry_cancel(request, company, pk):
    manager = request.company_access.can_module(MODULE_KEY, "delete")
    try:
        if find(Voucher, company, pk, "entry").authorized_at and not manager:
            raise PostingError("This entry is authorized. Only an admin can change it.")
        posting.cancel(company, request.user, find(Voucher, company, pk, "entry").pk, request.POST.get("reason", ""),
                       request.company_access.can_module(MODULE_KEY, "delete"))
    except PostingError as error:
        return fail(str(error))
    return JsonResponse({"ok": True, "message": tr("Entry cancelled."), "url": reverse("companies:mill_entry", args=[company.slug, pk])})


@mill_view()
def entry_print(request, company, pk):
    v = get_object_or_404(Voucher.objects.select_related("party", "other_account"), company=company, pk=pk)
    paper = request.GET.get("as") if request.GET.get("as") in ("memo", "short", "label", "challan", "gatepass") else "memo"
    lines = list(v.lines.select_related("product__unit", "godown"))
    same_unit = describe(lines, request.mill)
    return render(request, "mill/print.html", {
        "company": company, "mill": request.mill, "v": v, "lines": lines, "paper": paper,
        "bags": sum(l.bags for l in lines), "kg": sum(l.kg for l in lines), "same_unit": same_unit,
        "before": v.party_balance_after - (v.total - v.paid) * (1 if v.kind == K.SALE else -1)})


# ------------------------------------------------------- stock and accounts
@mill_view()
def stock(request, company):
    q, godown = request.GET.get("q", "").strip()[:80], request.GET.get("godown", "")
    if godown.isdigit():
        rows = StockPosition.objects.filter(company=company, godown_id=int(godown)).exclude(kg=0).select_related(
            "product__category", "product__mill_cost").order_by("product__category__name", "product__name")
    else:
        rows = StockCost.objects.filter(company=company).exclude(kg=0).select_related("product__category").order_by(
            "product__category__name", "product__name")
    if q:
        rows = rows.filter(Q(product__name__icontains=q) | Q(product__code__icontains=q))
    rows = Paginator(rows, 50).get_page(request.GET.get("page"))
    for r in rows:
        cost = r.product.mill_cost if godown.isdigit() else r
        r.rate = cost.value / cost.kg if cost.kg else ZERO
        r.mon, r.mon_rate = r.kg / request.mill.mon_kg, r.rate * request.mill.mon_kg
        r.worth = r.kg * r.rate if godown.isdigit() else r.value
        r.low = r.product.alert_quantity is not None and cost.kg < r.product.alert_quantity
    return page(request, company, "mill/stock.html", title="Stock", rows=rows, q=q, godown=godown,
                godowns=MasterGodown.objects.filter(company=company).order_by("number"),
                all_value=queries.total(StockCost.objects.filter(company=company), "value"),
                all_kg=queries.total(StockCost.objects.filter(company=company), "kg"))


def _running(rows, opening, page_no, size, plus, minus):
    """One page of a ledger with the correct balance on every row."""
    pages = Paginator(rows, size)
    current = pages.get_page(page_no)
    before = rows[:(current.number - 1) * size]
    balance = opening
    if current.number > 1:
        ids = list(before.values_list("pk", flat=True))
        done = rows.model.objects.filter(pk__in=ids).aggregate(p=Sum(plus), m=Sum(minus)) if minus else \
            rows.model.objects.filter(pk__in=ids).aggregate(p=Sum(plus))
        balance += (done["p"] or ZERO) - (done.get("m") or ZERO)
    current.brought = balance
    for r in current:
        balance += getattr(r, plus) - (getattr(r, minus) if minus else ZERO)
        r.balance = balance
    return current


@mill_view()
def product_ledger(request, company, pk):
    product = get_object_or_404(MasterProduct, company=company, pk=pk)
    start, end = period(request)
    base = StockEntry.objects.filter(company=company, product=product)
    prior = queries.StockDay.objects.filter(product=product, date__lt=start).aggregate(i=Sum("kg_in"), o=Sum("kg_out"))
    opening = (prior["i"] or ZERO) - (prior["o"] or ZERO)
    rows = base.filter(date__range=(start, end)).exclude(kg=0).select_related("voucher", "godown").order_by("date", "id")
    return page(request, company, "mill/product_ledger.html", title=product.name, product=product, start=start, end=end,
                opening=opening, rows=_running(rows, opening, request.GET.get("page"), 100, "kg", None))


@mill_view("delete")
def accounts(request, company):
    q, show = request.GET.get("q", "").strip()[:80], request.GET.get("show", "owe_us")
    rows = AccountBalance.objects.filter(company=company).select_related("account__subhead__main_head")
    if show == "owe_us":
        rows = rows.filter(balance__gt=0, account__subhead__main_head__name__in=["Customer", "Suppliers"]).order_by("-balance")
    elif show == "we_owe":
        rows = rows.filter(balance__lt=0, account__subhead__main_head__name__in=["Customer", "Suppliers"]).order_by("balance")
    else:
        rows = rows.exclude(balance=0).order_by("account__subhead__main_head__name", "account__name")
    if q:
        rows = rows.filter(Q(account__name__icontains=q) | Q(account__account_number__iexact=q) | Q(account__contact_1__startswith=q))
    return page(request, company, "mill/accounts.html", tabs="reports", tab="dues", title="Dues", q=q, show=show,
                sums=rows.order_by().aggregate(dr=Sum("balance", filter=Q(balance__gt=0)), cr=Sum("balance", filter=Q(balance__lt=0))),
                rows=Paginator(rows, 50).get_page(request.GET.get("page")))


@mill_view("delete")
def account_ledger(request, company, pk):
    account = get_object_or_404(AccountInformation.objects.select_related("subhead"), company=company, pk=pk)
    start, end = period(request)
    opening = queries.balance_before(account, start)
    is_cash = account.pk == queries.sys_account(company, SystemAccount.Role.CASH).pk
    rows = LedgerEntry.objects.filter(company=company, account=account, date__range=(start, end)).select_related("voucher").order_by("date", "id")
    sums = queries.AccountDay.objects.filter(account=account, date__range=(start, end)).aggregate(d=Sum("debit"), c=Sum("credit"))
    dr, cr = sums["d"] or ZERO, sums["c"] or ZERO
    return page(request, company, "mill/account_ledger.html", tabs="reports", tab="cash" if is_cash else "dues", is_cash=is_cash, title=account.name, account=account, start=start, end=end,
                opening=opening, dr=dr, cr=cr, closing=opening + dr - cr,
                rows=_running(rows, opening, request.GET.get("page"), 100, "debit", "credit"))


@mill_view("delete")
def cash_book(request, company):
    account = queries.sys_account(company, SystemAccount.Role.CASH)
    today = request.mill.business_date.isoformat()
    return redirect(reverse("companies:mill_account_ledger", args=[company.slug, account.pk]) + f"?from={today}&to={today}")


@mill_view("delete")
def report_profit(request, company):
    start, end = period(request)
    return page(request, company, "mill/report_profit.html", tabs="reports", tab="profit", title="Profit and loss", start=start, end=end,
                r=queries.profit_loss(company, start, end))


@mill_view("delete")
def report_balance(request, company):
    end = day(request.GET.get("to"), request.mill.business_date)
    return page(request, company, "mill/report_balance.html", tabs="reports", tab="balance", title="Balance sheet", end=end, r=queries.balance_sheet(company, end))


@mill_view("delete")
def report_daily(request, company):
    date = day(request.GET.get("date"), request.mill.business_date)
    return page(request, company, "mill/report_daily.html", tabs="reports", tab="daily", title="Reports", date=date,
                earlier=date - timedelta(days=1), later=date + timedelta(days=1), r=queries.daily_report(company, date))


@mill_view("delete")
def report_stock(request, company):
    start, end = period(request)
    rows = queries.stock_report(company, start, end)
    places = list(MasterGodown.objects.filter(company=company).order_by("number")[:12])
    grid = {}
    for p in StockPosition.objects.filter(company=company, godown__in=places).exclude(kg=0).select_related("product"):
        grid.setdefault(p.product.name, {})[p.godown_id] = p.kg
    return page(request, company, "mill/report_stock.html", tabs="reports", tab="stock", title="Stock report", start=start, end=end,
                rows=rows, value=sum((r["value"] for r in rows), ZERO), places=places,
                grid=[(name, [kg.get(g.pk) for g in places], sum(kg.values())) for name, kg in sorted(grid.items())])


@mill_view("delete")
def report_production(request, company):
    start, end = period(request)
    slips = Paginator(Voucher.objects.filter(company=company, kind=K.PRODUCTION, status="posted", date__range=(start, end)).prefetch_related(
        "lines__product__category").order_by("-date", "-id"), 50).get_page(request.GET.get("page"))
    for v in slips:
        queries.add_yield(v)
    return page(request, company, "mill/report_production.html", tabs="reports", tab="production", title="Production report",
                start=start, end=end, rows=slips, r=queries.production_report(company, start, end), ratio=_ratio(company, start, end))


@mill_view("delete")
def report_changes(request, company):
    """Who changed or cancelled what, and what it was before."""
    start, end = period(request)
    rows = VoucherRevision.objects.filter(voucher__company=company, created_at__gte=timezone.make_aware(datetime.combine(start, time.min)),
                                          created_at__lt=timezone.make_aware(datetime.combine(end + timedelta(days=1), time.min))).select_related("voucher")
    return page(request, company, "mill/report_changes.html", tabs="reports", tab="changes", title="Changed entries",
                start=start, end=end, rows=Paginator(rows, 50).get_page(request.GET.get("page")))


NOTES = (1000, 500, 200, 100, 50, 20, 10, 5, 2, 1)


@mill_view("delete")
@require_http_methods(["GET", "POST"])
def day_end(request, company):
    today = request.mill.business_date
    cash = queries.sys_account(company, SystemAccount.Role.CASH)
    opening = queries.balance_before(cash, today)
    debit, credit = queries.cash_moved(cash, today)
    closing = opening + debit - credit
    error, counts = "", {}
    if request.method == "POST":
        try:
            if request.POST.get("closing") != today.isoformat():
                raise PostingError("Another user already closed this day.")
            for note in NOTES:
                text = request.POST.get(f"n{note}", "").strip() or "0"
                if not text.isdigit() or len(text) > 9:
                    raise PostingError("Note and coin numbers must be whole numbers.")
                counts[note] = int(text)
            counted = sum(n * q for n, q in counts.items())
            if closing < 0:
                raise PostingError("Cash in hand is below zero. Enter the missing cash receive or opening balance first.")
            if counted != int(closing):   # paisa has no coin
                raise PostingError(f"Counted cash is {counted:,}, the books say {int(closing):,}. They must be the same.")
            next_date = day(request.POST.get("next"), today)
            with transaction.atomic():
                posting.close_day(company, request.user, next_date)
                DayClose.objects.create(company=company, date=today, next_date=next_date, opening=opening, debit=debit,
                                        credit=credit, closing=closing, notes={str(k): q for k, q in counts.items() if q},
                                        username=request.user.get_username())
            return redirect(reverse("companies:mill_day_end", args=[company.slug]) + "?done=1")
        except PostingError as problem:
            error = tr_message(problem)
    return page(request, company, "mill/day_end.html", title="Day End", error=error, done=request.GET.get("done"),
                next_date=today + timedelta(days=1), opening=opening, debit=debit, credit=credit, closing=closing,
                notes=[(n, counts.get(n) or "") for n in NOTES], problems=posting.verify(company),
                pending=Voucher.objects.filter(company=company, rate_pending=True, status="posted").count(),
                history=DayClose.objects.filter(company=company)[:15])


AUTH = {"cash": [K.RECEIVE, K.PAYMENT, K.TRANSFER],
        "inventory": [K.PURCHASE, K.SALE, K.PRODUCTION, K.GODOWN_TRANSFER, K.RATE_FIX]}


@mill_view("delete")
@require_http_methods(["GET", "POST"])
def authorization(request, company, what):
    if what not in AUTH:
        raise Http404
    kinds = AUTH[what]
    data = request.POST if request.method == "POST" else request.GET
    start = day(data.get("from"), request.mill.business_date)
    end = day(data.get("to"), request.mill.business_date)
    kind = data.get("type") if data.get("type") in kinds else ""
    rows = Voucher.objects.filter(company=company, status="posted", kind__in=[kind] if kind else kinds, date__range=(start, end))
    if request.method == "POST":
        ids = [int(i) for i in request.POST.getlist("id") if i.isdigit()][:500]
        n = rows.filter(pk__in=ids, authorized_at__isnull=True).update(
            authorized_at=timezone.now(), authorized_by_username=request.user.get_username())
        return redirect(request.path + f"?from={start}&to={end}&type={kind}&done={n}")
    waiting = rows.filter(authorized_at__isnull=True)
    return page(request, company, "mill/authorization.html", what=what, start=start, end=end, kind=kind,
                title="Cash Authorization" if what == "cash" else "Inventory Authorization",
                kinds=[(k.value, k.label) for k in kinds], rows=waiting.order_by("date", "id")[:500], waiting=waiting.count(),
                done=request.GET.get("done"))


@mill_view("delete")
@require_http_methods(["GET", "POST"])
def rates(request, company, kind):
    if kind not in ("sale", "purchase"):
        raise Http404
    products = MasterProduct.objects.filter(company=company, is_active=True).exclude(category__name__startswith="__")
    if request.method == "POST":
        try:
            product = find(MasterProduct, company, request.POST.get("product"), "product")
            bag, unit = number(request.POST.get("bag_rate")) or ZERO, number(request.POST.get("unit_rate")) or ZERO
            if bag < 0 or unit < 0:
                raise PostingError("A rate cannot be below zero.")
            ProductRate.objects.update_or_create(product=product, kind=kind, defaults={
                "company": company, "bag_rate": bag, "unit_rate": unit, "updated_by_username": request.user.get_username()})
        except PostingError as error:
            return redirect(request.path + "?error=" + urlencode({"e": str(error)})[2:])
        return redirect(request.get_full_path())
    term = request.GET.get("suggest", "").strip()[:80]
    if term:
        found = products.filter(Q(name__icontains=term) | Q(code__icontains=term)).order_by("name")
        return JsonResponse({"names": list(dict.fromkeys(found.values_list("name", flat=True)[:8]))})
    q = request.GET.get("q", "").strip()[:80]
    if q:
        products = products.filter(Q(name__icontains=q) | Q(code__icontains=q))
    rows = Paginator(products.select_related("category").order_by("category__name", "name", "pk"), 30).get_page(request.GET.get("page"))
    prices = {r.product_id: r for r in ProductRate.objects.filter(company=company, kind=kind, product__in=list(rows))}
    for p in rows:
        p.price = prices.get(p.pk)
    return page(request, company, "mill/rates.html", rows=rows, q=q, kind=kind, error=request.GET.get("error"),
                title="Sales Rate Information" if kind == "sale" else "Purchase Rate Information")


@mill_view("delete")
def statement(request, company):
    """Pick an account and dates, then read its ledger."""
    pick = request.GET.get("account", "")
    if pick.isdigit() and AccountInformation.objects.filter(company=company, pk=pick).exists():
        q = urlencode({k: request.GET[k] for k in ("from", "to") if request.GET.get(k)})
        return redirect(reverse("companies:mill_account_ledger", args=[company.slug, int(pick)]) + "?" + q)
    start, end = period(request)
    return page(request, company, "mill/statement.html", title="Account statement", start=start, end=end,
                accounts=AccountInformation.objects.filter(company=company, is_active=True).order_by("name")[:3000])


@mill_view("delete")
def final_account(request, company):
    """Receive / account name / payment for a period, with cash before and after."""
    start, end = period(request)
    cash = queries.sys_account(company, SystemAccount.Role.CASH)
    rows = {}
    entries = Voucher.objects.filter(company=company, status="posted", date__range=(start, end), ledger__account=cash)
    for r in LedgerEntry.objects.filter(company=company, account=cash, voucher__in=entries.values("pk")).values(
            "voucher", "voucher__party_name", "voucher__kind").annotate(d=Sum("debit"), c=Sum("credit")).order_by():
        net = r["d"] - r["c"]
        if not net or r["voucher__kind"] == K.OPEN_BALANCE:
            continue
        name = r["voucher__party_name"] or tr(K(r["voucher__kind"]).label)
        row = rows.setdefault(name, [ZERO, name, ZERO])
        row[0 if net > 0 else 2] += abs(net)
    lines = sorted(rows.values(), key=lambda x: x[1])
    got, gave = sum((x[0] for x in lines), ZERO), sum((x[2] for x in lines), ZERO)
    closing = queries.balance_before(cash, end + timedelta(days=1))
    return page(request, company, "mill/final_account.html", title="Final account", start=start, end=end, lines=lines,
                got=got, gave=gave, opening=closing - got + gave, closing=closing)


@mill_view("delete")
def product_profit(request, company):
    start, end = period(request)
    rows = list(VoucherLine.objects.filter(voucher__company=company, voucher__kind=K.SALE, voucher__status="posted",
                                           voucher__date__range=(start, end)).values(name=F("product__name")).annotate(
        kg_=Sum("kg"), sold=Sum("amount"), cost_=Sum("cost")).order_by("name"))
    for r in rows:
        r["profit"] = r["sold"] - r["cost_"]
    total = {k: sum((r[k] for r in rows), ZERO) for k in ("sold", "cost_", "profit")}
    return page(request, company, "mill/product_profit.html", title="Product profit", start=start, end=end, rows=rows, total=total)


@mill_view("delete")
def serial_profit(request, company):
    """Per production: value of what came out (at the sales rate) minus cost of what went in."""
    start, end = period(request)
    slips = list(Voucher.objects.filter(company=company, kind=K.PRODUCTION, status="posted", date__range=(start, end)
                                        ).prefetch_related("lines__product").order_by("date", "id")[:2000])
    prices = {r.product_id: r for r in ProductRate.objects.filter(company=company, kind="sale")}
    running, rows = ZERO, []
    for v in slips:
        cost = worth = ZERO
        missing = []
        for line in v.lines.all():
            if line.side == "out":
                cost += line.cost
                continue
            price = prices.get(line.product_id)
            if price and price.unit_rate:
                worth += (line.kg * price.unit_rate).quantize(Decimal("0.01"))
            elif price and price.bag_rate and line.bags:
                worth += (line.bags * price.bag_rate).quantize(Decimal("0.01"))
            else:
                missing.append(line.product.name)
        profit = None if missing else worth - cost - v.extra_cost
        running += profit or ZERO
        rows.append({"v": v, "cost": cost + v.extra_cost, "worth": worth, "profit": profit, "balance": running, "missing": missing})
    return page(request, company, "mill/serial_profit.html", title="Serial wise production profit", start=start, end=end,
                rows=rows, total=running)


# ------------------------------------------------------------------ lookup
@mill_view("create")
@require_POST
def cash_party_add(request, company):
    name = request.POST.get("name", "").strip()[:200]
    row = CashParty.remember(company, name, request.POST.get("phone", "").strip()[:60], request.POST.get("address", "").strip()[:255])
    if row is None:
        return fail("Write the name.")
    return JsonResponse({"ok": True, "id": "", "text": row.name, "contact": row.contact, "address": row.address,
                         "message": f"{row.name} {tr('saved.')}"})


@mill_view()
@require_GET
def lookup(request, company, what):
    q = request.GET.get("q", "").strip()[:80]
    if what == "product":
        rows = MasterProduct.objects.filter(company=company, is_active=True).exclude(
            category__name__startswith="__").select_related("category", "mill_cost", "unit")
        if q:
            rows = rows.filter(Q(name__icontains=q) | Q(code__istartswith=q))
        one = request.GET.get("id", "")
        if one.isdigit():
            rows = rows.filter(pk=one)
        elif request.GET.get("stock"):
            rows = rows.filter(mill_cost__kg__gt=0)
        items = []
        kind = "purchase" if request.GET.get("rate") == "purchase" else "sale"
        found = list(rows.order_by("name")[:25])
        prices = {r.product_id: r for r in ProductRate.objects.filter(company=company, kind=kind, product__in=found)}
        places = {}
        for row in StockPosition.objects.filter(company=company, product__in=found):
            places.setdefault(row.product_id, {})[row.godown_id] = f"{row.kg:f}"
        for p in found:
            price = prices.get(p.pk)
            cost = getattr(p, "mill_cost", None)
            kg = cost.kg if cost else ZERO
            items.append({"id": p.pk, "uom": p.unit.name if p.unit_id else "kg", "text": p.name, "sub": f"{tr(p.category.name)} · {tr('stock')} {kg:,.0f} {tr(unit_of(p))}", "bag_kg": f"{p.bag_size:f}" if p.bag_size else "",
                          "kg": f"{kg:f}", "places": places.get(p.pk, {}), "rate_kg": f"{cost.value / cost.kg:.6f}" if cost and cost.kg else "0",
                          "bag_rate": f"{price.bag_rate:f}" if price and price.bag_rate else "",
                          "unit_rate": f"{price.unit_rate:f}" if price and price.unit_rate else ""})
        return JsonResponse({"items": items})
    if what == "account":
        pk = request.GET.get("id", "")
        a = get_object_or_404(AccountInformation.objects.select_related("subhead__main_head", "mill_balance"),
                              company=company, pk=pk if pk.isdigit() else 0)
        balance = getattr(a, "mill_balance", None)
        address = ", ".join(x for x in (a.village_town, a.post_office, a.upazila, a.police_station) if x)
        rows = [("Account no.", a.account_number), ("Manual account no.", a.manual_account_number),
                ("Main head", tr(a.subhead.main_head.name)), ("Sub head", tr(a.subhead.name)),
                ("Father / proprietor", a.father_or_proprietor), ("Contact no.", " / ".join(x for x in (a.contact_1, a.contact_2) if x)),
                ("Address", address), ("Opening balance", f"{a.opening_balance:,.2f}")]
        return JsonResponse({"name": a.name, "rows": [[tr(k), x or "-"] for k, x in rows],
                             "balance": f"{balance.balance:f}" if balance else "0",
                             "photo": reverse("companies:accounting_photo", args=[company.slug, a.pk]) if a.photo else ""})
    if request.GET.get("cash"):
        rows = CashParty.objects.filter(company=company)
        if q:
            rows = rows.filter(Q(name__icontains=q) | Q(contact__startswith=q))
        return JsonResponse({"items": [{"id": "", "text": r.name, "contact": r.contact, "address": r.address,
                                        "sub": " · ".join(x for x in (r.contact, r.address) if x)} for r in rows.order_by("name")[:25]]})
    rows = AccountInformation.objects.filter(company=company, is_active=True).select_related("subhead", "mill_balance")
    if q:
        rows = rows.filter(Q(name__icontains=q) | Q(account_number__istartswith=q) | Q(contact_1__startswith=q))
    group = request.GET.get("group")
    if group == "trade":
        rows = rows.filter(subhead__main_head__name__in=["Customer", "Suppliers"])
    elif group == "money":
        rows = rows.filter(subhead__main_head__name__in=["Bank Deposits", "Bank Loans", "Cash and Stock"])
    system = SystemAccount.objects.filter(company=company)
    if group != "memo" and not request.GET.get("nocash"):   # a memo never posts to an automatic account
        system = system.exclude(role=SystemAccount.Role.CASH)
    system = system.values("account")
    items = []
    for a in rows.exclude(pk__in=system).order_by("name")[:25]:
        balance = getattr(a, "mill_balance", None)
        items.append({"id": a.pk, "text": a.name, "sub": " · ".join(x for x in (tr(a.subhead.name), a.village_town, a.contact_1) if x),
                      "balance": f"{balance.balance:f}" if balance else "0",
                      "contact": a.contact_1, "address": a.village_town})
    return JsonResponse({"items": items})
