"""The only place that writes the books.

All functions run in one database transaction and first lock the company's
MillSettings row, so two users can never sell the same bags or take the same
memo number. If any rule fails nothing at all is saved.
"""
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.utils import timezone

from .models import (AccountBalance, AccountDay, LedgerEntry, MillSettings, NumberSequence, StockCost, StockDay,
                     StockEntry, StockPosition, SystemAccount, Voucher, VoucherLine, VoucherRevision)

ZERO = Decimal("0")
K = Voucher.Kind
R = SystemAccount.Role
OPENING_KINDS = (K.OPEN_BALANCE, K.OPEN_STOCK)


class PostingError(Exception):
    """A business rule was broken. The text is shown to the user."""


def m2(value):
    return Decimal(value or 0).quantize(Decimal("0.01"), ROUND_HALF_UP)


def rate4(value):
    return Decimal(value or 0).quantize(Decimal("0.0001"), ROUND_HALF_UP)


def rate6(value):
    return Decimal(value or 0).quantize(Decimal("0.000001"), ROUND_HALF_UP)


def k3(value):
    return Decimal(value or 0).quantize(Decimal("0.001"), ROUND_HALF_UP)


class Line:
    """One goods row as typed by the user, with weight and money worked out."""

    def __init__(self, product, godown, side, *, bags=0, bag_kg=0, kg=None, rate=None, rate_per="mon",
                 is_main=False, note="", mon_kg=Decimal("40"), amount=None):
        self.product, self.godown, self.side = product, godown, side
        self.bags, self.bag_kg = k3(bags), k3(bag_kg)
        self.kg = k3(kg) if kg not in (None, "") else k3(self.bags * self.bag_kg)
        self.is_main, self.note = is_main, note
        name = product.name
        if self.bags < 0 or self.kg <= 0:
            raise PostingError(f"{name}: enter the weight in kg, or bags with bag size.")
        self.has_rate = rate not in (None, "") and Decimal(rate) > 0
        rate = Decimal(rate or 0)
        if rate < 0:
            raise PostingError(f"{name}: rate cannot be negative.")
        self.bag_rate = rate if rate_per == "bag" else Decimal("0")
        if rate_per == "bag":
            if not self.bags:
                raise PostingError(f"{name}: a bag rate needs the number of bags.")
            self.amount = m2(self.bags * rate)
            self.rate_kg = self.amount / self.kg
        elif rate_per == "kg":
            self.rate_kg, self.amount = rate, m2(self.kg * rate)
        else:
            self.rate_kg, self.amount = rate / mon_kg, m2(self.kg * rate / mon_kg)
        self.mon_rate = rate if rate_per == "mon" else self.rate_kg * mon_kg
        if amount:   # worked out from the exact weight: the rates follow the amount
            if amount < 0:
                raise PostingError(f"{name}: amount cannot be negative.")
            self.amount, self.bag_rate, self.has_rate = m2(amount), Decimal("0"), True
            self.rate_kg = self.amount / self.kg
            self.mon_rate = self.rate_kg * mon_kg
        self.cost = ZERO


