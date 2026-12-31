"""Printable reports, all made from the posted books. Each report returns plain tables:
{"tables": [{"head": [...], "num": [...], "rows": [...], "title": ""}], "meta": [...], "wide": bool}"""
from collections import OrderedDict
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db.models import F, Max, Sum
from django.utils import timezone

from companies.models import MasterCategory, MasterGodown, MasterProduct
from erp_accounting.models import AccountInformation, AccountSubHead

from . import queries
from .models import (AccountDay, LedgerEntry, StockDay, StockEntry, SystemAccount, Voucher, VoucherLine)
from .templatetags.mill_format import group, vno
from .words import tr

ZERO = Decimal("0")
K = Voucher.Kind
LIMIT = 5000

# (group, [(key, title, filters)])
MENU = (
    ("Transaction Reports", (
        ("account-statement", "Account Statement / Ledger", ("account", "view", "from", "to")),
        ("balance", "Debtors / Creditors Balance", ("subhead", "to")))),
    ("Inventory Reports", (
        ("stock", "Stock Report", ("view_stock", "category", "from", "to")),
        ("godown-stock", "Godown wise Stock", ("godown", "to")),
        ("product-ledger", "Product Ledger", ("product", "from", "to")),
        ("production", "Production Summary", ("from", "to")),
        ("bag-ledger", "Bag Ledger", ("account", "bag", "from", "to")),
        ("inventory", "Inventory Details", ("view_inventory", "mode", "category", "product", "account", "from", "to")))),
    ("Management Reports", (
        ("cash-book", "Cash Book / Journal", ("view_cash", "from", "to")),
        ("balance-sheet", "Balance Sheet", ("view_sheet", "to")),
        ("profit-loss", "Profit / Loss", ("from", "to")),
        ("final-account", "Final Account", ("from", "to")),
        ("product-profit", "Product Profit", ("category", "product", "from", "to")),
        ("interest", "Interest Calculation", ("account", "rate", "from", "to")),
        ("delete-history", "Delete History", ("view_delete", "from", "to")))),
)
NEEDS = {"account-statement": ("account", "Select account"), "interest": ("account", "Select account"),
         "product-ledger": ("product", "Select product")}
BY_KEY = {key: (title, filters) for _, items in MENU for key, title, filters in items}
VIEWS = {
    "view": (("details", "Details"), ("summary", "Summary")),
    "view_stock": (("details", "Stock Report Details"), ("all", "Stock Report"), ("item", "Stock Report (Item)")),
    "view_inventory": (("details", "Details"), ("summary", "Summary"), ("purchase", "Purchase Ledger")),
    "view_cash": (("scroll", "Cash Scroll"), ("journal", "Journal")),
    "view_sheet": (("summary", "Balance Sheet"), ("parties", "Customer & Supplier")),
    "view_delete": (("cash", "Cash Transaction"), ("inventory", "Purchase / Sales")),
    "mode": (("", "All"), ("purchase", "Purchase"), ("sale", "Sales")),
}


# ------------------------------------------------------------------ small helpers
def m(v):
    return group(v)


def q(v):
    """Quantity: no useless zeros."""
    text = group(v, 3).rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def div(a, b):
    return a / b if b else ZERO


def dmy(d):
    return d.strftime("%d/%m/%Y")


def table(head, num=(), rows=None, title=""):
    return {"title": title, "head": [tr(h) if h else "" for h in head], "num": set(num), "rows": rows if rows is not None else []}


def row(cells, cls=""):
    return {"cells": cells, "cls": cls}


def is_bag_unit(p):
    return bool(p.unit_id) and p.unit.name.strip().lower() in ("bag", "bags", "বস্তা", "ব্যাগ")


def bag_size(p):
    return p.units_per_bag if p.units_per_bag and p.units_per_bag > 1 else (p.bag_size or ZERO)


def weigh(p, stored):
    """(bags, quantity) of a stored stock figure. Bag-unit products are stored as a number of bags."""
    size = bag_size(p)
    if is_bag_unit(p):
        return stored, stored * size if size else stored
    return div(stored, size) if size else ZERO, stored


def products(company, f):
    qs = MasterProduct.objects.filter(company=company).select_related("unit", "category")
    if f["category"]:
        qs = qs.filter(category_id=f["category"])
    if f["product"]:
        qs = qs.filter(pk=f["product"])
    return {p.pk: p for p in qs}


def sys_ids(company):
    return set(SystemAccount.objects.filter(company=company).values_list("account_id", flat=True))


def get_account(company, f):
    return AccountInformation.objects.filter(company=company, pk=f["account"] or 0).first()


def address(a):
    return ", ".join(x for x in (a.village_town, a.post_office, a.upazila) if x)


def account_meta(a):
    return [("Account No", a.account_number), ("Account Name", a.name), ("Proprietor", a.father_or_proprietor),
            ("Contact", a.contact_1), ("Address", address(a))]


