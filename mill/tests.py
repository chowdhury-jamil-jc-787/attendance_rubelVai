import threading
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, TransactionTestCase

from companies.models import Company, MasterCategory, MasterGodown, MasterProduct, MasterUnit
from erp_accounting.models import AccountInformation, AccountSubHead

from .models import AccountBalance, LedgerEntry, StockCost, StockPosition, SystemAccount, Voucher
from .posting import Line, PostingError, cancel, close_day, edit, post, verify
from .setup import prepare_company

K = Voucher.Kind


class Base:
    def make(self):
        self.user = get_user_model().objects.create_superuser("boss", "b@x.com", "x")
        self.co = Company.objects.create(name="Demo Mill", code="DM", slug="demo")
        prepare_company(self.co, self.user)
        unit = MasterUnit.objects.create(company=self.co, name="Kg", symbol="kg")
        cat = lambda n, **k: MasterCategory.objects.get_or_create(company=self.co, name=n)[0]
        paddy, rice, by = cat("Paddy"), cat("Rice"), cat("By product")
        mk = lambda n, c, bag: MasterProduct.objects.create(company=self.co, name=n, code=n, category=c, unit=unit, bag_size=bag)
        self.paddy, self.rice = mk("29 Paddy", paddy, 75), mk("Haski 29 Rice", rice, 25)
        self.khud, self.bran = mk("Diamond Khud", by, 50), mk("Bran", by, 50)
        self.g1 = MasterGodown.objects.create(company=self.co, number="1", name="Godown 1")
        self.g2 = MasterGodown.objects.create(company=self.co, number="2", name="Godown 2")
        self.sup = self.party("Rahim", "SU")
        self.cus = self.party("Karim", "WC")
        self.n = 0

    def party(self, name, short):
        sub = AccountSubHead.objects.get(company=self.co, short_name=short)
        a = AccountInformation(company=self.co, subhead=sub, name=name)
        a.save()
        return a

    def do(self, kind, **data):
        self.n += 1
        return post(self.co, self.user, kind, f"t{self.n}", **data)

    def bal(self, who):
        pk = who.pk if hasattr(who, "pk") else SystemAccount.objects.get(company=self.co, role=who).account_id
        row = AccountBalance.objects.filter(account_id=pk).first()
        return row.balance if row else D(0)

    def buy(self, mon, rate, party=None, godown=None, **kw):
        return self.do(K.PURCHASE, lines=[Line(self.paddy, godown or self.g1, "in", kg=mon * 40, bags=mon, rate=rate)],
                       party=party or self.sup, **kw)

    def ok(self):
        self.assertEqual(verify(self.co), [])