class Books:
    """Opened inside a transaction; holds the company lock until it ends."""

    def __init__(self, company, user):
        self.company, self.user = company, user
        self.settings = MillSettings.objects.select_for_update().filter(company=company).first()
        if self.settings is None:
            raise PostingError("Prepare this company in Rice Mill settings first.")
        self.sys = {s.role: s.account_id for s in SystemAccount.objects.filter(company=company)}
        self.costs = {}
        self.editing = False   # while an entry is replaced, stock may dip and is checked at the end
        self.places = set()

    # ---- small helpers -------------------------------------------------
    def number(self, kind):
        row, _ = NumberSequence.objects.get_or_create(company=self.company, kind=kind)
        row.last += 1
        row.save(update_fields=["last"])
        return row.last

    def cost_row(self, product_id):
        if product_id not in self.costs:
            self.costs[product_id] = StockCost.objects.get_or_create(
                product_id=product_id, defaults={"company": self.company})[0]
        return self.costs[product_id]

    def average(self, product_id):
        row = self.cost_row(product_id)
        return row.value / row.kg if row.kg > 0 else ZERO

    def issue_value(self, product_id, kg):
        """Average cost of kg. The last kg takes the whole remaining value."""
        row = self.cost_row(product_id)
        if kg >= row.kg:
            return row.value
        return m2(row.value * kg / row.kg)

    # ---- the two ledgers -----------------------------------------------
    def ledger(self, voucher, entries, date=None, reversal=False):
        date = date or voucher.date
        rows, totals = [], defaultdict(lambda: [ZERO, ZERO])
        for account_id, debit, credit, note in entries:
            debit, credit = m2(debit), m2(credit)
            if debit < 0:
                debit, credit = ZERO, credit - debit
            if credit < 0:
                debit, credit = debit - credit, ZERO
            if not debit and not credit:
                continue
            rows.append(LedgerEntry(
                company=self.company, voucher=voucher, revision=voucher.revision, is_reversal=reversal,
                account_id=account_id, date=date, debit=debit, credit=credit, note=note[:160]))
            totals[account_id][0] += debit
            totals[account_id][1] += credit
        if sum(r.debit for r in rows) != sum(r.credit for r in rows):
            raise PostingError("Debit and credit are not equal. Nothing was saved.")
        LedgerEntry.objects.bulk_create(rows)
        for account_id, (debit, credit) in sorted(totals.items()):
            balance, _ = AccountBalance.objects.get_or_create(account_id=account_id, defaults={"company": self.company})
            balance.balance += debit - credit
            balance.save(update_fields=["balance", "updated_at"])
            day, _ = AccountDay.objects.get_or_create(account_id=account_id, date=date, defaults={"company": self.company})
            day.debit += debit
            day.credit += credit
            day.save(update_fields=["debit", "credit"])

    def move(self, voucher, product, godown, bags, kg, value, date=None, reversal=False, only_place=False):
        """Signed stock movement. only_place: godown transfer, no value change."""
        date = date or voucher.date
        place, _ = StockPosition.objects.get_or_create(
            product_id=product.pk, godown_id=godown.pk, defaults={"company": self.company})
        self.places.add(place.pk)
        if kg < 0 and place.kg + kg < 0 and not self.editing:
            raise PostingError(
                f"Not enough stock: {product.name} in {godown.name} has {place.kg:,.3f} kg, "
                f"but this entry needs {-kg:,.3f} kg.")
        if kg < 0 and not reversal and not bags and place.bags > 0 and place.kg > 0:   # only kg was typed: count the bags by weight
            bags = -min((place.bags * -kg / place.kg).quantize(Decimal("1")), place.bags)
        if bags < 0 and not (self.editing and reversal):
            bags = -min(-bags, max(place.bags, ZERO))
        place.kg += kg
        place.bags += bags
        place.save(update_fields=["kg", "bags"])
        StockEntry.objects.create(
            company=self.company, voucher=voucher, revision=voucher.revision, is_reversal=reversal,
            product=product, godown=godown, date=date, bags=bags, kg=kg, value=value)
        if only_place:
            return bags
        row = self.cost_row(product.pk)
        row.kg += kg
        row.bags += bags
        row.value += value
        row.save()
        day, _ = StockDay.objects.get_or_create(product_id=product.pk, date=date, defaults={"company": self.company})
        # Undoing a purchase makes 'in' smaller; it is not goods going out.
        if (kg > 0 or (kg == 0 and value > 0)) != reversal:
            day.kg_in += kg
            day.value_in += value
        else:
            day.kg_out -= kg
            day.value_out -= value
        day.save()
        return bags

    # ---- vouchers --------------------------------------------------------
    def new_voucher(self, kind, token, voucher=None, **fields):
        date = self.settings.books_start if kind in OPENING_KINDS else self.settings.business_date
        if voucher is None:
            voucher = Voucher(
                company=self.company, kind=kind, number=self.number(kind), date=date, token=token,
                created_by=self.user, created_by_username=self.user.get_username())
        for name, value in fields.items():
            setattr(voucher, name, value)
        party = fields.get("party")
        if party is not None:
            voucher.party_name = party.name
        voucher.save()
        return voucher

    def finish(self, voucher, lines=()):
        VoucherLine.objects.bulk_create([
            VoucherLine(voucher=voucher, position=i, side=l.side, product=l.product, godown=l.godown, bags=l.bags,
                        bag_kg=l.bag_kg, kg=l.kg, mon_rate=rate4(l.mon_rate), rate_kg=rate6(l.rate_kg), amount=l.amount,
                        cost=l.cost, is_main=l.is_main, note=l.note[:160],
                        bag_rate=getattr(l, "bag_rate", 0) or 0)
            for i, l in enumerate(lines, 1)])
        if voucher.party_id:
            voucher.party_balance_after = AccountBalance.objects.get_or_create(
                account_id=voucher.party_id, defaults={"company": self.company})[0].balance
            voucher.save(update_fields=["party_balance_after"])
        return voucher

    def undo(self, voucher, date):
        """Write the exact opposite of everything the voucher posted."""
        value_gap = ZERO
        rows = voucher.stock.filter(revision=voucher.revision, is_reversal=False).select_related("product", "godown")
        # Give back what went out first, then take out what came in.
        for e in sorted(rows, key=lambda row: (row.kg, row.id)):
            value = -e.value
            if voucher.kind != K.GODOWN_TRANSFER and (e.kg > 0 or e.value > 0) and not self.editing:
                row = self.cost_row(e.product_id)
                left = row.kg - e.kg
                if left < 0:
                    raise PostingError(
                        f"This entry cannot be changed: part of {e.product.name} was already sold or used.")
                if e.kg == 0:  # rate fixing: only the part still in stock goes back
                    fixed = [l for l in voucher.related.lines.all() if l.rate_fixed and l.product_id == e.product_id]
                    then = e.value * sum(l.kg for l in fixed) / sum(l.amount for l in fixed)
                    value = -min(row.value, m2(e.value * min(row.kg / then, 1)))
                else:
                    value = -(row.value if left == 0 else min(e.value, row.value))
                value_gap += e.value + value
            self.move(voucher, e.product, e.godown, -e.bags, -e.kg, value, date, True,
                      only_place=voucher.kind == K.GODOWN_TRANSFER)
        entries = [(l.account_id, l.credit, l.debit, "Cancelled: " + l.note)
                   for l in voucher.ledger.filter(revision=voucher.revision, is_reversal=False)]
        if value_gap:
            entries += [(self.sys[R.STOCK], value_gap, ZERO, "Cost difference"),
                        (self.sys[R.STOCK_DIFF], ZERO, value_gap, "Cost difference")]
        self.ledger(voucher, entries, date, True)

    def check_after_edit(self, voucher):
        """The new values must leave every godown and product at zero or more."""
        short = StockPosition.objects.filter(pk__in=self.places, kg__lt=0).select_related("product", "godown").first()
        if short:
            raise PostingError(
                f"This change is not possible: {short.product.name} in {short.godown.name} would be "
                f"{-short.kg:,.3f} kg short, because it was already sold or used.")
        for product_id, row in list(self.costs.items()):
            if row.value < 0:
                raise PostingError(f"This change is not possible: the cost of {row.product.name} would become negative.")
            if row.kg == 0 and row.value:
                left = row.value
                place = StockPosition.objects.filter(product_id=product_id).select_related("godown").first()
                self.move(voucher, row.product, place.godown, ZERO, ZERO, -left)
                self.ledger(voucher, [(self.sys[R.STOCK], ZERO, left, "Cost difference"),
                                      (self.sys[R.STOCK_DIFF], left, ZERO, "Cost difference")])

    def keep_revision(self, voucher, action):
        VoucherRevision.objects.create(
            voucher=voucher, revision=voucher.revision, action=action, snapshot=snapshot(voucher),
            username=self.user.get_username())