def named(a, name=""):
    """Account name with its proprietor beside it."""
    name = name or (a.name if a else "")
    return f"{name} ({a.father_or_proprietor})" if a and a.father_or_proprietor else name


def party_of(v):
    return named(v.party, v.party_name)


def voucher_text(v, lines=True):
    text = tr(K(v.kind).label)
    if lines:
        names = ", ".join(dict.fromkeys(l.product.name for l in v.lines.all()))
        text = f"{text} - {names}" if names else text
    extra = " · ".join(x for x in (v.vehicle_no, v.comment) if x)
    return f"{text} ({extra})" if extra else text


def net_entries(company, start, end, **filters):
    """{(date, voucher id): debit - credit}: an edited or cancelled entry counts as it stands now."""
    out = OrderedDict()
    for r in LedgerEntry.objects.filter(company=company, date__range=(start, end), **filters).values("date", "voucher").annotate(
            n=Sum(F("debit") - F("credit"))).order_by("date", "voucher")[:LIMIT]:
        if r["n"]:
            out[r["date"], r["voucher"]] = r["n"]
    return out


def vouchers(ids):
    return {v.pk: v for v in Voucher.objects.filter(pk__in=ids).select_related("party", "other_account").prefetch_related(
        "lines__product__unit")}


def mon_of(company):
    s = getattr(company, "mill_settings", None)
    return s.mon_kg if s else Decimal("40")


def line_figures(l, mon):
    """Columns of one memo line: bag qty, bag rate, mon qty, mon rate, unit qty, unit rate."""
    bags, weight = weigh(l.product, l.kg) if is_bag_unit(l.product) else (l.bags, l.kg)
    if is_bag_unit(l.product) and l.bag_kg:
        weight = bags * l.bag_kg
    by_mon = bool(l.mon_rate)
    return (ZERO if by_mon else bags, l.bag_rate, div(weight, mon) if by_mon else ZERO, l.mon_rate, weight, div(l.amount, weight))


def cells6(values):
    bags, bag_rate, mon_qty, mon_rate, weight, rate = values
    return [q(bags) if bags else "-", m(bag_rate) if bag_rate else "-", q(mon_qty) if mon_qty else "-",
            m(mon_rate) if mon_rate else "-", q(weight), m(rate)]


# ------------------------------------------------------------------ transaction reports
def account_statement(company, f):
    a = get_account(company, f)
    if a is None:
        return {"tables": [], "ask": "Choose an account and press Show."}
    start, end = f["from"], f["to"]
    balance = queries.balance_before(a, start)
    found = net_entries(company, start, end, account=a)
    book = vouchers([v for _, v in found])
    mon = mon_of(company)
    details = f["view"] == "details"
    if details:
        t = table(["Date", "Memo No", "Description", "Bag Qty", "Bag Rate", "Mon Qty", "Mon Rate", "Unit Qty", "Unit Rate", "Cost",
                   "Receive", "Payment", "Balance"], range(3, 13))
        t["rows"].append(row(["", "", tr("Previous Balance")] + [""] * 9 + [m(balance)], "sub"))
    else:
        t = table(["Date", "Description", "Memo No", "Credit", "Debit", "Balance", "User Name"], (3, 4, 5))
        t["rows"].append(row(["", tr("Previous Balance"), "", "", "", m(balance), ""], "sub"))
    credit = debit = ZERO
    for (date, vid), net in found.items():
        v = book[vid]
        balance += net
        dr, cr = max(net, ZERO), max(-net, ZERO)
        debit, credit = debit + dr, credit + cr
        memo = vno(v) + (f" / {v.manual_memo}" if v.manual_memo else "")
        if details:
            t["rows"].append(row([dmy(date), memo, voucher_text(v, False)] + [""] * 7 + [m(cr), m(dr), m(balance)]))
            for l in v.lines.all():
                t["rows"].append(row(["", "", l.product.name] + cells6(line_figures(l, mon)) + [m(l.amount), "", "", ""], "line"))
        else:
            t["rows"].append(row([dmy(date), voucher_text(v), memo, m(cr), m(dr), m(balance), v.created_by_username]))
    if details:
        t["rows"].append(row(["", "", tr("Total")] + [""] * 7 + [m(credit), m(debit), m(balance)], "total"))
    else:
        t["rows"].append(row(["", tr("Total"), "", m(credit), m(debit), m(balance), ""], "total"))
    return {"tables": [t], "meta": account_meta(a), "wide": details}


def party_balances(company, date, subhead=""):
    skip = sys_ids(company)
    days = AccountDay.objects.filter(company=company, date__lte=date).values("account").annotate(
        n=Sum(F("debit") - F("credit"))).order_by()
    nets = {r["account"]: r["n"] for r in days if r["n"] and r["account"] not in skip}
    qs = AccountInformation.objects.filter(company=company, pk__in=list(nets)).select_related("subhead__main_head").order_by("name")
    if subhead:
        qs = qs.filter(subhead_id=subhead)
    return [(a, nets[a.pk]) for a in qs]