class EngineTests(Base, TestCase):
    setUp = Base.make

    def test_full_cycle_and_profit(self):
        self.do(K.OPEN_BALANCE, party=AccountInformation.objects.get(mill_ledger=None, name="Cash in hand"), amount=500000, side="dr")
        self.buy(100, 1200, transport=2000)
        self.assertEqual(self.bal(self.sup), D("-122000"))
        self.assertEqual(self.bal("stock"), D("122000"))
        p = self.do(K.PRODUCTION, dryer_no="11720", extra_cost=6000,
                    inputs=[Line(self.paddy, self.g1, "out", kg=4000)],
                    outputs=[Line(self.rice, self.g1, "in", kg=2600, is_main=True),
                             Line(self.bran, self.g1, "in", kg=600, rate=30, rate_per="kg")])
        self.assertEqual(p.lines.get(product=self.rice).cost, D("110000"))   # 122000+6000-18000
        self.do(K.SALE, party=self.cus, lines=[Line(self.rice, self.g1, "out", kg=1600, rate=2000)])
        self.do(K.PAYMENT, party=self.sup, amount=50000)
        self.do(K.RECEIVE, party=self.cus, amount=60000)
        self.assertEqual(self.bal(self.cus), D("20000"))
        self.assertEqual(self.bal("cash"), D("510000"))
        self.assertEqual(self.bal("cogs"), D("67692.31"))
        self.assertEqual(self.bal("stock"), D("60307.69"))
        self.ok()

    def test_two_products_average(self):
        self.buy(100, 1000)
        self.buy(100, 1200, godown=self.g2)
        c = StockCost.objects.get(product=self.paddy)
        self.assertEqual((c.kg, c.value), (D("8000"), D("220000")))
        v = self.do(K.SALE, mode="cash", lines=[Line(self.paddy, self.g1, "out", kg=4000, rate=1300)])
        self.assertEqual(v.lines.get().cost, D("110000"))
        self.ok()

    def test_cannot_oversell_and_nothing_is_saved(self):
        self.buy(10, 1000)
        before = LedgerEntry.objects.count(), Voucher.objects.count()
        with self.assertRaises(PostingError):
            self.do(K.SALE, party=self.cus, lines=[Line(self.paddy, self.g1, "out", kg=401, rate=1)])
        with self.assertRaises(PostingError):   # other godown is empty
            self.do(K.SALE, party=self.cus, lines=[Line(self.paddy, self.g2, "out", kg=1, rate=1)])
        self.assertEqual(before, (LedgerEntry.objects.count(), Voucher.objects.count()))
        self.ok()

    def test_same_token_posts_once(self):
        args = dict(lines=[Line(self.paddy, self.g1, "in", kg=40, rate=1000)], party=self.sup)
        a = post(self.co, self.user, K.PURCHASE, "same", **args)
        b = post(self.co, self.user, K.PURCHASE, "same", **args)
        self.assertEqual(a.pk, b.pk)
        self.assertEqual(self.bal(self.sup), D("-1000"))

    def test_edit_and_cancel(self):
        v = self.buy(10, 1000)
        edit(self.co, self.user, v.pk, 1, lines=[Line(self.paddy, self.g1, "in", kg=800, rate=1100)], party=self.cus)
        self.assertEqual((self.bal(self.sup), self.bal(self.cus)), (D(0), D("-22000")))
        with self.assertRaises(PostingError):
            edit(self.co, self.user, v.pk, 1, lines=[Line(self.paddy, self.g1, "in", kg=1, rate=1)], party=self.sup)
        cancel(self.co, self.user, v.pk, "wrong")
        self.assertEqual((self.bal(self.cus), self.bal("stock")), (D(0), D(0)))
        self.assertEqual(v.revisions.count(), 2)
        self.ok()

    def test_cancel_blocked_when_goods_used(self):
        v = self.buy(10, 1000)
        self.do(K.SALE, mode="cash", lines=[Line(self.paddy, self.g1, "out", kg=100, rate=1000)])
        with self.assertRaises(PostingError):
            cancel(self.co, self.user, v.pk, "x")
        self.ok()

    def test_cancel_purchase_keeps_books_balanced_with_mixed_rates(self):
        a = self.buy(10, 1000)
        self.buy(10, 2000)
        self.do(K.SALE, mode="cash", lines=[Line(self.paddy, self.g1, "out", kg=400, rate=1000)])
        cancel(self.co, self.user, a.pk, "wrong")
        self.assertEqual(StockCost.objects.get(product=self.paddy).kg, 0)
        self.assertEqual(self.bal("stock"), 0)
        self.ok()

    def test_rate_fix_before_and_after_use(self):
        v = self.buy(100, None)
        self.assertTrue(v.rate_pending)
        self.assertEqual(self.bal(self.sup), 0)
        self.do(K.SALE, mode="cash", lines=[Line(self.paddy, self.g1, "out", kg=1000, rate=1000)])
        f = self.do(K.RATE_FIX, purchase=v, rates={v.lines.get().pk: 1000})
        self.assertEqual(self.bal(self.sup), D("-100000"))
        self.assertEqual((self.bal("stock"), self.bal("stock_diff")), (D("75000"), D("25000")))
        self.ok()
        with self.assertRaises(PostingError):
            cancel(self.co, self.user, v.pk, "x")
        cancel(self.co, self.user, f.pk, "wrong rate")
        v.refresh_from_db()
        self.assertTrue(v.rate_pending)
        self.assertEqual((self.bal(self.sup), self.bal("stock"), self.bal("stock_diff")), (0, 0, 0))
        self.do(K.RATE_FIX, purchase=v, rates={v.lines.get().pk: 1100})
        self.assertEqual(self.bal(self.sup), D("-110000"))
        self.ok()

    def slip(self, **kw):
        """The mill's own paper slip, dryer 11720."""
        args = dict(dryer_no="11720", inputs=[Line(self.paddy, self.g1, "out", kg=32000)], outputs=[
            Line(self.rice, self.g1, "in", bags=700, bag_kg=25, is_main=True),
            Line(self.khud, self.g1, "in", bags=40, bag_kg=50, rate=40, rate_per="kg"),
            Line(self.bran, self.g1, "in", kg=2000, rate=30, rate_per="kg")])
        args.update(kw)
        return self.do(K.PRODUCTION, **args)

    def test_production_slip_rules(self):
        self.buy(1000, 1150)
        v = self.slip()
        rice = v.lines.get(product=self.rice)
        self.assertEqual((rice.kg, rice.cost), (D("17500"), D("780000")))    # 920000-80000-60000
        with self.assertRaisesMessage(PostingError, "11720"):
            self.slip()
        with self.assertRaisesMessage(PostingError, "Output is"):
            self.slip(dryer_no="1", outputs=[Line(self.rice, self.g1, "in", bags=700, bag_kg=50)], inputs=[Line(self.paddy, self.g1, "out", kg=8000)])
        self.assertTrue(rice.is_main)
        cancel(self.co, self.user, v.pk, "wrong")
        self.assertEqual(self.bal("stock"), D("1150000"))
        self.slip()
        self.ok()

    def test_edit_after_part_was_sold(self):
        self.buy(1000, 1150)
        v = self.slip()
        self.do(K.SALE, mode="cash", lines=[Line(self.rice, self.g1, "out", kg=10000, rate=2000)])
        new = lambda bags: dict(dryer_no="11720", inputs=[Line(self.paddy, self.g1, "out", kg=32000)], outputs=[
            Line(self.rice, self.g1, "in", bags=bags, bag_kg=25), Line(self.khud, self.g1, "in", kg=1500, rate=40, rate_per="kg")])
        with self.assertRaisesMessage(PostingError, "short"):
            edit(self.co, self.user, v.pk, 1, **new(300))
        self.ok()
        edit(self.co, self.user, v.pk, 1, **new(690))
        self.assertEqual(StockCost.objects.get(product=self.rice).kg, 7250)
        self.ok()
        edit(self.co, self.user, v.pk, 2, **new(400))     # exactly what was sold: no value may stay behind
        c = StockCost.objects.get(product=self.rice)
        self.assertEqual((c.kg, c.value), (0, 0))
        self.ok()

    def test_production_typed_rates_go_to_profit(self):
        self.buy(1000, 1000)
        out = [Line(self.rice, self.g1, "in", kg=20000, rate="40.5", rate_per="kg")]
        with self.assertRaisesMessage(PostingError, "limit"):
            self.slip(outputs=[Line(self.rice, self.g1, "in", kg=20000, rate=60, rate_per="kg")])
        self.slip(outputs=out)
        self.assertEqual(self.bal("production_diff"), D("-10000"))
        self.ok()

    def test_godown_transfer_keeps_value(self):
        self.buy(10, 1000)
        self.do(K.GODOWN_TRANSFER, lines=[Line(self.paddy, self.g1, "out", kg=150)], to_godown=self.g2)
        self.assertEqual(StockPosition.objects.get(godown=self.g2).kg, 150)
        self.assertEqual(self.bal("stock"), 10000)
        self.ok()

    def test_closed_day(self):
        v = self.buy(10, 1000)
        close_day(self.co, self.user, self.co.mill_settings.business_date + timedelta(days=1))
        with self.assertRaises(PostingError):
            edit(self.co, self.user, v.pk, 1, lines=[Line(self.paddy, self.g1, "in", kg=1, rate=1)], party=self.sup)
        with self.assertRaises(PostingError):
            cancel(self.co, self.user, v.pk, "x")
        cancel(self.co, self.user, v.pk, "x", may_change_closed_day=True)
        self.assertEqual(LedgerEntry.objects.filter(is_reversal=True, date__gt=v.date).count(), 2)
        self.ok()

    def test_other_company_is_refused(self):
        other = Company.objects.create(name="Other", code="OT", slug="other")
        prepare_company(other, self.user)
        with self.assertRaisesMessage(PostingError, "another company"):
            post(other, self.user, K.PURCHASE, "z", party=None, mode="cash", lines=[Line(self.paddy, self.g1, "in", kg=1, rate=1)])

    def test_random_work_always_balances(self):
        import random
        r = random.Random(7)
        self.buy(500, 1100)
        made = []
        for i in range(260):
            try:
                pick = r.random()
                kg = D(r.randint(1, 90000)) / 100
                if pick < .3:
                    made.append(self.buy(r.randint(1, 60), r.choice([None, 999, D("1033.33")]), transport=r.randint(0, 99)))
                elif pick < .55:
                    made.append(self.do(K.SALE, party=self.cus, discount=1, paid=5, lines=[Line(self.paddy, self.g1, "out", kg=kg, rate=1234)]))
                elif pick < .7:
                    made.append(self.do(K.PRODUCTION, inputs=[Line(self.paddy, self.g1, "out", kg=kg)], outputs=[Line(self.rice, self.g1, "in", kg=kg * D(".6")), Line(self.khud, self.g1, "in", kg=kg * D(".1"))]))
                elif pick < .8:
                    w = r.choice(made)
                    w.refresh_from_db()
                    if w.kind == "purchase":
                        made.append(self.do(K.RATE_FIX, purchase=w, rates={l.pk: 1050 for l in w.lines.all()}))
                elif pick < .9:
                    w = r.choice(made)
                    w.refresh_from_db()
                    if w.kind == "purchase":
                        edit(self.co, self.user, w.pk, w.revision, party=self.sup, lines=[Line(self.paddy, self.g1, "in", kg=r.randint(1, 3000), rate=1111)])
                elif made:
                    cancel(self.co, self.user, r.choice(made).pk, "test")
            except PostingError:
                pass
        self.ok()


