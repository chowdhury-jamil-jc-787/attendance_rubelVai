
"""T02 Purchase/Sales integration tests.

Run:
    python manage.py test erp_transactions.tests_t02 --verbosity 2

Django uses an isolated test database.
No tests write to the live ERP database.
"""

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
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
    MasterSupplier,
    MasterUnit,
    PurchaseOrder,
    StockMovement,
)

from erp_accounting.models import (
    AccountInformation,
    AccountMainHead,
    AccountSubHead,
)

from .models import (
    PurchaseSaleLine,
    PurchaseSaleTransaction,
    TransactionSequence,
)


class PurchaseSaleTransactionTests(TestCase):
    """Test T02 using actual HTTP endpoints and database records."""

    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()

        cls.editor = user_model.objects.create_user(
            username="t02_editor",
            password="T02TestPassword_101!",
        )

        cls.viewer = user_model.objects.create_user(
            username="t02_viewer",
            password="T02TestPassword_102!",
        )

        cls.other_editor = user_model.objects.create_user(
            username="t02_other",
            password="T02TestPassword_103!",
        )

        cls.unassigned = user_model.objects.create_user(
            username="t02_unassigned",
            password="T02TestPassword_104!",
        )

        # ====================================================
        # COMPANIES
        # ====================================================

        cls.company_a = Company.objects.create(
            name="T02 First Rice Mill",
            code="T02-FIRST",
        )

        cls.company_b = Company.objects.create(
            name="T02 Second Rice Mill",
            code="T02-SECOND",
        )

        for company in (
            cls.company_a,
            cls.company_b,
        ):
            CompanyModule.objects.create(
                company=company,
                module_key="transaction",
                module_name="Transaction",
                is_active=True,
            )

        # ====================================================
        # COMPANY ROLES / PERMISSIONS
        # ====================================================

        editor_permissions = {
            "transaction": [
                "view",
                "create",
                "edit",
                "delete",
            ]
        }

        role_a = CompanyRole.objects.create(
            company=cls.company_a,
            name="T02 Editor",
            code="t02-editor",
            permissions=["workspace.view"],
            module_permissions=editor_permissions,
        )

        viewer_role = CompanyRole.objects.create(
            company=cls.company_a,
            name="T02 Viewer",
            code="t02-viewer",
            permissions=["workspace.view"],
            module_permissions={
                "transaction": ["view"],
            },
        )

        role_b = CompanyRole.objects.create(
            company=cls.company_b,
            name="T02 Editor",
            code="t02-editor",
            permissions=["workspace.view"],
            module_permissions=editor_permissions,
        )

        CompanyMembership.objects.create(
            company=cls.company_a,
            user=cls.editor,
            role=role_a,
        )

        CompanyMembership.objects.create(
            company=cls.company_a,
            user=cls.viewer,
            role=viewer_role,
        )

        CompanyMembership.objects.create(
            company=cls.company_b,
            user=cls.other_editor,
            role=role_b,
        )

        # ====================================================
        # COMPANY-SCOPED MASTER DATA
        # ====================================================

        for company, suffix in (
            (cls.company_a, "A"),
            (cls.company_b, "B"),
        ):
            head = AccountMainHead.objects.create(
                company=company,
                code=f"20{suffix}",
                name=f"T02 Assets {suffix}",
                account_type="Asset",
            )

            subhead = AccountSubHead.objects.create(
                company=company,
                main_head=head,
                name=f"T02 Parties {suffix}",
            )

            account = AccountInformation.objects.create(
                company=company,
                subhead=subhead,
                name=f"T02 Customer {suffix}",
                opening_balance=Decimal("250.00"),
            )

            second_account = AccountInformation.objects.create(
                company=company,
                subhead=subhead,
                name=f"T02 Other Account {suffix}",
                opening_balance=Decimal("100.00"),
            )

            unit = MasterUnit.objects.create(
                company=company,
                name="Kilogram",
                symbol="kg",
            )

            category = MasterCategory.objects.create(
                company=company,
                name=f"Rice {suffix}",
            )

            product = MasterProduct.objects.create(
                company=company,
                name=f"Fine Rice {suffix}",
                code=f"RICE-{suffix}",
                category=category,
                unit=unit,
            )

            supplier = MasterSupplier.objects.create(
                company=company,
                name=f"Rice Supplier {suffix}",
            )

            godown = MasterGodown.objects.create(
                company=company,
                number=f"G-{suffix}",
                name=f"Main Godown {suffix}",
            )

            for name, obj in (
                ("account", account),
                ("second_account", second_account),
                ("product", product),
                ("supplier", supplier),
                ("godown", godown),
            ):
                setattr(
                    cls,
                    f"{name}_{suffix.lower()}",
                    obj,
                )

    # ========================================================
    # TEST HELPERS
    # ========================================================

    def url(self, route, company=None, **kwargs):
        return reverse(
            f"companies:{route}",
            kwargs={
                "slug": (
                    company or self.company_a
                ).slug,
                **kwargs,
            },
        )

    def payload(
        self,
        company=None,
        *,
        document_type="PURCHASE",
        **changes,
    ):
        company = company or self.company_a

        suffix = (
            "a"
            if company.pk == self.company_a.pk
            else "b"
        )

        values = {
            "document_type": document_type,
            "transaction_date": "2026-11-12",

            "account": str(
                getattr(
                    self,
                    f"account_{suffix}",
                ).pk
            ),

            "supplier": (
                str(
                    getattr(
                        self,
                        f"supplier_{suffix}",
                    ).pk
                )
                if document_type == "PURCHASE"
                else ""
            ),

            "source_purchase_order": "",

            "godown": str(
                getattr(
                    self,
                    f"godown_{suffix}",
                ).pk
            ),

            "transport": "",
            "payment_mode": "CREDIT",
            "external_reference": "Supplier-INV-001",

            "discount_amount": "2.00",
            "freight_amount": "5.00",
            "settlement_amount": "10.00",

            "notes": "T02 test draft",

            # Django inline formset management.
            "lines-TOTAL_FORMS": "1",
            "lines-INITIAL_FORMS": "0",
            "lines-MIN_NUM_FORMS": "1",
            "lines-MAX_NUM_FORMS": "100",

            "lines-0-id": "",

            "lines-0-product": str(
                getattr(
                    self,
                    f"product_{suffix}",
                ).pk
            ),

            "lines-0-quantity_unit": "PRODUCT",
            "lines-0-quantity": "2.000",
            "lines-0-rate": "125.5000",
            "lines-0-discount_amount": "1.00",
            "lines-0-sort_order": "0",
        }

        values.update(changes)
        return values

    def create_draft(
        self,
        *,
        company=None,
        actor=None,
        **changes,
    ):
        company = company or self.company_a
        actor = actor or self.editor

        self.client.force_login(actor)

        return self.client.post(
            self.url(
                "transaction_purchase_sales_save",
                company,
            ),
            self.payload(
                company,
                **changes,
            ),
        )

    def created(self, **changes):
        response = self.create_draft(**changes)

        self.assertEqual(
            response.status_code,
            201,
            response.content,
        )

        return PurchaseSaleTransaction.objects.get(
            pk=response.json()["item"]["id"],
        )

    def edit_payload(self, item, **changes):
        line = item.lines.get()

        values = self.payload(
            document_type=item.document_type,
            id=str(item.pk),
            version=str(item.version),
            **{
                "lines-INITIAL_FORMS": "1",
                "lines-0-id": str(line.pk),
                "lines-0-product": str(line.product_id),
                "lines-0-quantity": str(line.quantity),
                "lines-0-rate": str(line.rate),
                "lines-0-discount_amount": str(
                    line.discount_amount
                ),
            },
        )

        values.update(changes)
        return values

    # ========================================================
    # TEST 01 — PAGE AND ROUTES
    # ========================================================

    def test_page_and_named_routes_are_available(self):
        self.client.force_login(self.editor)

        response = self.client.get(
            self.url("transaction_purchase_sales")
        )

        self.assertEqual(
            response.status_code,
            200,
            response.content[:800],
        )

        self.assertContains(
            response,
            "Purchase / Sales",
        )

        self.assertEqual(
            self.client.get(
                self.url(
                    "transaction_purchase_sales_data"
                )
            ).status_code,
            200,
        )

    # ========================================================
    # TEST 02 — PURCHASE CREATION AND TOTALS
    # ========================================================

    def test_create_purchase_calculates_totals_and_writes_audit_only(self):
        old_balance = self.account_a.opening_balance
        before_stock = StockMovement.objects.count()

        row = self.created()
        line = row.lines.get()

        self.assertEqual(
            row.document_type,
            "PURCHASE",
        )

        self.assertEqual(row.status, "DRAFT")

        self.assertTrue(
            row.reference.startswith(
                "PU-T02-FIRST-2026-"
            )
        )

        self.assertEqual(
            line.quantity,
            Decimal("2.000"),
        )

        self.assertEqual(
            line.line_total,
            Decimal("250.00"),
        )

        self.assertEqual(
            row.subtotal,
            Decimal("250.00"),
        )

        self.assertEqual(
            row.total,
            Decimal("253.00"),
        )

        self.assertEqual(
            row.created_by_username,
            self.editor.username,
        )

        self.account_a.refresh_from_db()

        self.assertEqual(
            self.account_a.opening_balance,
            old_balance,
        )

        self.assertEqual(
            StockMovement.objects.count(),
            before_stock,
        )

        self.assertTrue(
            CompanyActivityEvent.objects.filter(
                company=self.company_a,
                module_key="transaction",
                entity_type="purchase_sale_transaction",
                record_pk=row.pk,
                action="create",
            ).exists()
        )

    # ========================================================
    # TEST 03 — INDEPENDENT MEMO SEQUENCES
    # ========================================================

    def test_sale_has_independent_sequence_and_company_isolation(self):
        purchase = self.created()
        sale = self.created(
            document_type="SALE"
        )

        self.assertTrue(
            sale.reference.startswith(
                "SA-T02-FIRST-2026-"
            )
        )

        self.assertNotEqual(
            purchase.reference,
            sale.reference,
        )

        self.assertEqual(
            TransactionSequence.objects.get(
                company=self.company_a,
                year=2026,
                kind="PURCHASE",
            ).last_number,
            1,
        )

        self.assertEqual(
            TransactionSequence.objects.get(
                company=self.company_a,
                year=2026,
                kind="SALE",
            ).last_number,
            1,
        )

        foreign = self.create_draft(
            company=self.company_b,
            actor=self.other_editor,
        )

        self.assertEqual(
            foreign.status_code,
            201,
            foreign.content,
        )

        self.assertEqual(
            foreign.json()["item"]["reference"].split("-")[-1],
            "000001",
        )

    # ========================================================
    # TEST 04 — COMPANY-SCOPED LOOKUPS
    # ========================================================

    def test_product_and_account_lookup_are_company_scoped(self):
        self.client.force_login(self.editor)

        for kind, own_pk, other_pk in (
            (
                "accounts",
                self.account_a.pk,
                self.account_b.pk,
            ),
            (
                "products",
                self.product_a.pk,
                self.product_b.pk,
            ),
            (
                "suppliers",
                self.supplier_a.pk,
                self.supplier_b.pk,
            ),
            (
                "godowns",
                self.godown_a.pk,
                self.godown_b.pk,
            ),
        ):
            with self.subTest(kind=kind):
                result = self.client.get(
                    self.url(
                        "transaction_purchase_sales_lookup"
                    ),
                    {"kind": kind},
                )

                self.assertEqual(
                    result.status_code,
                    200,
                    result.content,
                )

                ids = {
                    record["id"]
                    for record in result.json()["items"]
                }

                self.assertIn(own_pk, ids)
                self.assertNotIn(other_pk, ids)

    # ========================================================
    # TEST 05 — REJECT FOREIGN ACCOUNT
    # ========================================================

    def test_create_rejects_another_company_account(self):
        response = self.create_draft(
            account=str(self.account_b.pk)
        )

        self.assertEqual(
            response.status_code,
            400,
            response.content,
        )

        self.assertEqual(
            PurchaseSaleTransaction.objects.count(),
            0,
        )

    # ========================================================
    # TEST 06 — REJECT FOREIGN PRODUCT
    # ========================================================

    def test_create_rejects_another_company_product(self):
        response = self.create_draft(
            **{
                "lines-0-product": str(
                    self.product_b.pk
                )
            }
        )

        self.assertEqual(
            response.status_code,
            400,
            response.content,
        )

        self.assertEqual(
            PurchaseSaleTransaction.objects.count(),
            0,
        )

    # ========================================================
    # TEST 07 — INVALID QUANTITY AND RATE
    # ========================================================

    def test_create_rejects_zero_quantity_and_negative_rate(self):
        zero = self.create_draft(
            **{"lines-0-quantity": "0"}
        )

        self.assertEqual(
            zero.status_code,
            400,
            zero.content,
        )

        negative = self.create_draft(
            **{"lines-0-rate": "-1"}
        )

        self.assertEqual(
            negative.status_code,
            400,
            negative.content,
        )

        self.assertEqual(
            PurchaseSaleTransaction.objects.count(),
            0,
        )

    # ========================================================
    # TEST 08 — DISCOUNT AND EMPTY LINES
    # ========================================================

    def test_create_rejects_excessive_discount_and_empty_lines(self):
        excess = self.create_draft(
            discount_amount="9999.00"
        )

        self.assertEqual(
            excess.status_code,
            400,
            excess.content,
        )

        no_lines = self.create_draft(
            **{
                "lines-0-product": "",
                "lines-0-quantity": "",
                "lines-0-rate": "",
            }
        )

        self.assertEqual(
            no_lines.status_code,
            400,
            no_lines.content,
        )

        self.assertEqual(
            PurchaseSaleTransaction.objects.count(),
            0,
        )

    # ========================================================
    # TEST 09 — SERVER-CALCULATED TOTALS
    # ========================================================

    def test_browser_supplied_totals_cannot_override_server_calculation(self):
        row = self.created(
            subtotal="999999",
            total="999999",
        )

        self.assertEqual(
            row.subtotal,
            Decimal("250.00"),
        )

        self.assertEqual(
            row.total,
            Decimal("253.00"),
        )

    # ========================================================
    # TEST 10 — LIST AND DETAIL COMPANY ISOLATION
    # ========================================================

    def test_list_filters_and_detail_do_not_leak_other_company(self):
        own = self.created()

        foreign = self.create_draft(
            company=self.company_b,
            actor=self.other_editor,
        )

        self.assertEqual(
            foreign.status_code,
            201,
            foreign.content,
        )

        self.client.force_login(self.editor)

        response = self.client.get(
            self.url(
                "transaction_purchase_sales_data"
            ),
            {
                "document_type": "PURCHASE",
                "status": "DRAFT",
            },
        )

        self.assertEqual(
            response.status_code,
            200,
            response.content,
        )

        self.assertEqual(
            response.json()["total"],
            1,
        )

        self.assertEqual(
            response.json()["items"][0]["id"],
            own.pk,
        )

        self.assertEqual(
            response.json()["summary"]["purchase_total"],
            "253.00",
        )

        detail = self.client.get(
            self.url(
                "transaction_purchase_sales_detail",
                item_id=own.pk,
            )
        )

        self.assertEqual(
            detail.status_code,
            200,
            detail.content,
        )

        self.assertEqual(
            len(detail.json()["item"]["lines"]),
            1,
        )

        other_id = foreign.json()["item"]["id"]

        self.assertEqual(
            self.client.get(
                self.url(
                    "transaction_purchase_sales_detail",
                    item_id=other_id,
                )
            ).status_code,
            404,
        )

    # ========================================================
    # TEST 11 — READONLY ROLE PERMISSIONS
    # ========================================================

    def test_readonly_user_can_view_but_not_create_edit_or_void(self):
        row = self.created()

        self.client.force_login(self.viewer)

        self.assertEqual(
            self.client.get(
                self.url(
                    "transaction_purchase_sales"
                )
            ).status_code,
            200,
        )

        self.assertEqual(
            self.client.post(
                self.url(
                    "transaction_purchase_sales_save"
                ),
                self.payload(),
            ).status_code,
            403,
        )

        self.assertEqual(
            self.client.post(
                self.url(
                    "transaction_purchase_sales_save"
                ),
                self.edit_payload(row),
            ).status_code,
            403,
        )

        self.assertEqual(
            self.client.post(
                self.url(
                    "transaction_purchase_sales_void",
                    item_id=row.pk,
                ),
                {
                    "version": str(row.version),
                    "reason": "Duplicate draft",
                },
            ).status_code,
            403,
        )

    # ========================================================
    # TEST 12 — MEMBERSHIP AND MODULE PERMISSIONS
    # ========================================================

    def test_unassigned_user_and_disabled_module_are_blocked(self):
        self.client.force_login(
            self.unassigned
        )

        self.assertEqual(
            self.client.get(
                self.url(
                    "transaction_purchase_sales"
                )
            ).status_code,
            404,
        )

        self.client.force_login(
            self.editor
        )

        CompanyModule.objects.filter(
            company=self.company_a,
            module_key="transaction",
        ).update(
            is_active=False
        )

        self.assertEqual(
            self.client.get(
                self.url(
                    "transaction_purchase_sales"
                )
            ).status_code,
            403,
        )

        self.assertEqual(
            self.client.get(
                self.url(
                    "transaction_purchase_sales_data"
                )
            ).status_code,
            403,
        )

    # ========================================================
    # TEST 13 — EDIT HEADER AND PRODUCT LINE
    # ========================================================

    def test_edit_updates_header_lines_version_and_audit(self):
        row = self.created()
        before = row.version

        self.client.force_login(
            self.editor
        )

        payload = self.edit_payload(
            row,
            notes="Edited purchase notes",
            **{
                "lines-0-quantity": "4.000",
            },
        )

        response = self.client.post(
            self.url(
                "transaction_purchase_sales_save"
            ),
            payload,
        )

        self.assertEqual(
            response.status_code,
            200,
            response.content,
        )

        row.refresh_from_db()

        self.assertEqual(
            row.version,
            before + 1,
        )

        self.assertEqual(
            row.notes,
            "Edited purchase notes",
        )

        self.assertEqual(
            row.lines.get().quantity,
            Decimal("4.000"),
        )

        self.assertEqual(
            row.subtotal,
            Decimal("501.00"),
        )

        self.assertEqual(
            row.total,
            Decimal("504.00"),
        )

        self.assertTrue(
            CompanyActivityEvent.objects.filter(
                company=self.company_a,
                entity_type="purchase_sale_transaction",
                record_pk=row.pk,
                action="update",
            ).exists()
        )

    # ========================================================
    # TEST 14 — STALE VERSION PROTECTION
    # ========================================================

    def test_stale_edit_is_rejected_and_keeps_record(self):
        row = self.created()

        self.client.force_login(
            self.editor
        )

        response = self.client.post(
            self.url(
                "transaction_purchase_sales_save"
            ),
            self.edit_payload(
                row,
                version="999",
            ),
        )

        self.assertEqual(
            response.status_code,
            409,
            response.content,
        )

        row.refresh_from_db()

        self.assertEqual(
            row.version,
            1,
        )

        self.assertEqual(
            row.notes,
            "T02 test draft",
        )

    # ========================================================
    # TEST 15 — VOID PRESERVES AUDIT HISTORY
    # ========================================================

    def test_void_requires_reason_preserves_lines_and_writes_audit(self):
        row = self.created()
        line_pk = row.lines.get().pk

        self.client.force_login(
            self.editor
        )

        no_reason = self.client.post(
            self.url(
                "transaction_purchase_sales_void",
                item_id=row.pk,
            ),
            {
                "version": "1",
                "reason": "",
            },
        )

        self.assertEqual(
            no_reason.status_code,
            400,
            no_reason.content,
        )

        response = self.client.post(
            self.url(
                "transaction_purchase_sales_void",
                item_id=row.pk,
            ),
            {
                "version": "1",
                "reason": "Duplicate purchase document",
            },
        )

        self.assertEqual(
            response.status_code,
            200,
            response.content,
        )

        row.refresh_from_db()

        self.assertEqual(
            row.status,
            "VOID",
        )

        self.assertEqual(
            row.version,
            2,
        )

        self.assertTrue(
            PurchaseSaleLine.objects.filter(
                pk=line_pk
            ).exists()
        )

        self.assertTrue(
            CompanyActivityEvent.objects.filter(
                company=self.company_a,
                entity_type="purchase_sale_transaction",
                record_pk=row.pk,
                action="void",
            ).exists()
        )

        edit_attempt = self.client.post(
            self.url(
                "transaction_purchase_sales_save"
            ),
            self.edit_payload(row),
        )

        self.assertEqual(
            edit_attempt.status_code,
            409,
            edit_attempt.content,
        )

    # ========================================================
    # TEST 16 — FOREIGN COMPANY DOCUMENT ACCESS
    # ========================================================

    def test_foreign_company_cannot_view_edit_or_void_document(self):
        row = self.created()

        self.client.force_login(
            self.other_editor
        )

        foreign_company = self.company_b

        self.assertEqual(
            self.client.get(
                self.url(
                    "transaction_purchase_sales_detail",
                    foreign_company,
                    item_id=row.pk,
                )
            ).status_code,
            404,
        )

        edit = self.client.post(
            self.url(
                "transaction_purchase_sales_save",
                foreign_company,
            ),
            self.payload(
                self.company_b,
                id=str(row.pk),
                version="1",
            ),
        )

        self.assertEqual(
            edit.status_code,
            404,
            edit.content,
        )

        void = self.client.post(
            self.url(
                "transaction_purchase_sales_void",
                foreign_company,
                item_id=row.pk,
            ),
            {
                "version": "1",
                "reason": "Foreign company entry",
            },
        )

        self.assertEqual(
            void.status_code,
            404,
            void.content,
        )

    # ========================================================
    # TEST 17 — PURCHASE ORDER INTEGRATION
    # ========================================================

    def test_purchase_order_supplier_and_godown_must_match(self):
        order = PurchaseOrder.objects.create(
            company=self.company_a,
            number="T02-PO-001",
            supplier=self.supplier_a,
            godown=self.godown_a,
            purchase_date=date(2026, 11, 12),
        )

        different_supplier = MasterSupplier.objects.create(
            company=self.company_a,
            name="Different Local Supplier",
        )

        mismatched = self.create_draft(
            source_purchase_order=str(order.pk),
            supplier=str(different_supplier.pk),
        )

        self.assertEqual(
            mismatched.status_code,
            400,
            mismatched.content,
        )

        self.assertEqual(
            PurchaseSaleTransaction.objects.count(),
            0,
        )

        valid = self.create_draft(
            source_purchase_order=str(order.pk)
        )

        self.assertEqual(
            valid.status_code,
            201,
            valid.content,
        )

        self.assertEqual(
            PurchaseSaleTransaction.objects.get().source_purchase_order_id,
            order.pk,
        )