def balance(company, f):
    rows = party_balances(company, f["to"], f["subhead"])
    last = {r["account"]: r["d"] for r in AccountDay.objects.filter(company=company, date__lte=f["to"], account__in=[a.pk for a, _ in rows])
            .values("account").annotate(d=Max("date")).order_by()}
    t = table(["SL", "Account No", "Account Name", "Proprietor", "Address", "Contact", "Last Tran Dt.", "Current Balance"], (7,))
    for i, (a, net) in enumerate(rows, 1):
        t["rows"].append(row([i, a.account_number, a.name, a.father_or_proprietor, address(a), a.contact_1, dmy(last[a.pk]) if a.pk in last else "", m(net)]))
    t["rows"].append(row(["", "", tr("Total"), "", "", "", "", m(sum((n for _, n in rows), ZERO))], "total"))
    return {"tables": [t]}


# ------------------------------------------------------------------ inventory reports
def stock(company, f):
    return {"details": stock_details, "item": stock_item}.get(f["view_stock"], stock_all)(company, f)


def stock_all(company, f):
    items, mon = products(company, f), mon_of(company)
    sums = StockDay.objects.filter(company=company, date__lte=f["to"], product__in=list(items)).values("product").annotate(
        i=Sum("kg_in"), o=Sum("kg_out"), vi=Sum("value_in"), vo=Sum("value_out")).order_by()
    t = table(["SL", "Product", "Bag Qty", "Bag Rate", "Mon Qty", "Mon Rate", "Quantity", "Unit Rate", "Value"], range(2, 9))
    total = [ZERO] * 4
    found = sorted(sums, key=lambda r: (items[r["product"]].category.name, items[r["product"]].name))
    for r in found:
        p, stored, value = items[r["product"]], r["i"] - r["o"], r["vi"] - r["vo"]
        if not stored and not value:
            continue
        bags, weight = weigh(p, stored)
        mons = div(weight, mon)
        total = [a + b for a, b in zip(total, (bags, mons, weight, value))]
        t["rows"].append(row([len(t["rows"]) + 1, p.name, q(bags) if bags else "-", m(div(value, bags)) if bags else "-", q(mons), m(div(value, mons)),
                              q(weight), m(div(value, weight)), m(value)]))
    t["rows"].append(row(["", tr("Total"), q(total[0]), "", q(total[1]), "", q(total[2]), "", m(total[3])], "total"))
    return {"tables": [t]}


IN_COLS = ((K.PURCHASE, "Purchase"), (K.SALE_RETURN, "Sale Return"), (K.PRODUCTION, "Production In"))
OUT_COLS = ((K.SALE, "Sales"), (K.PURCHASE_RETURN, "Purchase Return"), (K.PRODUCTION, "Production Used"))


def movements(company, f, items):
    """{product: [previous, purchase, sale return, made, other in, sales, purchase return, used]} in stored units."""
    out = {pk: [ZERO] * 8 for pk in items}
    for r in StockDay.objects.filter(company=company, date__lt=f["from"], product__in=list(items)).values("product").annotate(
            i=Sum("kg_in"), o=Sum("kg_out")).order_by():
        out[r["product"]][0] = r["i"] - r["o"]
    # Net per entry, so a changed or cancelled entry counts only as it stands now.
    for r in StockEntry.objects.filter(company=company, date__range=(f["from"], f["to"]), product__in=list(items)).values(
            "product", "voucher", "voucher__kind").annotate(n=Sum("kg")).order_by():
        n, kind, got = r["n"], r["voucher__kind"], out[r["product"]]
        if not n:
            continue
        if n > 0:
            got[{K.PURCHASE: 1, K.SALE_RETURN: 2, K.PRODUCTION: 3}.get(kind, 4)] += n
        elif kind in (K.SALE, K.PURCHASE_RETURN, K.PRODUCTION):
            got[{K.SALE: 5, K.PURCHASE_RETURN: 6, K.PRODUCTION: 7}[kind]] -= n
        else:
            got[4] += n   # transfer / adjustment out
    return {pk: v for pk, v in out.items() if any(v)}


def closing_of(v):
    return v[0] + v[1] + v[2] + v[3] + v[4] - v[5] - v[6] - v[7]


STOCK_HEAD = ["Previous Stock", "Purchase", "Sale Return", "Production In", "Other", "Sales", "Purchase Return", "Production Used", "Closing Stock"]


def stock_details(company, f):
    items = products(company, f)
    got = movements(company, f, items)
    t = table(["SL", "Product", "Unit", *STOCK_HEAD], range(3, 12))
    for i, pk in enumerate(sorted(got, key=lambda k: (items[k].category.name, items[k].name)), 1):
        p = items[pk]
        t["rows"].append(row([i, p.name, p.unit.name if p.unit_id else "Kg", *[q(x) for x in got[pk]], q(closing_of(got[pk]))]))
    return {"tables": [t], "wide": True}