def snapshot(v):
    return {
        "date": v.date.isoformat(), "party": v.party_name, "mode": v.mode, "manual_memo": v.manual_memo,
        "vehicle_no": v.vehicle_no, "contact": v.contact, "address": v.address,
        "rent_advance": str(v.rent_advance), "dryer_no": v.dryer_no, "goods_total": str(v.goods_total),
        "discount": str(v.discount), "transport": str(v.transport), "loading": str(v.loading),
        "total": str(v.total), "paid": str(v.paid), "comment": v.comment,
        "lines": [{"side": l.side, "product": l.product.name, "godown": l.godown.name, "bags": str(l.bags),
                   "kg": str(l.kg), "mon_rate": str(l.mon_rate), "amount": str(l.amount)}
                  for l in v.lines.select_related("product", "godown")],
    }


def existing(company, token):
    """A repeated click sends the same token: give back the first result."""
    if not token:
        raise PostingError("Please open the form again.")
    return Voucher.objects.filter(company=company, token=token).first()


# =====================================================================
# Posting rules, one function per business event
# =====================================================================
def _opening_balance(b, v_args, *, party, amount, side):
    amount = m2(amount)
    if amount <= 0:
        raise PostingError("Enter an amount greater than zero.")
    if party.pk in (b.sys[R.STOCK], b.sys[R.OPENING]):
        raise PostingError("Use Opening stock for goods. This account is kept by the system.")
    clash = Voucher.objects.filter(company=b.company, kind=K.OPEN_BALANCE, party=party, status="posted")
    if v_args.get("voucher"):
        clash = clash.exclude(pk=v_args["voucher"].pk)
    if clash.exists():
        raise PostingError(f"{party.name} already has an opening balance. Edit that one.")
    v = b.new_voucher(K.OPEN_BALANCE, party=party, total=amount, mode="", comment="Owes us" if side == "dr" else "We owe", **v_args)
    dr, cr = (party.pk, b.sys[R.OPENING]) if side == "dr" else (b.sys[R.OPENING], party.pk)
    b.ledger(v, [(dr, amount, ZERO, "Opening balance"), (cr, ZERO, amount, "Opening balance")])
    return b.finish(v)


