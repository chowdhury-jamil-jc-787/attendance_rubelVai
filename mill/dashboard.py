"""Dashboard figures for any set of days: one day, a week, a month, a range or picked dates."""
from collections import defaultdict
from datetime import date as Date, timedelta
from decimal import Decimal

from django.db.models import Sum

from .models import LedgerEntry, SystemAccount, Voucher
from .queries import balance_before, sys_account
from .words import translate_to

ZERO = Decimal("0")
K = Voucher.Kind
MODES = ("day", "week", "month", "year", "single", "range", "many")
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def read(value):
    try:
        d = Date.fromisoformat(value or "")
    except ValueError:
        return None
    return d if 2000 <= d.year <= 2100 else None


def span(start, end):
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def chosen_days(params, today):
    """(mode, days picked, days drawn on the chart)."""
    mode = params.get("by") if params.get("by") in MODES else "day"
    if mode == "week":   # Bangladesh week: Saturday to Friday
        start = today - timedelta(days=(today.weekday() + 2) % 7)
        days = span(start, start + timedelta(days=6))
    elif mode == "month":
        start = today.replace(day=1)
        days = span(start, (start + timedelta(days=32)).replace(day=1) - timedelta(days=1))
    elif mode == "year":
        days = span(today.replace(month=1, day=1), today.replace(month=12, day=31))
    elif mode == "single":
        days = [read(params.get("date")) or today]
    elif mode == "range":
        a, b = read(params.get("from")) or today.replace(day=1), read(params.get("to")) or today
        a, b = min(a, b), max(a, b)
        days = span(max(a, b - timedelta(days=1095)), b)   # three years at most
    elif mode == "many":
        days = sorted({d for d in map(read, params.getlist("d")) if d})[:62] or [today]
    else:
        days = [today]
    # one day alone makes no chart: show the week that ends on it
    drawn = span(days[0] - timedelta(days=6), days[0]) if len(days) == 1 else days
    return mode, days, drawn


def per_day(company, days):
    """{date: {sale_cash, sale_credit, buy_cash, buy_credit, got, gave}}"""
    out = {d: defaultdict(Decimal) for d in days}
    start, end = days[0], days[-1]
    for r in Voucher.objects.filter(company=company, status="posted", kind__in=[K.SALE, K.PURCHASE], date__range=(start, end)
                                    ).values("date", "kind", "mode").annotate(t=Sum("total")).order_by():
        if r["date"] in out:
            side = "sale" if r["kind"] == K.SALE else "buy"
            out[r["date"]][f"{side}_{'cash' if r['mode'] == 'cash' else 'credit'}"] += r["t"]
    cash = sys_account(company, SystemAccount.Role.CASH)
    # Net per entry, so a changed or cancelled entry counts only as it stands now.
    for r in LedgerEntry.objects.filter(company=company, account=cash, date__range=(start, end)).values(
            "date", "voucher", "voucher__kind", "voucher__mode").annotate(d=Sum("debit"), c=Sum("credit")).order_by():
        row, net = out.get(r["date"]), r["d"] - r["c"]
        if row is None or not net:
            continue
        kind, is_cash = r["voucher__kind"], r["voucher__mode"] == "cash"
        if is_cash and kind in (K.SALE, K.PURCHASE):   # already counted as cash sale / cash purchase
            continue
        if kind == K.OPEN_BALANCE:
            continue
        row["got" if net > 0 else "gave"] += abs(net)
    return out, cash


def buckets(days, lang):
    """Chart steps: by day, or by month when the choice is longer than two months."""
    month = lambda d: translate_to(MONTHS[d.month - 1], lang)
    groups = {}
    for d in days:
        long = (days[-1] - days[0]).days > 62
        key = (d.year, d.month) if long else d
        groups.setdefault(key, [f"{month(d)} {d.year % 100:02d}" if long else f"{d.day} {month(d)}", []])[1].append(d)
    return list(groups.values())


def nice_top(value):
    if value <= 0:
        return 1000.0
    step = 10 ** (len(str(int(value))) - 1)
    for m in (1, 2, 2.5, 5, 10):
        if m * step >= value:
            return float(m * step)


def short(v, lang):
    for size, unit, bn in ((10 ** 7, "Cr", "কোটি"), (10 ** 5, "L", "লাখ"), (1000, "K", "হাজার")):
        if v >= size:
            return f"{v / size:g} {bn if lang == 'bn' else unit}"
    return f"{v:g}"


def chart(rows, keys, names, lang, line=False):
    """Positions for a two-series SVG chart on a 720 x 240 canvas."""
    left, width, top, height = 62, 650, 12, 190
    values = [[float(sum((per[d][k] for d in ds for k in key), ZERO)) for key in keys] for _, ds, per in rows]
    peak = nice_top(max((max(v) for v in values), default=0))
    slot = width / max(len(rows), 1)
    bar = max(min(slot * .36, 22), 1.5)
    y = lambda v: round(top + height - v / peak * height, 1)
    points, marks, labels = [[], []], [], []
    every = max(1, -(-len(rows) // 8))
    for i, ((label, _, _), pair) in enumerate(zip(rows, values)):
        mid = left + slot * (i + .5)
        if i % every == 0:
            labels.append({"x": round(mid, 1), "text": label})
        for s, v in enumerate(pair):
            points[s].append(f"{mid:.1f},{y(v)}")
            x = mid - bar - 1 if s == 0 else mid + 1
            marks.append({"s": s, "x": round(mid if line else x, 1), "y": y(v), "w": round(bar, 1),
                          "h": round(top + height - y(v), 1), "tip": f"{label} · {names[s]}: {v:,.2f}"})
    return {"marks": marks, "labels": labels, "lines": [" ".join(p) for p in points], "names": names,
            "grid": [{"y": y(peak * i / 4), "text": short(peak * i / 4, lang)} for i in range(5)],
            "table": [(label, pair[0], pair[1]) for (label, _, _), pair in zip(rows, values)]}


def figures(company, params, today, lang):
    mode, days, drawn = chosen_days(params, today)
    every = sorted(set(days) | set(drawn))
    data, cash = per_day(company, every)
    add = lambda *keys: sum((data[d][k] for d in days for k in keys), ZERO)
    cards = [("Total Sales", add("sale_cash", "sale_credit")), ("Cash Sales", add("sale_cash")),
             ("Credit Sales", add("sale_credit")), ("Total Purchase", add("buy_cash", "buy_credit")),
             ("Cash Purchase", add("buy_cash")), ("Credit Purchase", add("buy_credit")),
             ("Cash Received", add("got")), ("Cash Paid", add("gave")),
             ("Cash In Hand", balance_before(cash, days[-1] + timedelta(days=1)))]
    rows = [(label, ds, data) for label, ds in buckets(drawn, lang)]
    word = lambda x: translate_to(x, lang)
    return {
        "mode": mode, "cards": cards, "first": days[0], "last": days[-1], "count": len(days),
        "picked": days if mode == "many" else [],
        "bars": chart(rows, (("sale_cash", "sale_credit"), ("buy_cash", "buy_credit")), [word("Sales"), word("Purchase")], lang),
        "lines": chart(rows, (("got",), ("gave",)), [word("Cash Received"), word("Cash Paid")], lang, line=True),
    }