def stock_item(company, f):
    items = products(company, f)
    groups = OrderedDict()
    for pk, v in sorted(movements(company, f, items).items(), key=lambda x: items[x[0]].category.name):
        p = items[pk]
        key = (p.category.name, p.unit.name if p.unit_id else "Kg")
        groups[key] = [a + b for a, b in zip(groups.get(key, [ZERO] * 8), v)]
    t = table(["SL", "Item Name", "Unit", *STOCK_HEAD], range(3, 12))
    for i, ((name, unit), v) in enumerate(groups.items(), 1):
        t["rows"].append(row([i, name, unit, *[q(x) for x in v], q(closing_of(v))]))
    return {"tables": [t], "wide": True}


def godown_stock(company, f):
    items, mon = products(company, f), mon_of(company)
    qs = StockEntry.objects.filter(company=company, date__lte=f["to"])
    if f["godown"]:
        qs = qs.filter(godown_id=f["godown"])
    t = table(["SL", "Godown", "Product", "Bag Qty", "Mon Qty", "Quantity"], (3, 4, 5))
    for r in qs.values("godown", "product", name=F("godown__name"), pname=F("product__name")).annotate(n=Sum("kg")).order_by("name", "pname"):
        if not r["n"] or r["product"] not in items:
            continue
        bags, weight = weigh(items[r["product"]], r["n"])
        t["rows"].append(row([len(t["rows"]) + 1, r["name"], r["pname"], q(bags) if bags else "-", q(div(weight, mon)), q(weight)]))
    return {"tables": [t]}


def product_ledger(company, f):
    items = products(company, {**f, "category": ""})
    if not f["product"] or not items:
        return {"tables": [], "ask": "Choose a product and press Show."}
    p = next(iter(items.values()))
    first = StockDay.objects.filter(company=company, product=p, date__lt=f["from"]).aggregate(i=Sum("kg_in"), o=Sum("kg_out"))
    stored = (first["i"] or ZERO) - (first["o"] or ZERO)
    rows = [r for r in StockEntry.objects.filter(company=company, product=p, date__range=(f["from"], f["to"])).values(
        "date", "voucher").annotate(n=Sum("kg")).order_by("date", "voucher")[:LIMIT] if r["n"]]
    book = vouchers([r["voucher"] for r in rows])
    t = table(["Date", "Memo No", "Description", "Account", "In", "Out", "Balance"], (4, 5, 6))
    t["rows"].append(row(["", "", tr("Previous Balance"), "", "", "", q(stored)], "sub"))
    got = gave = ZERO
    for r in rows:
        v, n = book[r["voucher"]], r["n"]
        stored += n
        got, gave = got + max(n, ZERO), gave + max(-n, ZERO)
        t["rows"].append(row([dmy(r["date"]), vno(v), voucher_text(v, False), party_of(v),
                              q(n) if n > 0 else "", q(-n) if n < 0 else "", q(stored)]))
    t["rows"].append(row(["", "", tr("Total"), "", q(got), q(gave), q(stored)], "total"))
    return {"tables": [t], "meta": [("Product", p.name), ("Unit", p.unit.name if p.unit_id else "Kg")]}


def production(company, f):
    slips = Voucher.objects.filter(company=company, kind=K.PRODUCTION, status="posted", date__range=(f["from"], f["to"])).prefetch_related(
        "lines__product__unit", "lines__product__category").order_by("date", "id")[:2000]
    t = table(["Date", "Production No", "Dryer No", "Input Kg", "Input Amount", "Output Kg", "Output Amount", "Ratio %", "Profit/Loss"], range(3, 9))
    by_product, total = OrderedDict(), [ZERO] * 5
    for v in slips:
        put = made = cost = worth = ZERO
        for l in v.lines.all():
            weight = queries.real_kg(l)
            if l.side == "out":
                put, cost = put + weight, cost + l.cost
            else:
                made, worth = made + weight, worth + l.amount
                got = by_product.setdefault(l.product.name, [ZERO, ZERO])
                got[0], got[1] = got[0] + weight, got[1] + l.amount
        profit = worth - cost - v.extra_cost
        total = [a + b for a, b in zip(total, (put, cost, made, worth, profit))]
        t["rows"].append(row([dmy(v.date), vno(v), v.dryer_no, q(put), m(cost), q(made), m(worth), f"{div(made * 100, put):.2f}%", m(profit)]))
    put, cost, made, worth, profit = total
    t["rows"].append(row([tr("Total"), "", "", q(put), m(cost), q(made), m(worth), f"{div(made * 100, put):.2f}%", m(profit)], "total"))
    s = table(["SL", "Product", "Quantity", "Amount", "Ratio %"], (2, 3, 4), title=tr("Output by product"))
    for i, (name, (weight, amount)) in enumerate(by_product.items(), 1):
        s["rows"].append(row([i, name, q(weight), m(amount), f"{div(weight * 100, put):.2f}%"]))
    return {"tables": [t, s], "wide": True}