class TwoUsersTests(Base, TransactionTestCase):
    setUp = Base.make

    def test_two_users_cannot_sell_the_same_bags(self):
        self.buy(10, 1000)
        results = []

        def sell(i):
            try:
                post(self.co, self.user, K.SALE, f"c{i}", party=self.cus, lines=[Line(self.paddy, self.g1, "out", kg=300, rate=1000)])
                results.append("sold")
            except PostingError:
                results.append("refused")
            finally:
                connection.close()

        threads = [threading.Thread(target=sell, args=(i,)) for i in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual((results.count("sold"), results.count("refused")), (1, 5))
        self.ok()


class BagTests(Base, TestCase):
    def setUp(self):
        self.make()

    def bags(self, product):
        places = sum(p.bags for p in StockPosition.objects.filter(product=product))
        self.assertEqual(places, StockCost.objects.get(product=product).bags)
        return places

    def test_bags_stay_right_after_an_edit_and_a_transfer(self):
        self.do(K.PURCHASE, party=self.sup, mode="credit", lines=[Line(self.paddy, self.g1, "in", bags=100, bag_kg=75, rate=1200)])
        slip = lambda n: dict(dryer_no="5", inputs=[Line(self.paddy, self.g1, "out", kg=6000)],
                              outputs=[Line(self.rice, self.g1, "in", bags=n, bag_kg=25)])
        v = self.do(K.PRODUCTION, **slip(160))
        self.assertEqual((self.bags(self.paddy), self.bags(self.rice)), (20, 160))   # 6,000 of 7,500 kg = 80 bags
        self.do(K.SALE, party=self.cus, mode="credit", lines=[Line(self.rice, self.g1, "out", bags=60, bag_kg=25, rate=2000)])
        self.do(K.GODOWN_TRANSFER, to_godown=self.g2, lines=[Line(self.rice, self.g1, "out", bags=40, bag_kg=25)])
        edit(self.co, self.user, v.pk, 1, **slip(150))
        self.assertEqual((self.bags(self.paddy), self.bags(self.rice)), (20, 90))


class ScreenTests(Base, TestCase):
    PAGES = ("home", "purchase", "purchase_new", "sale", "sale_new", "production", "production_new", "cash", "cash_new", "rate_fixing",
             "godown_transfer", "entries", "stock", "accounts", "day_end", "setup", "masters", "open_balance",
             "open_stock", "reports", "banks")
    OLD_REPORTS = ("profit", "balance", "stock_report", "production_report", "changes", "statement", "final_account", "product_profit",
                   "serial_profit")

    def setUp(self):
        self.make()
        self.client.force_login(self.user)

    def url(self, name, *args):
        from django.urls import reverse
        return reverse(f"companies:mill_{name}", args=[self.co.slug, *args])

    def send(self, kind, **data):
        return self.client.post(self.url("save", kind), data, content_type="application/json")

    def purchase(self, **kw):
        line = {"product": self.paddy.pk, "godown": self.g1.pk, "bags": "10", "bag_kg": "75", "rate": "1,200", "rate_per": "mon"}
        return self.send("purchase", **{"token": "w1", "party": self.sup.pk, "mode": "credit", "lines": [line], **kw})

    def staff(self, actions):
        from companies.models import CompanyMembership, CompanyRole
        user = get_user_model().objects.create_user("staff" + "".join(actions), password="x")
        role = CompanyRole.objects.create(company=self.co, name="R" + "".join(actions), code="r" + "".join(actions),
                                          permissions=["workspace.view"], module_permissions={"rice-mill": actions})
        CompanyMembership.objects.create(company=self.co, user=user, role=role)
        self.client.force_login(user)

    def test_every_page_opens_empty_and_with_data(self):
        for name in self.PAGES:
            self.assertEqual(self.client.get(self.url(name)).status_code, 200, name)
        pk = self.purchase().json()["id"]
        for name in self.PAGES:
            self.assertEqual(self.client.get(self.url(name)).status_code, 200, name)
        for address in (self.url("entry", pk), self.url("print", pk), self.url("print", pk) + "?as=challan",
                        self.url("purchase_new") + f"?edit={pk}", self.url("product_ledger", self.paddy.pk),
                        self.url("account_ledger", self.sup.pk), self.url("lookup", "party"), self.url("lookup", "product")):
            self.assertEqual(self.client.get(address).status_code, 200, address)
        self.assertEqual(self.bal(self.sup), D("-22500"))

    def test_every_report_in_every_view_and_language(self):
        from .reports import BY_KEY, VIEWS
        self.purchase()
        self.send("sale", token="r1", mode="cash", lines=[
            {"product": self.paddy.pk, "godown": self.g1.pk, "kg": "400", "rate": "1500", "rate_per": "mon"}])
        pick = {"account": self.sup.pk, "product": self.paddy.pk}
        for lang in ("en", "bn"):
            self.client.cookies["mill_lang"] = lang
            for key, (_, filters) in BY_KEY.items():
                address = self.url("report", key)
                self.assertEqual(self.client.get(address).status_code, 200, key)
                views = next((VIEWS[f] for f in filters if f.startswith("view")), ((None, None),))
                name = next((f for f in filters if f.startswith("view")), "")
                for value, _label in views:
                    query = {k: v for k, v in pick.items() if k in filters}
                    if value:
                        query[name] = value
                    r = self.client.get(address, query)
                    self.assertContains(r, "rp-table", msg_prefix=f"{key} {value} {lang}")
        self.assertEqual(self.client.get(self.url("report", "nothing")).status_code, 404)
        for name in self.OLD_REPORTS:
            self.assertEqual(self.client.get(self.url(name)).status_code, 302, name)

    def test_report_figures(self):
        from .reports import BUILD, read_filters
        from .views import day
        self.purchase()   # 750 kg of paddy at 1,200 a mon on credit
        self.send("sale", token="r2", mode="cash", lines=[
            {"product": self.paddy.pk, "godown": self.g1.pk, "kg": "400", "rate": "1500", "rate_per": "mon"}])
        today = self.co.mill_settings.business_date
        def total(key, **params):
            return BUILD[key](self.co, read_filters(params, today, day))["tables"][0]["rows"][-1]["cells"]
        self.assertEqual(total("stock")[-1], "10,500.00")                       # 350 kg left at cost
        self.assertEqual(total("account-statement", account=str(self.sup.pk))[5], "-22,500.00")
        self.assertEqual(total("cash-book")[-1], "15,000.00")
        self.assertEqual(total("final-account")[-1], "15,000.00")
        self.assertEqual(total("profit-loss")[-1], "3,000.00")
        self.assertEqual(total("product-profit")[-1], "3,000.00")
        self.assertEqual(total("inventory", mode="purchase")[-1], "22,500.00")
        self.assertEqual(total("interest", account=str(self.sup.pk), rate="3")[-1], "-22.50")

    def test_account_box_searches_every_column(self):
        AccountInformation.objects.filter(pk=self.sup.pk).update(father_or_proprietor="Bhaveshwar Sarkar", village_town="Golna Bazar",
                                                                manual_account_number="7788")
        def found(q):
            return [i["id"] for i in self.client.get(self.url("lookup", "party"), {"q": q}).json()["items"]]
        a = AccountInformation.objects.get(pk=self.sup.pk)
        for q in (a.name, "bhaveshwar", "golna", a.account_number, "7788", a.subhead.name, "bhaveshwar golna"):
            self.assertIn(self.sup.pk, found(q), q)
        self.assertEqual(found("bhaveshwar nowhere"), [])
        auto = SystemAccount.objects.get(company=self.co, role="sales").account
        self.assertNotIn(auto.pk, found(auto.name))
        report = self.client.get(self.url("lookup", "party"), {"q": auto.name, "all": 1}).json()["items"]
        self.assertIn(auto.pk, [i["id"] for i in report])
        item = self.client.get(self.url("lookup", "party"), {"q": "golna"}).json()["items"][0]
        self.assertEqual((item["prop"], item["place"], item["no"]), ("Bhaveshwar Sarkar", "Golna Bazar", a.account_number))

    def test_bad_input_is_a_message_not_a_crash(self):
        for bad in ({"lines": []}, {"lines": "x"}, {"party": "zz"}, {"discount": "abc"}, {"discount": "NaN"}, {"paid": "1e99"},
                    {"lines": [{"product": self.paddy.pk, "godown": self.g1.pk, "kg": "-5", "rate": "1"}]},
                    {"lines": [{"product": 999999, "godown": self.g1.pk, "kg": "5"}]}):
            r = self.purchase(**bad)
            self.assertEqual((r.status_code, r.json()["ok"]), (400, False), bad)
        self.assertEqual(Voucher.objects.count(), 0)

    def test_roles(self):
        pk = self.purchase().json()["id"]
        self.staff(["view"])
        self.assertEqual(self.client.get(self.url("stock")).status_code, 200)
        self.assertEqual(self.client.get(self.url("purchase")).status_code, 200)
        self.assertEqual(self.client.get(self.url("purchase_new")).status_code, 403)
        self.assertEqual(self.purchase(token="w2").status_code, 403)
        self.assertEqual(self.client.post(self.url("entry_cancel", pk), {"reason": "x"}).status_code, 403)
        self.staff(["view", "create"])
        self.assertEqual(self.purchase(token="w3").status_code, 200)
        self.assertEqual(self.purchase(id=pk, revision=1).status_code, 403)
        self.assertEqual(self.client.get(self.url("day_end")).status_code, 403)

    def test_other_company_cannot_be_opened(self):
        pk = self.purchase().json()["id"]
        self.staff(["view", "create", "edit", "delete"])
        other = Company.objects.create(name="Other", code="OT", slug="other")
        prepare_company(other, self.user)
        from django.urls import reverse
        self.assertEqual(self.client.get(reverse("companies:mill_home", args=["other"])).status_code, 404)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("companies:mill_entry", args=["other", pk])).status_code, 404)

    def test_day_end_and_reports_agree(self):
        self.purchase()
        self.send("sale", token="w5", mode="cash", lines=[
            {"product": self.paddy.pk, "godown": self.g1.pk, "kg": "400", "rate": "1500", "rate_per": "mon"}])
        today = self.co.mill_settings.business_date
        from .queries import balance_sheet, profit_loss
        self.assertEqual(profit_loss(self.co, today, today)["net"], D("3000"))
        sheet = balance_sheet(self.co, today)
        self.assertTrue(sheet["balanced"])
        self.assertEqual(sheet["profit"], D("3000"))
        day = {"closing": today.isoformat(), "next": (today + timedelta(days=1)).isoformat()}
        self.assertEqual(self.client.post(self.url("day_end"), {**day, "n1000": "14"}).status_code, 200)   # count must match
        r = self.client.post(self.url("day_end"), {**day, "n1000": "15"})
        self.assertEqual(r.status_code, 302)
        self.co.mill_settings.refresh_from_db()
        self.assertEqual(self.co.mill_settings.business_date, today + timedelta(days=1))

    def test_staff_do_not_see_reports_or_settings(self):
        pk = self.purchase().json()["id"]
        self.staff(["view", "create", "edit"])
        for name in ("reports", "stock_report", "production_report", "changes", "accounts", "profit", "balance", "cash_book", "masters",
                     "open_balance", "open_stock", "day_end"):
            self.assertEqual(self.client.get(self.url(name)).status_code, 403, name)
        for name in ("home", "purchase_new", "production_new", "sale_new", "cash_new", "stock"):
            page = self.client.get(self.url(name))
            self.assertEqual(page.status_code, 200, name)
            self.assertNotContains(page, self.url("reports"))
        self.assertEqual(self.client.get(self.url("entry", pk)).status_code, 200)
        add = self.url("master_add", "party")
        self.assertEqual(self.client.post(add, {"name": "New man", "quick": "supplier"}).status_code, 200)
        self.assertEqual(AccountInformation.objects.get(name="New man").subhead.main_head.name, "Suppliers")
        self.assertEqual(self.client.post(add, {"name": "Other man"}).status_code, 403)

    def test_bangla_and_english(self):
        r = self.client.get(self.url("purchase_new") + "?edit=1&lang=bn")
        self.assertEqual((r.status_code, r["Location"]), (302, self.url("purchase_new") + "?edit=1"))
        self.assertContains(self.client.get(self.url("purchase_new")), "বস্তা/কার্টন সংখ্যা")
        self.assertIn("লাইন 1", self.purchase(lines=[{"kg": "5"}]).json()["message"])
        pk = self.purchase().json()["id"]
        for name in self.PAGES:
            self.assertEqual(self.client.get(self.url(name)).status_code, 200, name)
        self.assertContains(self.client.get(self.url("print", pk)), "বাইশ হাজার পাঁচ শত টাকা মাত্র")
        self.client.get(self.url("home") + "?lang=en")
        self.assertContains(self.client.get(self.url("purchase_new")), "Bag/Ctn Qty")

    def test_lists_search_and_edit_in_settings(self):
        self.purchase()
        for q, found in (("PU-0001", True), ("pu1", True), ("SL-0001", False), (self.sup.name, True)):
            page = self.client.get(self.url("purchase"), {"q": q})
            (self.assertContains if found else self.assertNotContains)(page, self.url("entry", Voucher.objects.get().pk))
        self.assertEqual(len(self.client.get(self.url("purchase"), {"status": "due"}).context["rows"]), 1)
        self.assertEqual(len(self.client.get(self.url("purchase"), {"status": "paid"}).context["rows"]), 0)
        r = self.client.post(self.url("master_add", "party"), {"id": self.sup.pk, "name": "New name", "subhead": self.sup.subhead_id, "phone": "017"})
        self.assertEqual(r.status_code, 200, r.content)
        self.sup.refresh_from_db()
        self.assertEqual((self.sup.name, self.sup.contact_1), ("New name", "017"))
        expense = AccountSubHead.objects.get(company=self.co, name="General Expense")
        self.assertEqual(self.client.post(self.url("master_add", "party"), {"id": self.sup.pk, "name": "X", "subhead": expense.pk}).status_code, 400)

    def test_reports_match_the_books(self):
        from . import queries
        self.purchase(paid="5000")
        self.send("production", token="p1", dryer_no="9", inputs=[{"product": self.paddy.pk, "godown": self.g1.pk, "kg": "400"}],
                  outputs=[{"product": self.rice.pk, "godown": self.g1.pk, "kg": "240", "rate": "60", "rate_per": "kg"}])
        day = self.co.mill_settings.business_date
        rows = {r["name"]: r for r in queries.stock_report(self.co, day, day)}
        self.assertEqual((rows[self.paddy.name]["kg_in"], rows[self.paddy.name]["kg_out"], rows[self.paddy.name]["closing"]), (750, 400, 350))
        self.assertEqual(sum(r["value"] for r in rows.values()), queries.stock_value(self.co, day))
        made = queries.production_report(self.co, day, day)
        self.assertEqual((made["total_in"], made["rice"], made["rice_pct"]), (400, 240, 60))
        daily = queries.daily_report(self.co, day)
        self.assertEqual((daily["buy_total"], daily["buy_paid"], daily["paid"], daily["closing"]), (22500, 5000, 5000, -5000))

    def test_production_screen_needs_a_profit(self):
        self.purchase(paid="5000")
        inputs = [{"product": self.paddy.pk, "godown": self.g1.pk, "kg": "400"}]   # costs 12,000
        out = lambda **more: [{"product": self.rice.pk, "godown": self.g1.pk, "kg": "240", **more}]
        for token, outputs, words in (("q1", out(), "Enter the rate"), ("q2", out(rate="50", rate_per="kg"), "must be bigger")):
            r = self.send("production", token=token, inputs=inputs, outputs=outputs)
            self.assertEqual(r.status_code, 400, r.content)
            self.assertIn(words, r.json()["message"])
        r = self.send("production", token="q3", inputs=inputs, outputs=out(rate="60", rate_per="kg"))
        self.assertEqual(r.status_code, 200, r.content)   # 14,400 made, 2,400 profit, no percentage limit
        v = Voucher.objects.get(pk=r.json()["id"])
        self.assertEqual((v.goods_total, v.total), (12000, 14400))

    def test_production_weighs_bag_products_in_kg(self):
        from . import queries
        self.purchase(paid="5000")
        unit = MasterUnit.objects.get_or_create(company=self.co, name="Bag")[0]
        self.rice.unit, self.rice.units_per_bag = unit, 25
        self.rice.save()
        r = self.send("production", token="b1", inputs=[{"product": self.paddy.pk, "godown": self.g1.pk, "kg": "40"}],
                      outputs=[{"product": self.rice.pk, "godown": self.g1.pk, "bags": "1", "bag_kg": "25", "kg": "1",
                                "rate": "5000", "rate_per": "bag"}])
        self.assertEqual(r.status_code, 200, r.content)   # 25 kg out of 40 kg, not "1 bag against 40"
        day = self.co.mill_settings.business_date
        made = queries.production_report(self.co, day, day)
        self.assertEqual((made["total_in"], made["total_out"]), (40, 25))

    def test_a_cancelled_entry_does_not_swell_the_reports(self):
        from . import queries
        first = self.purchase(paid="5000").json()["id"]
        self.purchase(token="w2", paid="1000")
        self.client.post(self.url("entry_cancel", first), {"reason": "twice"})
        day = self.co.mill_settings.business_date
        row = queries.stock_report(self.co, day, day)[0]
        self.assertEqual((row["kg_in"], row["kg_out"], row["closing"]), (750, 0, 750))
        daily = queries.daily_report(self.co, day)
        self.assertEqual((daily["received"], daily["paid"], daily["closing"]), (0, 1000, -1000))

    def test_company_page_opens_the_mill(self):
        from django.urls import reverse
        address = reverse("companies:detail", args=[self.co.slug])
        self.assertRedirects(self.client.get(address), self.url("home"), fetch_redirect_response=False)
        self.assertEqual(self.client.get(address + "?manage=1").status_code, 200)


