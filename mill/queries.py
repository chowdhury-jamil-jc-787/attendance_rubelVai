"""Read-only figures. Everything uses day totals or running balances, so the
speed does not depend on how many years of entries exist."""
from collections import OrderedDict
from datetime import timedelta
from decimal import Decimal

from django.db.models import Case, Count, DecimalField, F, Q, Sum, When
from django.db.models.functions import Round

from .posting import real_kg
from .models import (AccountBalance, AccountDay, LedgerEntry, StockCost, StockDay, SystemAccount, Voucher)

ZERO = Decimal("0")
K = Voucher.Kind
R = SystemAccount.Role


def total(qs, field):
    return qs.aggregate(x=Sum(field))["x"] or ZERO


def sys_account(company, role):
    return SystemAccount.objects.select_related("account").get(company=company, role=role).account


def balance_before(account, date):
    row = AccountDay.objects.filter(account=account, date__lt=date).aggregate(d=Sum("debit"), c=Sum("credit"))
    return (row["d"] or ZERO) - (row["c"] or ZERO)


def cash_moved(account, date):
    """Cash really received and paid on a day: cancelled entries count on neither side."""
    day = AccountDay.objects.filter(account=account, date=date).first()
    if day is None:
        return ZERO, ZERO
    undone = LedgerEntry.objects.filter(company_id=day.company_id, account=account, date=date, is_reversal=True).aggregate(
        d=Sum("debit"), c=Sum("credit"))
    back = (undone["d"] or ZERO) + (undone["c"] or ZERO)
    return day.debit - back, day.credit - back


def by_account(company, start=None, end=None):
    """Net debit per account in a period, with its head and type."""
    qs = AccountDay.objects.filter(company=company)
    if start:
        qs = qs.filter(date__gte=start)
    if end:
        qs = qs.filter(date__lte=end)
    return list(qs.values(
        "account", name=F("account__name"), number=F("account__account_number"), sub=F("account__subhead__name"),
        main=F("account__subhead__main_head__name"), type=F("account__subhead__main_head__account_type"),
    ).annotate(net=Sum(F("debit") - F("credit"))).order_by())


def kind_of(row):
    text = (row["type"] or "").strip().lower()
    return next((k for k in ("income", "expense", "liability", "asset") if text.startswith(k)), "asset")


def profit_loss(company, start, end):
    system = {s.account_id: s.role for s in SystemAccount.objects.filter(company=company)}
    trade, other_income, expenses = {}, [], []
    for r in by_account(company, start, end):
        kind, role = kind_of(r), system.get(r["account"])
        if kind not in ("income", "expense") or not r["net"]:
            continue
        if role:
            trade[role] = -r["net"]
        elif kind == "income":
            other_income.append((r["name"], -r["net"]))
        else:
            expenses.append((r["name"], r["net"]))
    get = lambda role: trade.get(role, ZERO)
    sales_net = get(R.SALES) + get(R.DISCOUNT_GIVEN) + get(R.TRANSPORT) + get(R.LOADING)
    gross = sales_net + get(R.COGS) + get(R.PRODUCTION_DIFF) + get(R.STOCK_DIFF)
    expenses.sort(key=lambda x: -x[1])
    recovered = get(R.PRODUCTION_COST)
    spent = sum((x[1] for x in expenses), ZERO)
    income = sum((x[1] for x in other_income), ZERO)
    return {
        "sales": get(R.SALES), "discount": -get(R.DISCOUNT_GIVEN), "charges": get(R.TRANSPORT) + get(R.LOADING),
        "sales_net": sales_net, "cogs": -get(R.COGS), "production": get(R.PRODUCTION_DIFF),
        "stock_diff": get(R.STOCK_DIFF), "gross": gross, "other_income": other_income, "expenses": expenses,
        "recovered": recovered, "expense_total": spent, "net": gross + income + recovered - spent,
        "opening_stock": stock_value(company, start - timedelta(days=1)), "closing_stock": stock_value(company, end),
    }


def stock_value(company, date):
    row = StockDay.objects.filter(company=company, date__lte=date).aggregate(i=Sum("value_in"), o=Sum("value_out"))
    return (row["i"] or ZERO) - (row["o"] or ZERO)