def bag_ledger(company, f):
    a = get_account(company, f)
    lines = VoucherLine.objects.filter(voucher__company=company, voucher__status="posted", product__category__is_bag=True,
                                       voucher__kind__in=[K.PURCHASE, K.SALE, K.PURCHASE_RETURN, K.SALE_RETURN])
    if a:
        lines = lines.filter(voucher__party=a)
    bag = MasterProduct.objects.filter(company=company, category__is_bag=True, pk=f["bag"] or 0).first()
    if bag:
        lines = lines.filter(product=bag)
    came = lambda kind: kind in (K.PURCHASE, K.SALE_RETURN)
    previous = [ZERO, ZERO]
    for r in lines.filter(voucher__date__lt=f["from"]).values("voucher__kind").annotate(n=Sum("kg")).order_by():
        previous[0 if came(r["voucher__kind"]) else 1] += r["n"]
    t = table(["Date", "Description", "Vehicle No", "Memo No", "Manual No", "Receive", "Payment", "Balance"], (5, 6, 7))
    got, gave = previous
    t["rows"].append(row(["", tr("Previous Balance"), "", "", "", q(got), q(gave), q(gave - got)], "sub"))
    for l in lines.filter(voucher__date__range=(f["from"], f["to"])).select_related("voucher__party", "product").order_by("voucher__date", "voucher", "id")[:LIMIT]:
        v = l.voucher
        in_, out = (l.kg, ZERO) if came(v.kind) else (ZERO, l.kg)
        got, gave = got + in_, gave + out
        name = l.product.name if a else f"{l.product.name} - {party_of(v)}"
        t["rows"].append(row([dmy(v.date), name, v.vehicle_no, vno(v), v.manual_memo, q(in_), q(out), q(gave - got)]))
    t["rows"].append(row(["", tr("Total"), "", "", "", q(got), q(gave), q(gave - got)], "total"))
    return {"tables": [t], "meta": (account_meta(a) if a else [("Account Name", tr("All"))]) + [("Bag type", bag.name if bag else tr("All"))]}


def trade_lines(company, f, kinds):
    qs = VoucherLine.objects.filter(voucher__company=company, voucher__status="posted", voucher__kind__in=kinds,
                                    voucher__date__range=(f["from"], f["to"]))
    for key, field in (("category", "product__category_id"), ("product", "product_id"), ("account", "voucher__party_id")):
        if f[key]:
            qs = qs.filter(**{field: f[key]})
    return qs.select_related("voucher__party", "product__unit", "product__category").order_by("voucher__date", "voucher", "id")[:LIMIT]


def inventory(company, f):
    kinds = {"purchase": [K.PURCHASE], "sale": [K.SALE]}.get(f["mode"], [K.PURCHASE, K.SALE])
    if f["view_inventory"] == "purchase":
        return purchase_ledger(company, f)
    lines, mon = trade_lines(company, f, kinds), mon_of(company)
    if f["view_inventory"] == "summary":
        groups = OrderedDict()
        for l in sorted(lines, key=lambda l: (l.product.category.name, l.product.name)):
            bags, _, _, _, weight, _ = line_figures(l, mon)
            got = groups.setdefault((l.product.category.name, l.product.name), [ZERO] * 3)
            got[0], got[1], got[2] = got[0] + bags, got[1] + weight, got[2] + l.amount
        t = table(["Category/Item", "Product", "Bag Qty", "Bag Rate", "Quantity", "Rate", "Amount"], range(2, 7))
        for (category, name), (bags, weight, amount) in groups.items():
            t["rows"].append(row([category, name, q(bags), m(div(amount, bags)) if bags else "-", q(weight), m(div(amount, weight)), m(amount)]))
        t["rows"].append(row([tr("Total"), "", q(sum((g[0] for g in groups.values()), ZERO)), "",
                              q(sum((g[1] for g in groups.values()), ZERO)), "", m(sum((g[2] for g in groups.values()), ZERO))], "total"))
        return {"tables": [t]}
    t = table(["Date", "Account", "Memo No", "Manual No", "Vehicle No", "Product", "Bag Qty", "Bag Rate", "Mon Qty", "Mon Rate",
               "Unit Qty", "Unit Rate", "Amount"], range(6, 13))
    memos = OrderedDict()
    for l in lines:
        memos.setdefault(l.voucher_id, []).append(l)
    weight_all = amount_all = ZERO
    for group_ in memos.values():
        v = group_[0].voucher
        weight = amount = ZERO
        for l in group_:
            figures = line_figures(l, mon)
            weight, amount = weight + figures[4], amount + l.amount
            t["rows"].append(row([dmy(v.date), party_of(v), vno(v), v.manual_memo, v.vehicle_no, l.product.name, *cells6(figures), m(l.amount)]))
        t["rows"].append(row([tr("Total")] + [""] * 9 + [q(weight), "", m(amount)], "sub"))
        weight_all, amount_all = weight_all + weight, amount_all + amount
    t["rows"].append(row([tr("Grand Total")] + [""] * 9 + [q(weight_all), "", m(amount_all)], "total"))
    return {"tables": [t], "wide": True}