def _opening_stock(b, v_args, *, lines, comment=""):
    _need(lines)
    for l in lines:
        if not l.has_rate:
            raise PostingError(f"{l.product.name}: opening stock needs a rate, or its cost will be wrong.")
    total = sum(l.amount for l in lines)
    v = b.new_voucher(K.OPEN_STOCK, goods_total=total, total=total, comment=comment, **v_args)
    for l in lines:
        l.cost = l.amount
        b.move(v, l.product, l.godown, l.bags, l.kg, l.amount)
    b.ledger(v, [(b.sys[R.STOCK], total, ZERO, "Opening stock"), (b.sys[R.OPENING], ZERO, total, "Opening stock")])
    return b.finish(v, lines)


def _need(lines):
    if not lines:
        raise PostingError("Add at least one product.")


def _spread(total, lines):
    """Share a charge between lines by weight; the last line takes the rest."""
    kg, left, out = sum(l.kg for l in lines), total, []
    for i, l in enumerate(lines):
        part = left if i == len(lines) - 1 else m2(total * l.kg / kg)
        left -= part
        out.append(part)
    return out


def _money_side(b, party, mode, total, paid, *, we_pay):
    """Entries for the other side of goods: due on the party and cash moved."""
    cash = b.sys[R.CASH]
    if mode == "cash":
        paid = total
        if party is None:
            return paid, [(cash, ZERO, total, "Cash")] if we_pay else [(cash, total, ZERO, "Cash")]
    if party is None:
        raise PostingError("Choose the party for a credit memo.")
    if paid < 0 or paid > total:
        raise PostingError("Cash paid cannot be more than the memo total. Enter extra money in Cash.")
    if we_pay:
        out = [(party.pk, ZERO, total, "Memo")]
        if paid:
            out += [(party.pk, paid, ZERO, "Cash with memo"), (cash, ZERO, paid, party.name)]
    else:
        out = [(party.pk, total, ZERO, "Memo")]
        if paid:
            out += [(party.pk, ZERO, paid, "Cash with memo"), (cash, paid, ZERO, party.name)]
    return paid, out


