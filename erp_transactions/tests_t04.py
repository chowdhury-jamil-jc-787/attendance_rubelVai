"""T04 Purchase Mon Rate integration tests, using Django's test database.

Run after generating the T04 migration (do not migrate the live DB yet):
    python manage.py test erp_transactions.tests_t04 --verbosity 2

The suite checks draft behavior, not financial posting, physical weight
conversion, or simultaneous multi-connection database concurrency.
"""
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from companies.models import (
    Company, CompanyActivityEvent, CompanyMembership, CompanyModule,
    CompanyRole, MasterCategory, MasterGodown, MasterProduct, MasterSupplier,
    MasterUnit, StockBalance, StockMovement,
)
from companies.module_registry import module_navigation_entry
from erp_accounting.models import (
    AccountInformation, AccountMainHead, AccountSubHead, TransportInformation,
)
from .forms import PurchaseMonDraftForm, PurchaseMonLineFormSet
from .models import PurchaseMonLine, PurchaseMonTransaction, TransactionSequence
from .services import save_purchase_mon_draft, void_purchase_mon_draft


class PurchaseMonTransactionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        for role in ("editor", "viewer", "other", "unassigned"):
            setattr(cls, role, user_model.objects.create_user(
                username=f"t04_{role}", password="T04-Test-Only-2026!",
            ))
        cls.a = Company.objects.create(name="T04 Alpha Mill", code="T04-A")
        cls.b = Company.objects.create(name="T04 Beta Mill", code="T04-B")
        for company, mark, editor in ((cls.a, "a", cls.editor), (cls.b, "b", cls.other)):
            CompanyModule.objects.create(company=company, module_key="transaction",
                                         module_name="Transaction", is_active=True)
            role = CompanyRole.objects.create(
                company=company, name="Purchase Editor", code="purchase-editor",
                permissions=["workspace.view"],
                module_permissions={"transaction": ["view", "create", "edit", "delete"]},
            )
            CompanyMembership.objects.create(company=company, user=editor, role=role)
            head = AccountMainHead.objects.create(
                company=company, code="105", name="Assets", account_type="Asset",
            )
            sub = AccountSubHead.objects.create(
                company=company, main_head=head, name="Purchase Parties", short_name="PP",
            )
            account = AccountInformation.objects.create(
                company=company, subhead=sub, name=f"Purchase Account {mark}",
                opening_balance=Decimal("127.50"),
            )
            unit = MasterUnit.objects.create(company=company, name="Kilogram", symbol="kg")
            category = MasterCategory.objects.create(company=company, name="Paddy")
            masters = {
                "account": account,
                "supplier": MasterSupplier.objects.create(company=company, name=f"Supplier {mark}"),
                "godown": MasterGodown.objects.create(company=company, name=f"Godown {mark}", number="G01"),
                "transport": TransportInformation.objects.create(company=company, name=f"Truck {mark}"),
                "product": MasterProduct.objects.create(company=company, category=category,
                    unit=unit, name=f"Paddy {mark} One", code="PD01"),
                "product2": MasterProduct.objects.create(company=company, category=category,
                    unit=unit, name=f"Paddy {mark} Two", code="PD02"),
            }
            for name, record in masters.items():
                setattr(cls, f"{name}_{mark}", record)
        role = CompanyRole.objects.create(
            company=cls.a, name="Purchase Viewer", code="purchase-viewer",
            permissions=["workspace.view"], module_permissions={"transaction": ["view"]},
        )
        CompanyMembership.objects.create(company=cls.a, user=cls.viewer, role=role)

    def setUp(self):
        self.client.force_login(self.editor)

    def url(self, endpoint="", company=None, **kwargs):
        suffix = f"_{endpoint}" if endpoint else ""
        return reverse(f"companies:transaction_purchase_mon{suffix}",
                       kwargs={"slug": (company or self.a).slug, **kwargs})

    def line(self, product=None, quantity="2.500", rate="1250.0000", **extra):
        return {"product": (product or self.product_a).pk, "quantity_mon": quantity,
                "rate_per_mon": rate, "line_note": "Test line", **extra}

    def payload(self, *, lines=None, initial=0, company=None, **overrides):
        mark = "b" if company == self.b else "a"
        if lines is None:
            lines = [self.line(getattr(self, f"product_{mark}"))]
        data = {"purchase_date": "2026-11-29", "external_reference": "T04-MEMO",
                "notes": "Draft only", "lines-TOTAL_FORMS": str(len(lines)),
                "lines-INITIAL_FORMS": str(initial), "lines-MIN_NUM_FORMS": "1",
                "lines-MAX_NUM_FORMS": "100"}
        for name in ("account", "supplier", "godown", "transport"):
            data[name] = str(getattr(self, f"{name}_{mark}").pk)
        for i, line in enumerate(lines):
            for field in ("id", "product", "quantity_mon", "rate_per_mon", "line_note"):
                data[f"lines-{i}-{field}"] = str(line.get(field, ""))
            data[f"lines-{i}-sort_order"] = str(i)
            if line.get("delete"):
                data[f"lines-{i}-DELETE"] = "on"
        data.update(overrides)
        return data

    def post(self, *, company=None, **kwargs):
        return self.client.post(self.url("save", company=company),
                                self.payload(company=company, **kwargs))

    def create(self, **kwargs):
        response = self.post(**kwargs)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertTrue(response.json()["success"])
        return PurchaseMonTransaction.objects.get(pk=response.json()["item"]["id"])

    def edit_payload(self, row, *, lines=None, **overrides):
        existing = list(row.lines.all())
        if lines is None:
            lines = [self.line(line.product, str(line.quantity_mon), str(line.rate_per_mon),
                               id=line.pk, line_note=line.line_note) for line in existing]
        return {"id": str(row.pk), "version": str(row.version), "initial": len(existing),
                "lines": lines, **overrides}

    def audit(self, row, action):
        return CompanyActivityEvent.objects.get(
            company=row.company, module_key="transaction", entity_type="purchase_mon_transaction",
            record_pk=row.pk, action=action,
        )

    def assert_rejected_create(self, **kwargs):
        response = self.post(**kwargs)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertFalse(PurchaseMonTransaction.objects.exists())
        self.assertFalse(PurchaseMonLine.objects.exists())
        self.assertFalse(TransactionSequence.objects.filter(kind="PURCHASE_MON").exists())

    def void(self, row, **overrides):
        return self.client.post(self.url("void", item_id=row.pk),
                                {"version": str(row.version), "reason": "Duplicate draft", **overrides})

    def test_home_and_navigation(self):
        response = self.client.get(self.url())
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTemplateUsed(response, "erp_transactions/purchase_mon.html")
        module = CompanyModule.objects.get(company=self.a, module_key="transaction")
        titles = [child["title"] for child in module_navigation_entry(self.a, module)["children"]]
        for title in ("Cash Transaction", "Purchase/Sales", "Batch Transaction", "Purchase Mon Rate"):
            self.assertIn(title, titles)

    def test_create_and_detail_preserve_mon_pricing_and_audit(self):
        row = self.create()
        line = row.lines.get()
        self.assertEqual(row.reference, "PM-T04-A-2026-000001")
        self.assertEqual(row.status, "DRAFT")
        self.assertEqual(row.version, 1)
        self.assertEqual(row.created_by_id, self.editor.pk)
        self.assertEqual(row.total_amount, Decimal("3125.00"))
        self.assertEqual(line.quantity_mon, Decimal("2.500"))
        self.assertEqual(line.unit_name, "Mon")
        self.assertEqual(line.product_name, self.product_a.name)
        self.assertEqual(line.product_code, self.product_a.code)
        self.assertEqual(line.line_total, row.total_amount)
        event = self.audit(row, "create")
        self.assertEqual(event.after["total_amount"], "3125.00")
        response = self.client.get(self.url("detail", item_id=row.pk))
        self.assertEqual(response.status_code, 200)
        item = response.json()["item"]
        self.assertEqual(Decimal(item["total_quantity_mon"]), Decimal("2.500"))
        self.assertEqual(item["lines"][0]["rate_per_mon"], "1250.0000")

    def test_each_line_rounds_half_up_before_summing(self):
        row = self.create(lines=[self.line(quantity="0.005", rate="1.0000"),
                                 self.line(quantity="0.005", rate="1.0000")])
        self.assertEqual(list(row.lines.values_list("line_total", flat=True)),
                         [Decimal("0.01"), Decimal("0.01")])
        self.assertEqual(row.total_amount, Decimal("0.02"))

    def test_browser_amounts_and_snapshots_are_ignored(self):
        row = self.create(**{"total_amount": "0.01", "lines-0-line_total": "0.01",
                            "lines-0-unit_name": "kg", "lines-0-product_name": "Forged"})
        self.assertEqual(row.total_amount, Decimal("3125.00"))
        self.assertEqual(row.lines.get().unit_name, "Mon")
        self.assertEqual(row.lines.get().product_name, self.product_a.name)

    def test_optional_header_references(self):
        row = self.create(supplier="", transport="", external_reference="", notes="")
        self.assertIsNone(row.supplier_id)
        self.assertIsNone(row.transport_id)

    def test_numbering_is_independent_by_company_and_year(self):
        self.assertTrue(self.create().reference.endswith("000001"))
        self.assertTrue(self.create().reference.endswith("000002"))
        self.assertEqual(self.create(purchase_date="2027-01-01").reference, "PM-T04-A-2027-000001")
        self.client.force_login(self.other)
        self.assertEqual(self.create(company=self.b).reference, "PM-T04-B-2026-000001")
        self.assertEqual(TransactionSequence.objects.get(company=self.a, year=2026,
                         kind="PURCHASE_MON").last_number, 2)

    def test_foreign_header_masters_rejected(self):
        for field in ("account", "supplier", "godown", "transport"):
            with self.subTest(field=field):
                self.assert_rejected_create(**{field: str(getattr(self, f"{field}_b").pk)})

    def test_foreign_product_rejected(self):
        self.assert_rejected_create(lines=[self.line(self.product_b)])

    def test_inactive_masters_rejected_on_create(self):
        for name in ("account", "supplier", "godown", "transport", "product"):
            with self.subTest(master=name):
                record = getattr(self, f"{name}_a")
                type(record).objects.filter(pk=record.pk).update(is_active=False)
                self.assert_rejected_create()
                type(record).objects.filter(pk=record.pk).update(is_active=True)

    def test_invalid_quantities_and_rates_rejected(self):
        for field, values in (("quantity_mon", ("0", "-1", "abc", "1.0001")),
                              ("rate_per_mon", ("0", "-1", "NaN", "1.00001"))):
            for value in values:
                with self.subTest(field=field, value=value):
                    line = self.line()
                    line[field] = value
                    self.assert_rejected_create(lines=[line])

    def test_line_amount_overflow_rejected(self):
        self.assert_rejected_create(lines=[self.line(quantity="999999999999999.999",
                                                    rate="99999999999999.9999")])

    def test_header_total_overflow_rejected(self):
        # Each line is within the 18 integer-digit limit, but their sum is not.
        line = self.line(quantity="900000000000000.000", rate="1000.0000")
        self.assert_rejected_create(lines=[line, line])

    def test_formset_limits_and_management_data(self):
        self.assert_rejected_create(lines=[])
        self.assert_rejected_create(lines=[self.line()] * 101)
        self.assert_rejected_create(**{"lines-TOTAL_FORMS": "invalid"})
        self.assert_rejected_create(**{"lines-INITIAL_FORMS": "1"})

    def test_edit_updates_amount_adds_line_and_audits(self):
        row = self.create()
        first = row.lines.get()
        response = self.post(**self.edit_payload(row, lines=[
            self.line(quantity="3.000", rate="1000.0000", id=first.pk),
            self.line(self.product2_a, quantity="1.500", rate="800.0000"),
        ], notes="Corrected"))
        self.assertEqual(response.status_code, 200, response.content)
        row.refresh_from_db()
        self.assertEqual(row.version, 2)
        self.assertEqual(row.reference, "PM-T04-A-2026-000001")
        self.assertEqual(row.total_amount, Decimal("4200.00"))
        self.assertEqual(row.lines.count(), 2)
        event = self.audit(row, "update")
        self.assertEqual(event.before["total_amount"], "3125.00")
        self.assertEqual(event.after["total_amount"], "4200.00")

    def test_delete_line_recalculates_total(self):
        row = self.create(lines=[self.line(), self.line(self.product2_a, quantity="1", rate="9")])
        first, second = list(row.lines.all())
        response = self.post(**self.edit_payload(row, lines=[
            self.line(id=first.pk, delete=True),
            self.line(self.product2_a, quantity="1", rate="9", id=second.pk),
        ]))
        self.assertEqual(response.status_code, 200, response.content)
        row.refresh_from_db()
        self.assertEqual(row.total_amount, Decimal("9.00"))
        self.assertEqual(list(row.lines.values_list("pk", flat=True)), [second.pk])

    def test_cannot_delete_all_lines(self):
        row = self.create()
        response = self.post(**self.edit_payload(row, lines=[self.line(id=row.lines.get().pk, delete=True)]))
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(row.lines.count(), 1)

    def test_missing_duplicate_foreign_and_extra_line_ids_rejected(self):
        row = self.create(lines=[self.line(), self.line(self.product2_a)])
        a, b = list(row.lines.all())
        other = self.create().lines.get()
        cases = [
            {"lines": [self.line(id=a.pk), self.line(id=a.pk)]},
            {"lines": [self.line(id=a.pk), self.line(id=other.pk)]},
            {"lines": [self.line(id=a.pk), self.line(id=other.pk, delete=True)]},
            {"lines": [self.line(id=a.pk)]},
            {"lines": [self.line(id=a.pk), self.line(id=b.pk), self.line(id=other.pk)]},
            {"initial": 0, "lines": [self.line()]},
        ]
        for case in cases:
            with self.subTest(case=case):
                response = self.post(**self.edit_payload(row, **case))
                self.assertEqual(response.status_code, 400, response.content)
                row.refresh_from_db()
                self.assertEqual(row.version, 1)
                self.assertEqual(set(row.lines.values_list("pk", flat=True)), {a.pk, b.pk})
        self.assertTrue(PurchaseMonLine.objects.filter(pk=other.pk).exists())

    def test_cannot_change_issued_reference_year(self):
        row = self.create()
        response = self.post(**self.edit_payload(row, purchase_date="2027-01-01"))
        self.assertEqual(response.status_code, 400, response.content)
        row.refresh_from_db()
        self.assertEqual(row.purchase_date.year, 2026)
        self.assertEqual(row.version, 1)

    def test_stale_http_edit_rejected(self):
        row = self.create()
        response = self.post(**self.edit_payload(row, version="0"))
        self.assertEqual(response.status_code, 409, response.content)
        row.refresh_from_db()
        self.assertEqual(row.version, 1)

    def test_service_rechecks_stale_version_after_lock(self):
        row = self.create()
        stale = PurchaseMonTransaction.objects.get(pk=row.pk)
        data = self.payload(**self.edit_payload(stale))
        form = PurchaseMonDraftForm(data, company=self.a, instance=stale)
        formset = PurchaseMonLineFormSet(data, company=self.a, instance=stale, prefix="lines")
        self.assertTrue(formset.is_valid(), formset.errors)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(self.post(**self.edit_payload(row, notes="Newer")).status_code, 200)
        with self.assertRaises(ValidationError):
            save_purchase_mon_draft(company=self.a, actor=self.editor, form=form,
                                    line_formset=formset, row=stale)
        with self.assertRaises(ValidationError):
            void_purchase_mon_draft(company=self.a, actor=self.editor, row=stale, reason="Stale request")
        row.refresh_from_db()
        self.assertEqual(row.notes, "Newer")
        self.assertEqual(row.version, 2)

    def test_create_rolls_back_header_lines_and_sequence_on_audit_failure(self):
        with patch("erp_transactions.services._audit_purchase_mon", side_effect=ValidationError("Test failure")):
            self.assert_rejected_create()
        self.assertFalse(CompanyActivityEvent.objects.filter(entity_type="purchase_mon_transaction").exists())
        self.assertTrue(self.create().reference.endswith("000001"))

    def test_edit_rolls_back_on_audit_failure(self):
        row = self.create()
        line = row.lines.get()
        with patch("erp_transactions.services._audit_purchase_mon", side_effect=ValidationError("Test failure")):
            response = self.post(**self.edit_payload(row, lines=[self.line(id=line.pk, quantity="9")], notes="Changed"))
        self.assertEqual(response.status_code, 400, response.content)
        row.refresh_from_db()
        line.refresh_from_db()
        self.assertEqual(row.version, 1)
        self.assertEqual(row.notes, "Draft only")
        self.assertEqual(row.total_amount, Decimal("3125.00"))
        self.assertEqual(line.quantity_mon, Decimal("2.500"))
        self.assertFalse(CompanyActivityEvent.objects.filter(entity_type="purchase_mon_transaction", action="update").exists())

    def test_void_retains_lines_amount_and_audit(self):
        row = self.create()
        self.assertEqual(self.void(row, reason="x").status_code, 400)
        self.assertEqual(self.void(row, version="0").status_code, 409)
        response = self.void(row)
        self.assertEqual(response.status_code, 200, response.content)
        row.refresh_from_db()
        self.assertEqual(row.status, "VOID")
        self.assertEqual(row.version, 2)
        self.assertEqual(row.total_amount, Decimal("3125.00"))
        self.assertEqual(row.lines.count(), 1)
        self.assertEqual(row.voided_by_id, self.editor.pk)
        self.assertIsNotNone(row.voided_at)
        self.assertEqual(self.audit(row, "void").after["status"], "VOID")
        self.assertEqual(self.void(row).status_code, 409)
        self.assertEqual(self.post(**self.edit_payload(row)).status_code, 409)

    def test_model_guards_voided_rows(self):
        row = self.create()
        self.assertEqual(self.void(row).status_code, 200)
        row.refresh_from_db()
        line = row.lines.get()
        row.notes = "Cannot change"
        with self.assertRaises(ValidationError):
            row.save()
        line.quantity_mon = Decimal("9.000")
        with self.assertRaises(ValidationError):
            line.save()
        with self.assertRaises(ValueError):
            line.delete()
        with self.assertRaises(ValueError):
            row.delete()

    def test_product_snapshot_unchanged_on_quantity_edit(self):
        row = self.create()
        line = row.lines.get()
        old_name = line.product_name
        MasterProduct.objects.filter(pk=self.product_a.pk).update(name="Renamed paddy")
        response = self.post(**self.edit_payload(row, lines=[self.line(id=line.pk, quantity="3")]))
        self.assertEqual(response.status_code, 200, response.content)
        line.refresh_from_db()
        self.assertEqual(line.product_name, old_name)
        response = self.post(**self.edit_payload(PurchaseMonTransaction.objects.get(pk=row.pk),
                                                lines=[self.line(self.product2_a, id=line.pk)]))
        self.assertEqual(response.status_code, 200, response.content)
        line.refresh_from_db()
        self.assertEqual(line.product_name, self.product2_a.name)
        self.assertEqual(line.product_code, self.product2_a.code)

    def test_lookup_active_and_company_scoped(self):
        for kind, field in (("accounts", "account"), ("suppliers", "supplier"),
                            ("godowns", "godown"), ("transports", "transport"), ("products", "product")):
            with self.subTest(kind=kind):
                response = self.client.get(self.url("lookup"), {"kind": kind})
                self.assertEqual(response.status_code, 200, response.content)
                ids = {item["id"] for item in response.json()["items"]}
                self.assertIn(getattr(self, f"{field}_a").pk, ids)
                self.assertNotIn(getattr(self, f"{field}_b").pk, ids)
        MasterProduct.objects.filter(pk=self.product2_a.pk).update(is_active=False)
        items = self.client.get(self.url("lookup"), {"kind": "products"}).json()["items"]
        self.assertNotIn(self.product2_a.pk, {item["id"] for item in items})
        self.assertEqual(next(item["unit"] for item in items if item["id"] == self.product_a.pk), "kg")
        self.assertEqual(self.client.get(self.url("lookup"), {"kind": "purchase_orders"}).status_code, 400)

    def test_readonly_permissions(self):
        row = self.create()
        self.client.force_login(self.viewer)
        for endpoint, kwargs in (("", {}), ("data", {}), ("lookup", {}), ("detail", {"item_id": row.pk})):
            self.assertEqual(self.client.get(self.url(endpoint, **kwargs)).status_code, 200)
        self.assertEqual(self.post().status_code, 403)
        self.assertEqual(self.post(**self.edit_payload(row)).status_code, 403)
        self.assertEqual(self.void(row).status_code, 403)

    def test_company_isolation(self):
        row = self.create()
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.url("detail", company=self.b, item_id=row.pk)).status_code, 404)
        self.assertEqual(self.post(company=self.b, **self.edit_payload(row)).status_code, 404)
        self.assertEqual(self.client.post(self.url("void", company=self.b, item_id=row.pk),
                                          {"version": "1", "reason": "Foreign draft"}).status_code, 404)
        self.assertEqual(self.client.get(self.url("data", company=self.b)).json()["items"], [])
        self.assertEqual(self.client.get(self.url()).status_code, 404)

    def test_membership_and_module_required(self):
        self.client.force_login(self.unassigned)
        self.assertEqual(self.client.get(self.url()).status_code, 404)
        self.client.force_login(self.editor)
        CompanyModule.objects.filter(company=self.a, module_key="transaction").update(is_active=False)
        self.assertEqual(self.client.get(self.url()).status_code, 403)
        self.assertEqual(self.client.get(self.url("data")).status_code, 403)
        self.assertEqual(self.post().status_code, 403)

    def test_search_does_not_duplicate_documents_or_totals(self):
        row = self.create(lines=[self.line(), self.line(self.product2_a)])
        result = self.client.get(self.url("data"), {"q": "Paddy"})
        self.assertEqual(result.status_code, 200, result.content)
        data = result.json()
        self.assertEqual(data["total"], 1)
        self.assertEqual([item["id"] for item in data["items"]], [row.pk])
        self.assertEqual(Decimal(data["summary"]["total_amount"]), Decimal("6250.00"))
        self.assertEqual(Decimal(data["summary"]["total_quantity_mon"]), Decimal("5.000"))

    def test_void_excluded_from_filtered_summary(self):
        first = self.create()
        second = self.create()
        self.assertEqual(self.void(second).status_code, 200)
        data = self.client.get(self.url("data")).json()
        self.assertEqual(data["summary"]["draft_count"], 1)
        self.assertEqual(data["summary"]["void_count"], 1)
        self.assertEqual(Decimal(data["summary"]["total_amount"]), first.total_amount)
        filtered = self.client.get(self.url("data"), {"status": "VOID"}).json()
        self.assertEqual(filtered["total"], 1)
        self.assertEqual(Decimal(filtered["summary"]["total_amount"]), Decimal("0"))
        self.assertEqual(Decimal(filtered["summary"]["total_quantity_mon"]), Decimal("0"))

    def test_filters_sort_and_bad_values(self):
        first = self.create(purchase_date="2026-11-01", lines=[self.line(quantity="1", rate="2")])
        second = self.create(purchase_date="2026-11-29")
        result = self.client.get(self.url("data"), {"from": "2026-11-01", "to": "2026-11-29",
            "status": "DRAFT", "account": self.account_a.pk, "supplier": self.supplier_a.pk,
            "godown": self.godown_a.pk, "transport": self.transport_a.pk, "sort": "total_desc"})
        self.assertEqual(result.status_code, 200, result.content)
        self.assertEqual([item["id"] for item in result.json()["items"]], [second.pk, first.pk])
        for params in ({"status": "bad"}, {"account": "bad"}, {"supplier": "bad"},
                       {"godown": "bad"}, {"transport": "bad"}, {"from": "bad"},
                       {"from": "2026-12-01", "to": "2026-11-01"}, {"sort": "bad"}):
            with self.subTest(params=params):
                self.assertEqual(self.client.get(self.url("data"), params).status_code, 400)

    def test_pagination_has_no_duplicate_ids(self):
        for i in range(21):
            self.create(external_reference=f"PAGE-{i}")
        first = self.client.get(self.url("data"), {"page": 1}).json()
        second = self.client.get(self.url("data"), {"page": 2}).json()
        self.assertEqual(first["total"], 21)
        self.assertEqual(len(first["items"]), 20)
        self.assertTrue(first["has_more"])
        self.assertEqual(len(second["items"]), 1)
        self.assertFalse(second["has_more"])
        self.assertEqual(len({item["id"] for item in first["items"] + second["items"]}), 21)

    def test_create_edit_void_do_not_post_stock_or_change_account_opening_balance(self):
        balances = list(StockBalance.objects.order_by("pk").values())
        movements = list(StockMovement.objects.order_by("pk").values())
        opening = self.account_a.opening_balance
        row = self.create()
        self.assertEqual(self.post(**self.edit_payload(row, notes="Updated")).status_code, 200)
        row.refresh_from_db()
        self.assertEqual(self.void(row).status_code, 200)
        self.account_a.refresh_from_db()
        self.assertEqual(self.account_a.opening_balance, opening)
        self.assertEqual(list(StockBalance.objects.order_by("pk").values()), balances)
        self.assertEqual(list(StockMovement.objects.order_by("pk").values()), movements)