class PartOneTests(Base, TestCase):
    def setUp(self):
        self.make()
        self.client.force_login(self.user)

    def url(self, name, *args):
        from django.urls import reverse
        return reverse(f"companies:mill_{name}", args=[self.co.slug, *args])

    def test_dashboard_cards_for_every_date_choice(self):
        self.buy(10, 1200, mode="cash", paid=12000)
        day = Voucher.objects.get(company=self.co).date
        for query in ("?by=day", "?by=week", "?by=month", "?by=year", f"?by=single&date={day}",
                      f"?by=range&from={day}&to={day}", f"?by=many&d={day}&d={day - timedelta(days=40)}"):
            cards = dict(self.client.get(self.url("home") + query).context["f"]["cards"])
            self.assertEqual((cards["Cash Purchase"], cards["Total Purchase"], cards["Cash Paid"]), (12000, 12000, 0), query)
            self.assertEqual(cards["Cash In Hand"], -12000, query)
        self.assertEqual(self.client.get(self.url("home") + "?by=range&from=bad&to=9999-01-01").status_code, 200)

    def test_bank_add_change_delete(self):
        from .models import Bank
        data = {"name": "Sonali", "branch": "Town", "contact": "1", "enabled": "on"}
        self.client.post(self.url("banks"), data)
        self.client.post(self.url("banks"), data)   # the same branch twice is refused
        bank = Bank.objects.get(company=self.co)
        self.client.post(self.url("banks") + f"?edit={bank.pk}", {**data, "branch": "Sadar", "enabled": ""})
        bank.refresh_from_db()
        self.assertEqual((bank.branch, bank.enabled), ("Sadar", False))
        self.client.post(self.url("bank_delete", bank.pk))
        self.assertFalse(Bank.objects.exists())