def _purchase(b, v_args, *, lines, party=None, mode="credit", discount=0, transport=0, loading=0, paid=0, **extra):
    _need(lines)
    discount, transport, loading, paid = m2(discount), m2(transport), m2(loading), m2(paid)
    goods = sum(l.amount for l in lines)
    total = goods - discount + transport + loading
    if min(discount, transport, loading) < 0 or total < 0 or discount > goods:
        raise PostingError("Check discount, vehicle rent and load/unload.")
    pending = any(not l.has_rate for l in lines)
    if pending and mode == "cash":
        raise PostingError("A cash purchase needs a rate on every line.")
    paid, money_rows = _money_side(b, party, mode, total, paid, we_pay=True)
    v = b.new_voucher(K.PURCHASE, party=party, mode=mode, goods_total=goods, discount=discount, transport=transport,
                      loading=loading, total=total, paid=paid, rate_pending=pending, **extra, **v_args)
    # Landed cost: rent and unloading are part of what the paddy cost us.
    for l, share in zip(lines, _spread(transport + loading - discount, lines)):
        l.cost = l.amount + share
        if l.cost < 0:
            raise PostingError(f"{l.product.name}: discount is bigger than its price.")
        b.move(v, l.product, l.godown, l.bags, l.kg, l.cost)
    b.ledger(v, [(b.sys[R.STOCK], total, ZERO, "Purchase")] + money_rows)
    return b.finish(v, lines)


def _sale(b, v_args, *, lines, party=None, mode="credit", discount=0, transport=0, loading=0, paid=0, **extra):
    _need(lines)
    discount, transport, loading, paid = m2(discount), m2(transport), m2(loading), m2(paid)
    goods = sum(l.amount for l in lines)
    total = goods - discount + transport + loading
    if min(discount, transport, loading) < 0 or discount > goods:
        raise PostingError("Check discount, vehicle rent and load/unload.")
    paid, money_rows = _money_side(b, party, mode, total, paid, we_pay=False)
    v = b.new_voucher(K.SALE, party=party, mode=mode, goods_total=goods, discount=discount, transport=transport,
                      loading=loading, total=total, paid=paid, **extra, **v_args)
    cost = _issue(b, v, lines)
    b.ledger(v, money_rows + [
        (b.sys[R.DISCOUNT_GIVEN], discount, ZERO, "Discount"), (b.sys[R.SALES], ZERO, goods, "Sale"),
        (b.sys[R.TRANSPORT], ZERO, transport, "Vehicle rent"), (b.sys[R.LOADING], ZERO, loading, "Load / unload"),
        (b.sys[R.COGS], cost, ZERO, "Cost of goods sold"), (b.sys[R.STOCK], ZERO, cost, "Sale")])
    return b.finish(v, lines)


def _issue(b, v, lines):
    total = ZERO
    for l in lines:
        l.cost = b.issue_value(l.product.pk, l.kg)
        b.move(v, l.product, l.godown, -l.bags, -l.kg, -l.cost)
        total += l.cost
    return total


def real_kg(line):
    """Weight in kg. A product whose unit is the bag keeps its number of bags in `kg`."""
    unit = line.product.unit.name.strip().lower() if line.product.unit_id else "kg"
    if unit not in ("bag", "bags", "বস্তা", "ব্যাগ") or not line.bag_kg:
        return line.kg
    weight = line.kg * line.bag_kg
    whole = weight.quantize(Decimal("1"))
    return whole if abs(weight - whole) <= line.bag_kg * Decimal("0.0005") else weight