def balance_sheet(company, date):
    """Each party goes to the side where it really is: owes us, or we owe."""
    left, right, result = OrderedDict(), OrderedDict(), ZERO
    for r in sorted(by_account(company, end=date), key=lambda r: (r["main"], r["sub"])):
        if not r["net"]:
            continue
        kind = kind_of(r)
        if kind in ("income", "expense"):
            result -= r["net"]
            continue
        side = right if r["net"] > 0 else left
        side[r["sub"]] = side.get(r["sub"], ZERO) + abs(r["net"])
    owes, owns = sum(left.values(), ZERO), sum(right.values(), ZERO)
    return {"liabilities": list(left.items()), "assets": list(right.items()), "liability_total": owes,
            "asset_total": owns, "profit": result, "left_total": owes + result, "balanced": owes + result == owns}


def dashboard(company, today):
    day = {}
    rows = Voucher.objects.filter(company=company, date=today, status="posted", kind__in=[K.PURCHASE, K.SALE]).values(
        "kind", "mode").annotate(t=Sum("total"), n=Count("id")).order_by()
    for r in rows:
        day[r["kind"], r["mode"]] = r["t"]
    pick = lambda k, m: day.get((k, m), ZERO)
    cash = sys_account(company, R.CASH)
    got, gave = cash_moved(cash, today)
    parties = AccountBalance.objects.filter(company=company).exclude(balance=0).exclude(
        account_id__in=SystemAccount.objects.filter(company=company).values("account")).filter(
        Q(account__subhead__main_head__name__in=["Customer", "Suppliers"]))
    pending = Voucher.objects.filter(company=company, rate_pending=True, status="posted")
    low = StockCost.objects.filter(company=company, product__alert_quantity__isnull=False, kg__lt=F("product__alert_quantity"))
    return {
        "sale_cash": pick(K.SALE, "cash"), "sale_credit": pick(K.SALE, "credit"),
        "buy_cash": pick(K.PURCHASE, "cash"), "buy_credit": pick(K.PURCHASE, "credit"),
        "sale_total": pick(K.SALE, "cash") + pick(K.SALE, "credit"),
        "buy_total": pick(K.PURCHASE, "cash") + pick(K.PURCHASE, "credit"),
        "cash_in": got, "cash_out": gave,
        "cash_hand": total(AccountBalance.objects.filter(account=cash), "balance"),
        "receivable": total(parties.filter(balance__gt=0), "balance"),
        "payable": -total(parties.filter(balance__lt=0), "balance"),
        "stock_value": total(StockCost.objects.filter(company=company), "value"),
        "pending": pending.count(), "low": list(low.select_related("product")[:6]),
        "recent": Voucher.objects.filter(company=company).filter(date=today).prefetch_related("lines__product").order_by("-id")[:10],
    }


def stock_report(company, start, end):
    """Opening, in, out and closing of every product in a period."""
    rows = {}
    for key, qs in (("before", StockDay.objects.filter(company=company, date__lt=start)),
                    ("now", StockDay.objects.filter(company=company, date__range=(start, end)))):
        for r in qs.values("product", name=F("product__name"), category=F("product__category__name")).annotate(
                i=Sum("kg_in"), o=Sum("kg_out"), vi=Sum("value_in"), vo=Sum("value_out")).order_by():
            row = rows.setdefault(r["product"], {"id": r["product"], "name": r["name"], "category": r["category"],
                                                 "opening": ZERO, "kg_in": ZERO, "kg_out": ZERO, "value": ZERO})
            row["value"] += r["vi"] - r["vo"]
            if key == "before":
                row["opening"] = r["i"] - r["o"]
            else:
                row["kg_in"], row["kg_out"] = r["i"], r["o"]
    found = [r for r in rows.values() if r["opening"] or r["kg_in"] or r["kg_out"]]
    for r in found:
        r["closing"] = r["opening"] + r["kg_in"] - r["kg_out"]
    return sorted(found, key=lambda r: (r["category"], r["name"]))


def is_rice(line):
    """The mill's rice lines; khud, bran and husk are by-products."""
    text = line.product.category.name.lower()
    return line.is_main or (("rice" in text or "চাল" in text) and "by" not in text)