def purchase_ledger(company, f):
    base = VoucherLine.objects.filter(voucher__company=company, voucher__status="posted", voucher__kind=K.PURCHASE)
    for key, field in (("category", "product__category_id"), ("product", "product_id"), ("account", "voucher__party_id")):
        if f[key]:
            base = base.filter(**{field: f[key]})
    before = base.filter(voucher__date__lt=f["from"]).aggregate(n=Sum("kg"), a=Sum("amount"))
    total, value = before["n"] or ZERO, before["a"] or ZERO
    t = table(["Date", "Products", "Quantity", "Total Qty", "Value", "Balance"], (2, 3, 4, 5))
    t["rows"].append(row(["", tr("Previous"), q(total), q(total), m(value), m(value)], "sub"))
    memos = OrderedDict()
    for l in trade_lines(company, f, [K.PURCHASE]):
        got = memos.setdefault(l.voucher_id, [l.voucher.date, [], ZERO, ZERO])
        got[1].append(l.product.name)
        got[2], got[3] = got[2] + l.kg, got[3] + l.amount
    for date, names, n, amount in memos.values():
        total, value = total + n, value + amount
        t["rows"].append(row([dmy(date), ", ".join(dict.fromkeys(names)), q(n), q(total), m(amount), m(value)]))
    t["rows"].append(row([tr("Total"), "", "", q(total), "", m(value)], "total"))
    return {"tables": [t]}


# ------------------------------------------------------------------ management reports
def sides(left, right, head):
    """Two lists beside each other."""
    t = table(head, (1, 3))
    for i in range(max(len(left), len(right))):
        a = left[i] if i < len(left) else ("", "")
        b = right[i] if i < len(right) else ("", "")
        t["rows"].append(row([a[0], a[1], b[0], b[1]]))
    return t


def cash_book(company, f):
    cash = queries.sys_account(company, SystemAccount.Role.CASH)
    start, end = f["from"], f["to"]
    opening = queries.balance_before(cash, start)
    moved = net_entries(company, start, end, account=cash)
    got, gave = [], []
    journal = f["view_cash"] == "journal"
    if journal:
        found = Voucher.objects.filter(company=company, status="posted", date__range=(start, end)).exclude(
            kind__in=[K.OPEN_BALANCE, K.OPEN_STOCK, K.PRODUCTION, K.GODOWN_TRANSFER, K.STOCK_ADJUST]).order_by("date", "id"
            ).select_related("party", "other_account").prefetch_related("lines__product__unit")[:LIMIT]
    else:
        book = vouchers([v for _, v in moved])
        found = [book[v] for _, v in moved if book[v].kind != K.OPEN_BALANCE]
    for v in found:
        net = moved.get((v.date, v.pk), ZERO)
        who = party_of(v) or named(v.other_account)
        text = f"{vno(v)} - {voucher_text(v)}" + (f" - {who}" if who else "")
        if journal and v.mode != "cash" and v.kind in (K.PURCHASE, K.SALE, K.PURCHASE_RETURN, K.SALE_RETURN):
            got.append((text, v.total))
            gave.append((text, v.total))
        if net > 0:
            got.append((text, net))
        elif net < 0:
            gave.append((text, -net))
    cash_in = sum((n for n in moved.values() if n > 0), ZERO)
    cash_out = sum((-n for n in moved.values() if n < 0), ZERO)
    openings = set(Voucher.objects.filter(company=company, kind=K.OPEN_BALANCE, pk__in=[v for _, v in moved]).values_list("pk", flat=True))
    opening_voucher = sum((n for (_, vid), n in moved.items() if vid in openings), ZERO)
    opening, cash_in = opening + opening_voucher, cash_in - opening_voucher
    left = [(tr("Opening Balance"), m(opening))] + [(a, m(b)) for a, b in got]
    t = sides(left, [(a, m(b)) for a, b in gave], ["Account", "Receive", "Account", "Payment"])
    t["cls"] = "two"
    t["rows"].append(row([tr("Total"), m(opening + sum((b for _, b in got), ZERO)), tr("Total"), m(sum((b for _, b in gave), ZERO))], "total"))
    t["rows"].append(row(["", "", tr("Closing Balance"), m(opening + cash_in - cash_out)], "total"))
    return {"tables": [t]}