def _production(b, v_args, *, inputs, outputs, extra_cost=0, dryer_no="", accept_difference=False, need_profit=False, **extra):
    _need(inputs)
    _need(outputs)
    dryer_no = dryer_no.strip()
    if dryer_no:
        same = Voucher.objects.filter(company=b.company, kind=K.PRODUCTION, dryer_no=dryer_no, status="posted")
        if v_args.get("voucher"):
            same = same.exclude(pk=v_args["voucher"].pk)
        if same.exists():
            raise PostingError(f"Dryer no. {dryer_no} was already entered (production no. {same.first().number}).")
    goods = lambda ls: sum(real_kg(l) for l in ls if not l.product.category.is_bag)
    slack = sum(l.bag_kg for l in [*inputs, *outputs]) * Decimal("0.0005")   # bag counts are stored with 3 decimals
    if goods(outputs) > goods(inputs) + slack:
        raise PostingError(f"Output is {goods(outputs):,.3f} kg but input is only {goods(inputs):,.3f} kg. Check the bags.")
    extra_cost = m2(extra_cost)
    v = b.new_voucher(K.PRODUCTION, dryer_no=dryer_no, extra_cost=extra_cost, **extra, **v_args)
    cost = _issue(b, v, inputs) + extra_cost
    rated = sum(l.amount for l in outputs if l.has_rate)
    auto = [l for l in outputs if not l.has_rate]
    if need_profit and auto:   # profit is real only when every output has its own rate
        raise PostingError(f"Enter the rate for {auto[0].product.name}.")
    if auto:
        rest = cost - rated
        if rest < 0:
            raise PostingError("By-product value is more than the total cost. Check the by-product rates.")
        for l, part in zip(auto, _spread(rest, auto)):
            l.amount, l.rate_kg, l.is_main = part, part / l.kg, True   # cost worked out, not typed
            l.mon_rate = l.rate_kg * b.settings.mon_kg
    made = sum(l.amount for l in outputs)
    gap = made - cost
    limit = b.settings.output_rate_diff_pct
    if need_profit:
        if gap <= 0:
            raise PostingError(f"Output amount {made:,.2f} must be bigger than input amount {cost:,.2f}.")
    elif cost and abs(gap) * 100 > cost * limit and not accept_difference:
        raise PostingError(
            f"Output value differs from cost by {abs(gap):,.2f} ({abs(gap) * 100 / cost:.1f}%). "
            f"The limit is {limit}%. Check the rates.")
    for l in outputs:
        l.cost = l.amount
        b.move(v, l.product, l.godown, l.bags, l.kg, l.amount)
    v.goods_total, v.total = cost, made
    v.save(update_fields=["goods_total", "total"])
    used = cost - extra_cost
    b.ledger(v, [
        (b.sys[R.STOCK], made, ZERO, "Production output"), (b.sys[R.STOCK], ZERO, used, "Production input"),
        (b.sys[R.PRODUCTION_COST], ZERO, extra_cost, "Milling cost added to rice"),
        (b.sys[R.PRODUCTION_DIFF], -gap if gap < 0 else ZERO, gap if gap > 0 else ZERO, "Production difference")])
    return b.finish(v, list(inputs) + list(outputs))


def _cash(b, v_args, kind, *, party, amount, other=None, comment=""):
    amount, cash = m2(amount), other.pk if other else b.sys[R.CASH]
    if amount <= 0:
        raise PostingError("Enter an amount greater than zero.")
    if party.pk == cash:
        raise PostingError("Choose two different accounts.")
    if b.sys[R.STOCK] in (party.pk, cash):
        raise PostingError("Stock changes only through goods entries.")
    v = b.new_voucher(kind, party=party, other_account=other, total=amount, paid=amount, mode="cash", comment=comment, **v_args)
    dr, cr = (cash, party.pk) if kind == K.RECEIVE else (party.pk, cash)
    note = comment or v.get_kind_display()
    b.ledger(v, [(dr, amount, ZERO, note), (cr, ZERO, amount, note)])
    return b.finish(v)


def _godown_transfer(b, v_args, *, lines, to_godown, comment=""):
    _need(lines)
    v = b.new_voucher(K.GODOWN_TRANSFER, comment=comment, **v_args)
    for l in lines:
        if l.godown.pk == to_godown.pk:
            raise PostingError("From and To godown are the same.")
        moved = b.move(v, l.product, l.godown, -l.bags, -l.kg, ZERO, only_place=True)
        b.move(v, l.product, to_godown, -moved, l.kg, ZERO, only_place=True)
        l.note = "To " + to_godown.name
    return b.finish(v, lines)