def add_yield(voucher):
    """Paddy in, rice out, by-products out and rice % of one dryer slip."""
    voucher.kg_paddy = voucher.kg_rice = voucher.kg_by = ZERO
    for l in voucher.lines.all():
        if l.side == "out":
            voucher.kg_paddy += real_kg(l)
        elif is_rice(l):
            voucher.kg_rice += real_kg(l)
        else:
            voucher.kg_by += real_kg(l)
    voucher.rice_pct = voucher.kg_rice * 100 / voucher.kg_paddy if voucher.kg_paddy else ZERO
    return voucher


def production_report(company, start, end):
    from .models import VoucherLine
    lines = VoucherLine.objects.filter(voucher__company=company, voucher__kind=K.PRODUCTION, voucher__status="posted",
                                       voucher__date__range=(start, end))
    grouped = lines.values("product", "side", "is_main", name=F("product__name"), category=F("product__category__name")).annotate(
        bags=Sum("bags"), weight=Sum(Case(
        When(product__unit__name__iregex=r"^\s*(bag|bags|বস্তা|ব্যাগ)\s*$", bag_kg__gt=0, then=Round(F("kg") * F("bag_kg"), 1)),
        default=F("kg"), output_field=DecimalField(max_digits=18, decimal_places=3))), cost=Sum("cost")).order_by()
    grouped = [{**g, "kg": g.pop("weight")} for g in grouped]
    paddy, out, rice = [], [], ZERO
    total_in = sum((g["kg"] for g in grouped if g["side"] == "out"), ZERO)
    merged = {}
    for g in grouped:
        key = (g["side"], g["product"])
        if key in merged:
            for f in ("bags", "kg", "cost"):
                merged[key][f] += g[f]
        else:
            merged[key] = dict(g)
        text = g["category"].lower()
        if g["side"] == "in" and (g["is_main"] or (("rice" in text or "চাল" in text) and "by" not in text)):
            rice += g["kg"]
    for (side, _), g in merged.items():
        g["pct"] = g["kg"] * 100 / total_in if total_in else ZERO
        (paddy if side == "out" else out).append(g)
    total_out = sum((g["kg"] for g in out), ZERO)
    return {"paddy": sorted(paddy, key=lambda g: -g["kg"]), "out": sorted(out, key=lambda g: -g["kg"]), "total_in": total_in,
            "total_out": total_out, "rice": rice, "rice_pct": rice * 100 / total_in if total_in else ZERO, "loss": total_in - total_out,
            "loss_pct": (total_in - total_out) * 100 / total_in if total_in else ZERO}


def daily_report(company, date):
    cash = sys_account(company, R.CASH)
    opening = balance_before(cash, date)
    got, gave = cash_moved(cash, date)
    # On the first day the opening cash is money the mill already had, not money received.
    first = LedgerEntry.objects.filter(company=company, account=cash, date=date, voucher__kind=K.OPEN_BALANCE).aggregate(
        x=Sum(F("debit") - F("credit")))["x"] or ZERO
    if first > 0:
        opening, got = opening + first, got - first
    rows = list(Voucher.objects.filter(company=company, date=date, status="posted").select_related("other_account").prefetch_related(
        "lines__product__category").order_by("id")[:1000])
    pick = lambda *kinds: [v for v in rows if v.kind in kinds]
    made = [add_yield(v) for v in pick(K.PRODUCTION)]
    add = lambda items, field: sum((getattr(v, field) for v in items), ZERO)
    buys, sales = pick(K.PURCHASE), pick(K.SALE)
    return {"opening": opening, "received": got, "paid": gave, "closing": opening + got - gave,
            "buys": buys, "buy_total": add(buys, "total"), "buy_paid": add(buys, "paid"),
            "sales": sales, "sale_total": add(sales, "total"), "sale_paid": add(sales, "paid"),
            "made": made, "made_in": add(made, "kg_paddy"), "made_rice": add(made, "kg_rice"),
            "cash": pick(K.RECEIVE, K.PAYMENT, K.TRANSFER), "count": len(rows)}