def balance_sheet(company, f):
    if f["view_sheet"] == "parties":
        rows = party_balances(company, f["to"])
        rows = [(a, n) for a, n in rows if queries.kind_of({"type": a.subhead.main_head.account_type}) in ("asset", "liability")]
        name = lambda a: ", ".join(x for x in (named(a), address(a), a.contact_1) if x)
        owe = [(name(a), m(-n)) for a, n in rows if n < 0]
        own = [(name(a), m(n)) for a, n in rows if n > 0]
        t = sides(owe, own, ["Liability", "Amount", "Asset", "Amount"])
        t["cls"] = "two"
        t["rows"].append(row([tr("Total"), m(sum((-n for _, n in rows if n < 0), ZERO)), tr("Total"), m(sum((n for _, n in rows if n > 0), ZERO))], "total"))
        return {"tables": [t]}
    r = queries.balance_sheet(company, f["to"])
    left = [(tr(n), m(a)) for n, a in r["liabilities"]]
    right = [(tr(n), m(a)) for n, a in r["assets"]]
    t = sides(left, right, ["Liability Head", "Liability", "Asset Head", "Asset"])
    t["cls"] = "two"
    profit, owes, owns = r["profit"], r["liability_total"], r["asset_total"]
    t["rows"].append(row([tr("Subtotal"), m(owes), tr("Subtotal"), m(owns)], "sub"))
    t["rows"].append(row([tr("Profit") if profit >= 0 else "", m(profit) if profit >= 0 else "",
                          tr("Loss") if profit < 0 else "", m(-profit) if profit < 0 else ""], "sub"))
    t["rows"].append(row([tr("Grand Total"), m(owes + max(profit, ZERO)), tr("Grand Total"), m(owns + max(-profit, ZERO))], "total"))
    return {"tables": [t], "signs": ["Accountant", "GM/ Manager", "Authorised Person"]}


def profit_loss(company, f):
    r = queries.profit_loss(company, f["from"], f["to"])
    t = table(["Head", "Amount", "Total"], (1, 2))
    add = lambda name, a="", b="", cls="": t["rows"].append(row([tr(name), a, b], cls))
    add("Sales", m(r["sales"]))
    add("Discount", m(-r["discount"]))
    add("Transport and loading", m(r["charges"]))
    add("Net sales", "", m(r["sales_net"]), "sub")
    add("Cost of goods sold", "", m(-r["cogs"]))
    add("Production profit / loss", "", m(r["production"]))
    add("Stock difference", "", m(r["stock_diff"]))
    add("Gross profit", "", m(r["gross"]), "sub")
    for name, amount in r["other_income"]:
        t["rows"].append(row([name, m(amount), ""]))
    if r["recovered"]:
        add("Production cost added to rice", m(r["recovered"]))
    for name, amount in r["expenses"]:
        t["rows"].append(row([name, m(-amount), ""]))
    add("Total expense", "", m(-r["expense_total"]), "sub")
    add("Net profit" if r["net"] >= 0 else "Net loss", "", m(r["net"]), "total")
    return {"tables": [t], "meta": [("Opening stock", m(r["opening_stock"])), ("Closing stock", m(r["closing_stock"]))]}


def final_account(company, f):
    cash = queries.sys_account(company, SystemAccount.Role.CASH)
    opening = queries.balance_before(cash, f["from"])
    moved = net_entries(company, f["from"], f["to"], account=cash)
    book = vouchers([v for _, v in moved])
    heads = OrderedDict()
    for (_, vid), net in moved.items():
        v = book[vid]
        if v.kind == K.OPEN_BALANCE:
            opening += net
            continue
        name = party_of(v) or named(v.other_account) or tr(K(v.kind).label)
        got = heads.setdefault(name, [ZERO, ZERO])
        got[0 if net > 0 else 1] += abs(net)
    t = table(["Receive", "Account Name", "Payment"], (0, 2))
    t["rows"].append(row([m(opening), tr("Opening Balance"), ""], "sub"))
    for name in sorted(heads):
        got, gave = heads[name]
        t["rows"].append(row([m(got) if got else "", name, m(gave) if gave else ""]))
    got, gave = (sum((h[i] for h in heads.values()), ZERO) for i in (0, 1))
    t["rows"].append(row([m(opening + got), tr("Total"), m(gave)], "sub"))
    t["rows"].append(row(["", tr("Closing Balance"), m(opening + got - gave)], "total"))
    return {"tables": [t]}


def product_profit(company, f):
    lines = trade_lines(company, {**f, "account": ""}, [K.SALE])
    t = table(["Date", "Memo No", "Product", "Unit", "Quantity", "Rate", "Price", "Porta Rate", "Porta Value", "Profit/Loss"], range(4, 10))
    total = [ZERO] * 3
    for l in lines:
        profit = l.amount - l.cost
        total = [a + b for a, b in zip(total, (l.amount, l.cost, profit))]
        t["rows"].append(row([dmy(l.voucher.date), vno(l.voucher), l.product.name, l.product.unit.name if l.product.unit_id else "Kg",
                              q(l.kg), m(div(l.amount, l.kg)), m(l.amount), m(div(l.cost, l.kg)), m(l.cost), m(profit)]))
    t["rows"].append(row([tr("Total"), "", "", "", "", "", m(total[0]), "", m(total[1]), m(total[2])], "total"))
    return {"tables": [t], "wide": True}