def _rate_fix(b, v_args, *, purchase, rates, comment=""):
    """rates: {purchase line id: mon rate}. Adds the missing value once."""
    if purchase.kind != K.PURCHASE or purchase.status != "posted" or not purchase.rate_pending:
        raise PostingError("This purchase is not waiting for a rate.")
    pending = [l for l in purchase.lines.select_related("product") if l.rate_kg == 0]
    added = to_stock = ZERO
    v = b.new_voucher(K.RATE_FIX, party=purchase.party, related=purchase, comment=comment, **v_args)
    for l in pending:
        rate = Decimal(rates.get(l.pk) or 0)
        if rate <= 0:
            raise PostingError(f"{l.product.name}: enter the rate.")
        unit = l.product.unit.name.strip().lower() if l.product.unit_id else "kg"
        weight = l.bags * l.bag_kg if unit in ("bag", "bags", "বস্তা", "ব্যাগ") and l.bag_kg else l.kg
        l.amount = m2(weight * rate / b.settings.mon_kg)
        l.mon_rate, l.rate_kg = rate4(rate), rate6(l.amount / l.kg)
        l.cost += l.amount
        l.rate_fixed = True
        added += l.amount
        # Paddy already used cannot take value back into stock: that share is cost.
        row = b.cost_row(l.product_id)
        here = min(row.kg, l.kg)
        part = m2(l.amount * here / l.kg)
        to_stock += part
        if part:
            b.move(v, l.product, l.godown, ZERO, ZERO, part)
        l.save()
    b.ledger(v, [
        (b.sys[R.STOCK], to_stock, ZERO, "Rate fixed"),
        (b.sys[R.STOCK_DIFF], added - to_stock, ZERO, "Rate fixed after paddy was used"),
        (purchase.party_id, ZERO, added, f"Rate fixed, purchase no. {purchase.number}")])
    purchase.goods_total += added
    purchase.total += added
    purchase.rate_pending = False
    purchase.save(update_fields=["goods_total", "total", "rate_pending"])
    v.goods_total = v.total = added
    v.save(update_fields=["goods_total", "total"])
    return b.finish(v)


RULES = {
    K.OPEN_BALANCE: _opening_balance, K.OPEN_STOCK: _opening_stock, K.PURCHASE: _purchase, K.SALE: _sale,
    K.PRODUCTION: _production, K.GODOWN_TRANSFER: _godown_transfer, K.RATE_FIX: _rate_fix,
    K.RECEIVE: lambda b, a, **d: _cash(b, a, K.RECEIVE, **d),
    K.PAYMENT: lambda b, a, **d: _cash(b, a, K.PAYMENT, **d),
    K.TRANSFER: lambda b, a, **d: _cash(b, a, K.TRANSFER, **d),
}


def _same_company(company, data):
    """Last guard: nothing from another company can enter these books."""
    for value in data.values():
        for item in value if isinstance(value, (list, tuple)) else (value,):
            for obj in (item, getattr(item, "product", None), getattr(item, "godown", None)):
                if getattr(obj, "company_id", company.pk) != company.pk:
                    raise PostingError("This record belongs to another company.")


@transaction.atomic
def post(company, user, kind, token, **data):
    b = Books(company, user)
    _same_company(company, data)
    done = existing(company, token)
    return done or RULES[kind](b, {"token": token}, **data)


def _guard(b, voucher, action):
    if voucher.status != "posted":
        raise PostingError("This entry is already cancelled.")
    if voucher.kind == K.PURCHASE and voucher.followups.filter(kind=K.RATE_FIX, status="posted").exists():
        raise PostingError("The rate of this purchase was fixed later. Cancel the rate fixing first.")
    if action == "edit" and voucher.kind == K.RATE_FIX:
        raise PostingError("Cancel the rate fixing and enter it again.")


def is_open(settings_row, voucher):
    return voucher.kind in OPENING_KINDS or voucher.date == settings_row.business_date


