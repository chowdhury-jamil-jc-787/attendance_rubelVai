
"""T03 Batch Transaction integration tests (isolated Django test database).

Run after creating the T03 migration file:
    python manage.py test erp_transactions.tests_t03 --verbosity 2

Tests cover draft-only behavior. They do not constitute a real multi-connection
MySQL concurrency test, or verify inventory/financial posting (not implemented).
"""

from copy import copy
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from companies.models import (
    Company,
    CompanyActivityEvent,
    CompanyMembership,
    CompanyModule,
    CompanyRole,
    MasterCategory,
    MasterGodown,
    MasterProduct,
    MasterUnit,
    StockBalance,
    StockMovement,
)

from .forms import BatchDraftForm, BatchLineFormSet
from .models import BatchLine, BatchTransaction, TransactionSequence
from .services import save_batch_draft


class BatchTransactionTests(TestCase):
    """HTTP, model, service, permission and audit tests for T03 Batch drafts."""

    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.editor = user_model.objects.create_user(
            username="t03_editor", password="T03TestPass001!"
        )
        cls.viewer = user_model.objects.create_user(
            username="t03_viewer", password="T03TestPass002!"
        )
        cls.other_editor = user_model.objects.create_user(
            username="t03_other", password="T03TestPass003!"
        )
        cls.unassigned = user_model.objects.create_user(
            username="t03_unassigned", password="T03TestPass004!"
        )

        cls.a = Company.objects.create(name="T03 Alpha Mill", code="T03-A")
        cls.b = Company.objects.create(name="T03 Beta Mill", code="T03-B")

        for company in (cls.a, cls.b):
            CompanyModule.objects.create(
                company=company,
                module_key="transaction",
                module_name="Transaction",
                is_active=True,
            )

        role_a = CompanyRole.objects.create(
            company=cls.a,
            name="Batch Editor",
            code="batch-editor",
            permissions=["workspace.view"],
            module_permissions={
                "transaction": ["view", "create", "edit", "delete"]
            },
        )
        role_view = CompanyRole.objects.create(
            company=cls.a,
            name="Batch Viewer",
            code="batch-viewer",
            permissions=["workspace.view"],
            module_permissions={"transaction": ["view"]},
        )
        role_b = CompanyRole.objects.create(
            company=cls.b,
            name="Batch Editor",
            code="batch-editor",
            permissions=["workspace.view"],
            module_permissions={
                "transaction": ["view", "create", "edit", "delete"]
            },
        )

        CompanyMembership.objects.create(
            company=cls.a, user=cls.editor, role=role_a
        )
        CompanyMembership.objects.create(
            company=cls.a, user=cls.viewer, role=role_view
        )
        CompanyMembership.objects.create(
            company=cls.b, user=cls.other_editor, role=role_b
        )

        for company, suffix in ((cls.a, "A"), (cls.b, "B")):
            unit = MasterUnit.objects.create(
                company=company,
                name=f"Kilogram {suffix}",
                symbol="kg",
            )
            category = MasterCategory.objects.create(
                company=company,
                name=f"Paddy {suffix}",
            )
            godown = MasterGodown.objects.create(
                company=company,
                number=f"G-{suffix}-01",
                name=f"Godown {suffix}",
            )
            second_godown = MasterGodown.objects.create(
                company=company,
                number=f"G-{suffix}-02",
                name=f"Second Godown {suffix}",
            )
            first_product = MasterProduct.objects.create(
                company=company,
                category=category,
                unit=unit,
                name=f"Paddy {suffix} One",
                code=f"PD-{suffix}-01",
            )
            second_product = MasterProduct.objects.create(
                company=company,
                category=category,
                unit=unit,
                name=f"Paddy {suffix} Two",
                code=f"PD-{suffix}-02",
            )
            setattr(cls, f"godown_{suffix.lower()}", godown)
            setattr(cls, f"godown2_{suffix.lower()}", second_godown)
            setattr(cls, f"product_{suffix.lower()}", first_product)
            setattr(cls, f"product2_{suffix.lower()}", second_product)

    def url(self, route, *, company=None, **kwargs):
        return reverse(
            f"companies:{route}",
            kwargs={"slug": (company or self.a).slug, **kwargs},
        )

    def batch_payload(self, *, lines=None, initial=0, **overrides):
        if lines is None:
            lines = [{
                "product": self.product_a.pk,
                "quantity": "12.500",
                "line_note": "Initial quantity",
            }]

        payload = {
            "batch_date": "2026-11-12",
            "batch_label": "MILL-2026-001",
            "godown": str(self.godown_a.pk),
            "notes": "Unposted batch test",
            "lines-TOTAL_FORMS": str(len(lines)),
            "lines-INITIAL_FORMS": str(initial),
            "lines-MIN_NUM_FORMS": "1",
            "lines-MAX_NUM_FORMS": "100",
        }

        for index, line in enumerate(lines):
            payload[f"lines-{index}-id"] = str(line.get("id") or "")
            payload[f"lines-{index}-product"] = str(
                line.get("product", self.product_a.pk)
            )
            payload[f"lines-{index}-quantity"] = str(
                line.get("quantity", "1.000")
            )
            payload[f"lines-{index}-line_note"] = line.get("line_note", "")
            payload[f"lines-{index}-sort_order"] = str(index)
            if line.get("delete"):
                payload[f"lines-{index}-DELETE"] = "on"

        payload.update(overrides)
        return payload

    def save_as_editor(self, *, company=None, user=None, **payload):
        self.client.force_login(user or self.editor)
        return self.client.post(
            self.url("transaction_batch_save", company=company),
            self.batch_payload(**payload),
        )

    def create_batch(self, **kwargs):
        result = self.save_as_editor(**kwargs)
        self.assertEqual(result.status_code, 201, result.content)
        self.assertTrue(result.json()["success"])
        return BatchTransaction.objects.get(pk=result.json()["item"]["id"])

    def test_page_and_named_routes_are_available(self):
        expected = (
            "transaction_batch",
            "transaction_batch_data",
            "transaction_batch_lookup",
            "transaction_batch_save",
            "transaction_batch_detail",
            "transaction_batch_void",
        )
        for name in expected:
            with self.subTest(route=name):
                params = {"item_id": 1} if name.endswith(("detail", "void")) else {}
                self.assertIn("/batch/", self.url(name, **params))

        self.client.force_login(self.editor)
        response = self.client.get(self.url("transaction_batch"))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTemplateUsed(response, "erp_transactions/batch.html")

    def test_sidebar_registers_batch_without_removing_t01_t02(self):
        from companies.module_registry import module_navigation_entry

        module = CompanyModule.objects.get(
            company=self.a, module_key="transaction"
        )
        navigation = module_navigation_entry(self.a, module)
        names = [child["title"] for child in navigation["children"]]
        self.assertIn("Cash Transaction", names)
        self.assertIn("Purchase/Sales", names)
        self.assertIn("Batch Transaction", names)

    def test_create_saves_snapshot_audit_and_never_posts_stock(self):
        old_movements = StockMovement.objects.count()
        old_balances = StockBalance.objects.count()

        created = self.create_batch()
        line = BatchLine.objects.get(batch=created)

        self.assertEqual(created.company_id, self.a.pk)
        self.assertEqual(created.status, BatchTransaction.Status.DRAFT)
        self.assertEqual(created.version, 1)
        self.assertTrue(created.reference.startswith("BA-T03-A-2026-"))
        self.assertEqual(created.created_by_username, self.editor.username)
        self.assertEqual(line.product_id, self.product_a.pk)
        self.assertEqual(line.quantity, Decimal("12.500"))
        self.assertEqual(line.product_name, self.product_a.name)
        self.assertEqual(line.product_code, self.product_a.code)
        self.assertEqual(line.unit_name, "kg")
        self.assertEqual(StockMovement.objects.count(), old_movements)
        self.assertEqual(StockBalance.objects.count(), old_balances)
        event = CompanyActivityEvent.objects.get(
            company=self.a,
            module_key="transaction",
            entity_type="batch_transaction",
            record_pk=created.pk,
            action="create",
        )
        self.assertEqual(event.after["reference"], created.reference)
        self.assertEqual(event.after["lines"][0]["quantity"], "12.500")

    def test_independent_company_and_year_number_sequences(self):
        first = self.create_batch()
        second = self.create_batch()
        self.assertNotEqual(first.reference, second.reference)
        self.assertTrue(first.reference.endswith("000001"))
        self.assertTrue(second.reference.endswith("000002"))

        third = self.create_batch(batch_date="2027-01-02")
        self.assertTrue(third.reference.startswith("BA-T03-A-2027-"))
        self.assertTrue(third.reference.endswith("000001"))

        self.client.force_login(self.other_editor)
        response = self.client.post(
            self.url("transaction_batch_save", company=self.b),
            self.batch_payload(
                godown=str(self.godown_b.pk),
                lines=[{"product": self.product_b.pk, "quantity": "3.000"}],
            ),
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertTrue(
            response.json()["item"]["reference"].startswith("BA-T03-B-2026-")
        )
        self.assertTrue(response.json()["item"]["reference"].endswith("000001"))
        self.assertEqual(
            TransactionSequence.objects.get(
                company=self.a, year=2026, kind="BATCH"
            ).last_number,
            2,
        )
        self.assertEqual(
            TransactionSequence.objects.get(
                company=self.b, year=2026, kind="BATCH"
            ).last_number,
            1,
        )

    def test_lookup_returns_only_current_company_active_masters(self):
        self.client.force_login(self.editor)
        response = self.client.get(
            self.url("transaction_batch_lookup"),
            {"kind": "products", "q": "Paddy"},
        )
        self.assertEqual(response.status_code, 200)
        ids = {item["id"] for item in response.json()["items"]}
        self.assertIn(self.product_a.pk, ids)
        self.assertIn(self.product2_a.pk, ids)
        self.assertNotIn(self.product_b.pk, ids)

        response = self.client.get(
            self.url("transaction_batch_lookup"),
            {"kind": "godowns", "q": "Godown"},
        )
        self.assertEqual(response.status_code, 200)
        ids = {item["id"] for item in response.json()["items"]}
        self.assertIn(self.godown_a.pk, ids)
        self.assertNotIn(self.godown_b.pk, ids)

        self.product2_a.is_active = False
        self.product2_a.save()
        response = self.client.get(
            self.url("transaction_batch_lookup"),
            {"kind": "products"},
        )
        ids = {item["id"] for item in response.json()["items"]}
        self.assertNotIn(self.product2_a.pk, ids)

    def test_invalid_lookup_kind_returns_400(self):
        self.client.force_login(self.editor)
        response = self.client.get(
            self.url("transaction_batch_lookup"),
            {"kind": "suppliers"},
        )
        self.assertEqual(response.status_code, 400)

    def test_rejects_foreign_company_godown(self):
        response = self.save_as_editor(godown=str(self.godown_b.pk))
        self.assertEqual(response.status_code, 400, response.content)
        self.assertFalse(BatchTransaction.objects.exists())

    def test_rejects_foreign_company_product(self):
        response = self.save_as_editor(lines=[{
            "product": self.product_b.pk,
            "quantity": "2.000",
        }])
        self.assertEqual(response.status_code, 400, response.content)
        self.assertFalse(BatchTransaction.objects.exists())

    def test_rejects_inactive_selected_product_or_godown(self):
        self.product_a.is_active = False
        self.product_a.save()
        response = self.save_as_editor()
        self.assertEqual(response.status_code, 400, response.content)
        self.assertFalse(BatchTransaction.objects.exists())

        self.product_a.is_active = True
        self.product_a.save()
        self.godown_a.is_active = False
        self.godown_a.save()
        response = self.save_as_editor()
        self.assertEqual(response.status_code, 400, response.content)
        self.assertFalse(BatchTransaction.objects.exists())

    def test_rejects_zero_negative_or_non_numeric_quantities(self):
        for quantity in ("0", "-1", "not-a-number"):
            with self.subTest(quantity=quantity):
                response = self.save_as_editor(lines=[{
                    "product": self.product_a.pk,
                    "quantity": quantity,
                }])
                self.assertEqual(response.status_code, 400, response.content)
                self.assertFalse(BatchTransaction.objects.exists())

    def test_rejects_empty_lines_and_too_many_lines(self):
        empty = self.save_as_editor(lines=[])
        self.assertEqual(empty.status_code, 400, empty.content)
        self.assertFalse(BatchTransaction.objects.exists())

        many = [{"product": self.product_a.pk, "quantity": "1.000"}] * 101
        oversized = self.save_as_editor(lines=many)
        self.assertEqual(oversized.status_code, 400, oversized.content)
        self.assertFalse(BatchTransaction.objects.exists())

    def test_rejects_malformed_formset_management_data(self):
        response = self.save_as_editor(**{"lines-TOTAL_FORMS": "invalid"})
        self.assertEqual(response.status_code, 400, response.content)
        self.assertFalse(BatchTransaction.objects.exists())

    def test_edit_updates_header_lines_version_and_audit(self):
        created = self.create_batch()
        original = created.lines.get()

        self.client.force_login(self.editor)
        response = self.client.post(
            self.url("transaction_batch_save"),
            self.batch_payload(
                initial=1,
                lines=[
                    {
                        "id": original.pk,
                        "product": self.product_a.pk,
                        "quantity": "23.750",
                        "line_note": "Corrected quantity",
                    },
                    {
                        "product": self.product2_a.pk,
                        "quantity": "5.250",
                        "line_note": "Second product",
                    },
                ],
                id=str(created.pk),
                version="1",
                batch_label="UPDATED-BATCH",
            ),
        )
        self.assertEqual(response.status_code, 200, response.content)

        created.refresh_from_db()
        self.assertEqual(created.version, 2)
        self.assertEqual(created.batch_label, "UPDATED-BATCH")
        self.assertEqual(created.lines.count(), 2)
        original.refresh_from_db()
        self.assertEqual(original.quantity, Decimal("23.750"))
        self.assertTrue(created.lines.filter(product=self.product2_a).exists())
        event = CompanyActivityEvent.objects.get(
            company=self.a,
            entity_type="batch_transaction",
            record_pk=created.pk,
            action="update",
        )
        self.assertEqual(event.before["version"], 1)
        self.assertEqual(event.after["version"], 2)
        self.assertEqual(len(event.after["lines"]), 2)

    def test_edit_deletes_selected_line_but_preserves_other_line(self):
        created = self.create_batch(lines=[
            {"product": self.product_a.pk, "quantity": "3.000"},
            {"product": self.product2_a.pk, "quantity": "4.000"},
        ])
        first, second = list(created.lines.order_by("sort_order", "pk"))
        self.client.force_login(self.editor)
        response = self.client.post(
            self.url("transaction_batch_save"),
            self.batch_payload(
                initial=2,
                lines=[
                    {"id": first.pk, "product": first.product_id,
                     "quantity": "3.000", "delete": True},
                    {"id": second.pk, "product": second.product_id,
                     "quantity": "4.000"},
                ],
                id=str(created.pk),
                version="1",
            ),
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(BatchLine.objects.filter(pk=first.pk).exists())
        self.assertTrue(BatchLine.objects.filter(pk=second.pk).exists())
        self.assertEqual(created.lines.count(), 1)

    def test_cannot_edit_to_a_different_reference_year(self):
        created = self.create_batch()
        response = self.save_as_editor(
            id=str(created.pk),
            version="1",
            batch_date="2027-02-02",
            initial=1,
            lines=[{
                "id": created.lines.get().pk,
                "product": self.product_a.pk,
                "quantity": "12.500",
            }],
        )
        self.assertEqual(response.status_code, 400, response.content)
        created.refresh_from_db()
        self.assertEqual(created.batch_date.year, 2026)
        self.assertEqual(created.version, 1)

    def test_stale_http_edit_returns_409_and_changes_nothing(self):
        created = self.create_batch()
        line = created.lines.get()
        payload = dict(
            id=str(created.pk), version="0", initial=1,
            lines=[{"id": line.pk, "product": line.product_id,
                    "quantity": "70.000"}],
        )
        response = self.save_as_editor(**payload)
        self.assertEqual(response.status_code, 409, response.content)
        created.refresh_from_db()
        self.assertEqual(created.version, 1)
        line.refresh_from_db()
        self.assertEqual(line.quantity, Decimal("12.500"))

    def test_service_rechecks_stale_version_after_lock(self):
        created = self.create_batch()
        stale = copy(created)
        original_line = created.lines.get()
        newer = self.save_as_editor(
            id=str(created.pk), version="1", initial=1,
            lines=[{
                "id": original_line.pk, "product": self.product_a.pk,
                "quantity": "13.500",
            }],
        )
        self.assertEqual(newer.status_code, 200, newer.content)

        payload = self.batch_payload(
            initial=1,
            lines=[{"id": original_line.pk,
                    "product": self.product_a.pk, "quantity": "99.000"}],
        )
        form = BatchDraftForm(payload, company=self.a, instance=stale)
        formset = BatchLineFormSet(
            payload, company=self.a, instance=stale, prefix="lines"
        )
        with self.assertRaises(ValidationError):
            save_batch_draft(
                company=self.a, actor=self.editor, form=form,
                line_formset=formset, row=stale,
            )
        original_line.refresh_from_db()
        self.assertEqual(original_line.quantity, Decimal("13.500"))

    def test_void_requires_reason_and_retains_audit_and_lines(self):
        created = self.create_batch()
        url = self.url("transaction_batch_void", item_id=created.pk)
        self.client.force_login(self.editor)

        invalid = self.client.post(url, {"version": "1", "reason": "No"})
        self.assertEqual(invalid.status_code, 400)
        stale = self.client.post(url, {"version": "0", "reason": "Duplicate"})
        self.assertEqual(stale.status_code, 409)

        response = self.client.post(
            url, {"version": "1", "reason": "Duplicate draft"}
        )
        self.assertEqual(response.status_code, 200, response.content)
        created.refresh_from_db()
        self.assertEqual(created.status, BatchTransaction.Status.VOID)
        self.assertEqual(created.version, 2)
        self.assertEqual(created.void_reason, "Duplicate draft")
        self.assertEqual(created.lines.count(), 1)
        self.assertIsNotNone(created.voided_at)
        self.assertEqual(created.voided_by_id, self.editor.pk)
        self.assertTrue(CompanyActivityEvent.objects.filter(
            company=self.a, entity_type="batch_transaction",
            record_pk=created.pk, action="void",
        ).exists())

        self.assertEqual(
            self.client.post(url, {
                "version": "2", "reason": "Again"
            }).status_code,
            409,
        )
        edit = self.save_as_editor(
            id=str(created.pk), version="2", initial=1,
            lines=[{
                "id": created.lines.get().pk,
                "product": self.product_a.pk,
                "quantity": "8.000",
            }],
        )
        self.assertEqual(edit.status_code, 409)

    def test_readonly_role_can_view_but_cannot_create_edit_or_void(self):
        created = self.create_batch()
        self.client.force_login(self.viewer)
        self.assertEqual(
            self.client.get(self.url("transaction_batch")).status_code, 200
        )
        self.assertEqual(
            self.client.get(self.url("transaction_batch_data")).status_code, 200
        )
        self.assertEqual(
            self.client.get(self.url(
                "transaction_batch_detail", item_id=created.pk
            )).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                self.url("transaction_batch_save"),
                self.batch_payload(),
            ).status_code,
            403,
        )
        line = created.lines.get()
        self.assertEqual(
            self.client.post(
                self.url("transaction_batch_save"),
                self.batch_payload(
                    id=str(created.pk), version="1", initial=1,
                    lines=[{"id": line.pk, "product": line.product_id,
                            "quantity": "15.000"}],
                ),
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                self.url("transaction_batch_void", item_id=created.pk),
                {"reason": "Not allowed", "version": "1"},
            ).status_code,
            403,
        )

    def test_foreign_company_cannot_view_edit_or_void_batch(self):
        created = self.create_batch()
        self.client.force_login(self.other_editor)
        self.assertEqual(
            self.client.get(
                self.url("transaction_batch_detail", company=self.b,
                         item_id=created.pk)
            ).status_code,
            404,
        )
        other_data = self.batch_payload(
            godown=str(self.godown_b.pk),
            initial=1,
            lines=[{"id": created.lines.get().pk,
                    "product": self.product_b.pk, "quantity": "9.000"}],
            id=str(created.pk), version="1",
        )
        self.assertEqual(
            self.client.post(
                self.url("transaction_batch_save", company=self.b),
                other_data,
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                self.url("transaction_batch_void", company=self.b,
                         item_id=created.pk),
                {"version": "1", "reason": "Wrong company"},
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                self.url("transaction_batch_data", company=self.b),
                {"q": created.reference},
            ).json()["items"],
            [],
        )

    def test_unassigned_user_and_disabled_module_are_blocked(self):
        self.client.force_login(self.unassigned)
        self.assertEqual(
            self.client.get(self.url("transaction_batch")).status_code, 404
        )
        self.client.force_login(self.editor)
        CompanyModule.objects.filter(
            company=self.a, module_key="transaction"
        ).update(is_active=False)
        self.assertEqual(
            self.client.get(self.url("transaction_batch")).status_code, 403
        )
        self.assertEqual(
            self.client.get(self.url("transaction_batch_data")).status_code, 403
        )
        self.assertEqual(
            self.client.post(
                self.url("transaction_batch_save"),
                self.batch_payload(),
            ).status_code,
            403,
        )

    def test_search_filters_sort_and_invalid_filters(self):
        first = self.create_batch(batch_label="ALPHA-LOT")
        second = self.create_batch(
            batch_label="BETA-LOT", godown=str(self.godown2_a.pk),
            lines=[{"product": self.product2_a.pk, "quantity": "4.000"}],
        )
        self.client.force_login(self.editor)
        base = self.url("transaction_batch_data")

        for term, expected in (
            ("ALPHA-LOT", first.pk),
            ("Paddy A Two", second.pk),
            ("Second Godown A", second.pk),
        ):
            with self.subTest(search=term):
                data = self.client.get(base, {"q": term}).json()
                self.assertEqual([item["id"] for item in data["items"]], [expected])

        result = self.client.get(base, {
            "status": "DRAFT",
            "godown": str(self.godown2_a.pk),
            "from": "2026-11-01",
            "to": "2026-11-30",
            "sort": "reference_asc",
        })
        self.assertEqual(result.status_code, 200, result.content)
        self.assertEqual([x["id"] for x in result.json()["items"]], [second.pk])
        self.assertEqual(result.json()["summary"]["draft_count"], 1)

        for filter_data in (
            {"status": "INVALID"},
            {"godown": "not-an-id"},
            {"from": "2026-99-99"},
            {"to": "invalid"},
            {"sort": "nope"},
        ):
            with self.subTest(filters=filter_data):
                self.assertEqual(
                    self.client.get(base, filter_data).status_code, 400
                )

    def test_infinite_scroll_paginates_without_duplicate_ids(self):
        for number in range(21):
            response = self.save_as_editor(batch_label=f"PAGINATE-{number:02d}")
            self.assertEqual(response.status_code, 201, response.content)
        base = self.url("transaction_batch_data")
        first = self.client.get(base, {"page": "1"})
        second = self.client.get(base, {"page": "2"})
        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(second.status_code, 200, second.content)
        first_data, second_data = first.json(), second.json()
        self.assertEqual(first_data["total"], 21)
        self.assertEqual(len(first_data["items"]), 20)
        self.assertTrue(first_data["has_more"])
        self.assertEqual(len(second_data["items"]), 1)
        self.assertFalse(second_data["has_more"])
        ids = [x["id"] for x in first_data["items"] + second_data["items"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_model_rejects_cross_company_godown_and_product(self):
        with self.assertRaises(ValidationError):
            BatchTransaction.objects.create(
                company=self.a,
                reference="BA-FORGED",
                batch_date="2026-11-12",
                godown=self.godown_b,
                created_by_username="forged",
                updated_by_username="forged",
            )

        created = self.create_batch()
        with self.assertRaises(ValidationError):
            BatchLine.objects.create(
                batch=created,
                product=self.product_b,
                quantity=Decimal("1.000"),
            )
        self.assertEqual(created.lines.count(), 1)

    def test_product_snapshot_survives_master_name_change(self):
        created = self.create_batch()
        line = created.lines.get()
        recorded_name = line.product_name
        self.product_a.name = "Renamed Master Product"
        self.product_a.save()
        line.refresh_from_db()
        self.assertEqual(line.product_name, recorded_name)
        self.assertNotEqual(line.product_name, self.product_a.name)