class AllStepsTests(ScreenTests):
    def test_authorized_entry_is_locked_for_staff(self):
        self.purchase()
        v = Voucher.objects.get(company=self.co, kind=K.PURCHASE)
        self.client.post(self.url("authorization", "inventory"), {"from": v.date, "to": v.date, "id": [v.pk]})
        v.refresh_from_db()
        self.assertEqual(v.authorized_by_username, "boss")
        self.staff(["view", "create", "edit"])
        r = self.client.post(self.url("entry_cancel", v.pk), {"reason": "x"})
        self.assertEqual((r.status_code, Voucher.objects.get(pk=v.pk).status), (400, "posted"))
        self.assertEqual(self.purchase(id=v.pk, revision=1).status_code, 403)

    def test_rates_fill_the_product_search_and_serial_profit(self):
        from .models import ProductRate
        self.client.post(self.url("rates", "sale"), {"product": self.rice.pk, "bag_rate": "1500", "unit_rate": "60"})
        self.assertEqual(ProductRate.objects.get().unit_rate, 60)
        items = self.client.get(self.url("lookup", "product") + "?rate=sale&q=Haski").json()["items"]
        self.assertEqual(float(items[0]["unit_rate"]), 60)
        self.assertEqual(self.client.get(self.url("rates", "sale")).status_code, 200)
        self.assertEqual(self.client.get(self.url("rates", "purchase")).status_code, 200)

    def test_transfer_receive_goes_to_the_contra_account(self):
        r = self.send("transfer", token="tr1", direction="receive", party=self.cus.pk, other=self.sup.pk, amount="500")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((self.bal(self.cus), self.bal(self.sup)), (-500, 500))
        self.ok()

    def test_papers_and_authorization_pages(self):
        pk = self.purchase().json()["id"]
        for paper in ("label", "short", "memo", "challan", "gatepass"):
            self.assertEqual(self.client.get(self.url("print", pk) + f"?as={paper}").status_code, 200)
        for what in ("cash", "inventory"):
            self.assertEqual(self.client.get(self.url("authorization", what)).status_code, 200)