def interest(company, f):
    """Simple interest on each day's closing balance; the rate is % a month of 30 days."""
    a = get_account(company, f)
    if a is None:
        return {"tables": [], "ask": "Choose an account and press Show."}
    start, end = f["from"], min(f["to"], f["from"] + timedelta(days=366))
    rate = f["rate"]
    days = {r["date"]: r["n"] for r in AccountDay.objects.filter(account=a, date__range=(start, end)).values("date").annotate(
        n=Sum(F("debit") - F("credit")))}
    running = queries.balance_before(a, start)
    started = AccountDay.objects.filter(account=a, date__lt=start).exists()
    t = table(["Date", "Balance", "Interest"], (1, 2))
    total, day = ZERO, start
    while day <= end:
        started = started or day in days
        running += days.get(day, ZERO)
        charge = (running * rate / 100 / 30).quantize(Decimal("0.01"))
        total += charge
        t["rows"].append(row([dmy(day), m(running) if started else "", m(charge) if started else ""]))
        day += timedelta(days=1)
    t["rows"].append(row([tr("Total"), "", m(total)], "total"))
    return {"tables": [t], "meta": account_meta(a) + [("Interest Rate", f"{q(rate)}% / {tr('month')}")]}


def delete_history(company, f):
    cash = f["view_delete"] == "cash"
    kinds = [K.RECEIVE, K.PAYMENT, K.TRANSFER] if cash else [K.PURCHASE, K.SALE, K.PURCHASE_RETURN, K.SALE_RETURN, K.PRODUCTION]
    found = Voucher.objects.filter(company=company, status="cancelled", kind__in=kinds, date__range=(f["from"], f["to"])).select_related("party").order_by("date", "id")[:LIMIT]
    t = table(["Date", "Memo No", "Type", "Account", "Amount", "Deleted By", "Deleted At", "Reason"], (4,))
    total = ZERO
    for v in found:
        total += v.total
        when = ""
        if v.cancelled_at:
            when = timezone.localtime(v.cancelled_at).strftime("%d/%m/%Y %I:%M %p")
        t["rows"].append(row([dmy(v.date), vno(v), tr(K(v.kind).label), party_of(v), m(v.total), v.cancelled_by_username, when, v.cancel_reason]))
    t["rows"].append(row([tr("Total"), "", "", "", m(total), "", "", ""], "total"))
    return {"tables": [t], "wide": True}


BUILD = {"account-statement": account_statement, "balance": balance, "stock": stock, "godown-stock": godown_stock,
         "product-ledger": product_ledger, "production": production, "bag-ledger": bag_ledger, "inventory": inventory,
         "cash-book": cash_book, "balance-sheet": balance_sheet, "profit-loss": profit_loss, "final-account": final_account,
         "product-profit": product_profit, "interest": interest, "delete-history": delete_history}


def read_filters(params, today, day):
    number = lambda key: params.get(key, "") if params.get(key, "").isdigit() else ""
    f = {key: number(key) for key in ("account", "subhead", "category", "product", "godown", "bag")}
    for key, options in VIEWS.items():
        f[key] = params.get(key) if params.get(key) in dict(options) else options[0][0]
    f["from"], f["to"] = day(params.get("from"), today), day(params.get("to"), today)
    if f["from"] > f["to"]:
        f["from"], f["to"] = f["to"], f["from"]
    try:
        rate = Decimal(params.get("rate") or "1")
        f["rate"] = rate if rate.is_finite() and 0 <= rate <= 100 else Decimal("1")
    except InvalidOperation:
        f["rate"] = Decimal("1")
    return f


def controls(company, filters, f, report=""):
    """The filter boxes of one report."""
    out = []
    for key in filters:
        if key in VIEWS:
            out.append({"name": key, "label": "Type" if key == "mode" else "Report", "value": f[key],
                        "options": [(v, tr(label)) for v, label in VIEWS[key]]})
        elif key in ("from", "to"):
            out.append({"name": key, "label": "From" if key == "from" else ("To" if "from" in filters else "Date"), "date": f[key]})
        elif key == "rate":
            out.append({"name": key, "label": "Interest % / month", "number": q(f[key])})
        else:
            model, label = {"account": (AccountInformation, "Account"), "subhead": (AccountSubHead, "Sub Head"),
                            "category": (MasterCategory, "Category"), "product": (MasterProduct, "Product"),
                            "godown": (MasterGodown, "Godown"), "bag": (MasterProduct, "Bag type")}[key]
            rows = model.objects.filter(company=company)
            if key == "bag":
                rows = rows.filter(category__is_bag=True).exclude(name__iregex=r"^ *(bags?|বস্তা) *$")   # only kinds of bag
            if key == "account":   # searched by typing, in columns
                chosen = rows.filter(pk=f[key] or 0).values_list("name", flat=True).first()
                out.append({"name": key, "label": label, "pick": True, "value": f[key] if chosen else "", "text": chosen or "",
                            "hint": tr(NEEDS[report][1]) if NEEDS.get(report, ("",))[0] == key else tr("All")})
                continue
            out.append({"name": key, "label": label, "value": f[key],
                        "options": [("", tr(NEEDS[report][1]) if NEEDS.get(report, ("",))[0] == key else tr("All"))] + [(str(pk), name) for pk, name in rows.order_by("name").values_list("pk", "name")[:5000]]})
    return out