@transaction.atomic
def edit(company, user, voucher_id, revision, **data):
    b = Books(company, user)
    _same_company(company, data)
    v = Voucher.objects.select_for_update().get(company=company, pk=voucher_id)
    _guard(b, v, "edit")
    if not is_open(b.settings, v):
        raise PostingError("This day is closed. A manager can cancel the entry; then enter it again.")
    if v.revision != revision:
        raise PostingError("Another user changed this entry. Open it again to see the new values.")
    b.keep_revision(v, "edit")
    b.editing = True
    b.undo(v, v.date)
    b.editing = False
    v.lines.all().delete()
    v.revision += 1
    v.authorized_at, v.authorized_by_username = None, ""
    v = RULES[v.kind](b, {"token": v.token, "voucher": v}, **data)
    b.check_after_edit(v)
    return v


@transaction.atomic
def cancel(company, user, voucher_id, reason, may_change_closed_day=False):
    b = Books(company, user)
    v = Voucher.objects.select_for_update().get(company=company, pk=voucher_id)
    _guard(b, v, "cancel")
    if not (reason or "").strip():
        raise PostingError("Write why this entry is cancelled.")
    open_day = is_open(b.settings, v)
    if not open_day and not may_change_closed_day:
        raise PostingError("This day is closed. Only a manager can cancel it.")
    b.keep_revision(v, "cancel")
    b.undo(v, v.date if open_day else b.settings.business_date)
    if v.kind == K.RATE_FIX:
        p = v.related
        for l in p.lines.all():
            if l.rate_fixed:
                l.cost -= l.amount
                l.amount = l.mon_rate = l.rate_kg = ZERO
                l.rate_fixed = False
                l.save()
        p.goods_total -= v.total
        p.total -= v.total
        p.rate_pending = True
        p.save(update_fields=["goods_total", "total", "rate_pending"])
    v.status, v.cancel_reason = "cancelled", reason.strip()[:255]
    v.cancelled_by_username, v.cancelled_at = user.get_username(), timezone.now()
    v.save()
    return v


@transaction.atomic
def close_day(company, user, next_date):
    """Day End: older entries are locked and the books move to next_date."""
    b = Books(company, user)
    if next_date <= b.settings.business_date:
        raise PostingError("The new date must be after the current business date.")
    problems = verify(company)
    if problems:
        raise PostingError("The books do not balance: " + "; ".join(problems))
    b.settings.business_date, b.settings.updated_by_username = next_date, user.get_username()
    b.settings.save()


def verify(company):
    """Compare every running total with the entries behind it."""
    from django.db.models import Sum
    problems = []
    total = lambda qs, f: qs.aggregate(x=Sum(f))["x"] or ZERO
    entries = LedgerEntry.objects.filter(company=company)
    if total(entries, "debit") != total(entries, "credit"):
        problems.append("total debit and credit differ")
    real = {r["account"]: (r["d"] or ZERO) - (r["c"] or ZERO)
            for r in entries.values("account").annotate(d=Sum("debit"), c=Sum("credit"))}
    kept = dict(AccountBalance.objects.filter(company=company).values_list("account", "balance"))
    if any(kept.get(a, ZERO) != real.get(a, ZERO) for a in kept.keys() | real.keys()):
        problems.append("an account balance differs from its ledger")
    stock = {r["product"]: (r["k"] or ZERO, r["v"] or ZERO)
             for r in StockEntry.objects.filter(company=company).values("product").annotate(k=Sum("kg"), v=Sum("value"))}
    cost = {c.product_id: (c.kg, c.value) for c in StockCost.objects.filter(company=company)}
    if any(cost.get(p, (ZERO, ZERO)) != stock.get(p, (ZERO, ZERO)) for p in cost.keys() | stock.keys()):
        problems.append("a stock total differs from its movements")
    places = {r["product"]: r["k"] for r in StockPosition.objects.filter(company=company).values("product").annotate(k=Sum("kg"))}
    if any(places.get(p, ZERO) != c[0] for p, c in cost.items()):
        problems.append("godown stock differs from total stock")
    account = SystemAccount.objects.filter(company=company, role=R.STOCK).values_list("account", flat=True).first()
    if account and kept.get(account, ZERO) != sum((c[1] for c in cost.values()), ZERO):
        problems.append("stock value differs from the stock account")
    return problems
