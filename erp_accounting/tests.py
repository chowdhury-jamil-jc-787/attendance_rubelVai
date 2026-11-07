"""C09 accounting integration and tenant-isolation regression tests.

Run only in a development or staging environment configured to use Django's
isolated TEST database, not against production data:

    python manage.py check
    python manage.py test erp_accounting.tests --verbosity 2

Requires the existing ``companies`` app, ``erp_accounting`` app, Accounting
URL patterns, and both Accounting templates. A05 also requires the
``0002_accounting_reference_models`` migration in the isolated test database.
"""

from decimal import Decimal
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError
from django.test import override_settings
from PIL import Image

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
)

from .models import (
    AccountInformation,
    AccountMainHead,
    AccountSubHead,
    PrivateAccountPhotoStorage,
    AccountingRegion,
    AccountingRoute,
    AccountingTerritory,
    AccountingUnitProject,
    TransportInformation,
)


class AccountingTenantTests(TestCase):
    """Exercise real HTTP views and model validation with two tenant records."""

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.editor = User.objects.create_user(
            username="acc_editor_a", password="test-password-a"
        )
        cls.viewer = User.objects.create_user(
            username="acc_viewer_a", password="test-password-view"
        )
        cls.other_user = User.objects.create_user(
            username="acc_editor_b", password="test-password-b"
        )
        cls.unassigned = User.objects.create_user(
            username="acc_unassigned", password="test-password-none"
        )

        cls.company_a = Company.objects.create(
            name="Rice Mill Tenant A", code="ACCT-A", slug="accounting-tenant-a"
        )
        cls.company_b = Company.objects.create(
            name="Rice Mill Tenant B", code="ACCT-B", slug="accounting-tenant-b"
        )

        for company in (cls.company_a, cls.company_b):
            CompanyModule.objects.create(
                company=company,
                module_key="accounting",
                module_name="Accounts",
                icon_name="wallet",
                is_active=True,
            )

        cls.editor_role_a = CompanyRole.objects.create(
            company=cls.company_a,
            name="Accounting Editor",
            code="accounting-editor",
            permissions=["workspace.view"],
            module_permissions={
                "accounting": ["view", "create", "edit", "delete"]
            },
        )
        cls.viewer_role_a = CompanyRole.objects.create(
            company=cls.company_a,
            name="Accounting Viewer",
            code="accounting-viewer",
            permissions=["workspace.view"],
            module_permissions={"accounting": ["view"]},
        )
        cls.editor_role_b = CompanyRole.objects.create(
            company=cls.company_b,
            name="Accounting Editor",
            code="accounting-editor",
            permissions=["workspace.view"],
            module_permissions={
                "accounting": ["view", "create", "edit", "delete"]
            },
        )

        CompanyMembership.objects.create(
            company=cls.company_a, user=cls.editor, role=cls.editor_role_a
        )
        CompanyMembership.objects.create(
            company=cls.company_a, user=cls.viewer, role=cls.viewer_role_a
        )
        CompanyMembership.objects.create(
            company=cls.company_b, user=cls.other_user, role=cls.editor_role_b
        )

        cls.head_a = AccountMainHead.objects.create(
            company=cls.company_a,
            code="100",
            name="Assets Tenant A",
            account_type="Asset",
        )
        cls.head_b = AccountMainHead.objects.create(
            company=cls.company_b,
            code="100",
            name="Assets Tenant B",
            account_type="Asset",
        )
        cls.subhead_a = AccountSubHead.objects.create(
            company=cls.company_a,
            main_head=cls.head_a,
            name="Customers Tenant A",
            name_bn="গ্রাহক",
            frequency=AccountSubHead.Frequency.APPLICATION,
        )
        cls.subhead_b = AccountSubHead.objects.create(
            company=cls.company_b,
            main_head=cls.head_b,
            name="Customers Tenant B",
            frequency=AccountSubHead.Frequency.APPLICATION,
        )
        cls.account_a = AccountInformation.objects.create(
            company=cls.company_a,
            subhead=cls.subhead_a,
            name="A-only Customer",
            balance_type=AccountInformation.BalanceType.RECEIVE,
            opening_balance=Decimal("125.50"),
        )
        cls.account_b = AccountInformation.objects.create(
            company=cls.company_b,
            subhead=cls.subhead_b,
            name="B-only Customer",
            balance_type=AccountInformation.BalanceType.RECEIVE,
        )
        cls.transport_a = TransportInformation.objects.create(
            company=cls.company_a,
            name="A-only Transport",
            license_number="ACCTA-TRUCK-1",
        )
        cls.transport_b = TransportInformation.objects.create(
            company=cls.company_b,
            name="B-only Transport",
            license_number="ACCTB-TRUCK-1",
        )

    def url(self, route_name, *, company=None, **kwargs):
        return reverse(
            "companies:" + route_name,
            kwargs={
                "slug": (company or self.company_a).slug,
                **kwargs,
            },
        )

    def login_editor(self):
        self.client.force_login(self.editor)

    def test_accounting_route_names_resolve_under_company_namespace(self):
        expected = (
            ("accounting", "accounting/"),
            ("accounting_subheads", "accounting/subheads/"),
            ("accounting_accounts", "accounting/accounts/"),
            ("accounting_transports", "accounting/transports/"),
        )
        for name, suffix in expected:
            with self.subTest(name=name):
                self.assertTrue(self.url(name).endswith(suffix))

    def test_anonymous_user_cannot_read_records(self):
        response = self.client.get(
            self.url("accounting_list", kind="accounts")
        )
        self.assertEqual(response.status_code, 302)

    def test_unassigned_user_cannot_discover_a_tenant(self):
        self.client.force_login(self.unassigned)
        response = self.client.get(
            self.url("accounting_list", kind="accounts")
        )
        self.assertEqual(response.status_code, 404)

    def test_cross_tenant_workspace_is_hidden_from_a_member(self):
        self.login_editor()
        response = self.client.get(
            self.url(
                "accounting_list",
                company=self.company_b,
                kind="accounts",
            )
        )
        self.assertEqual(response.status_code, 404)

    def test_account_list_and_search_never_return_other_tenant_data(self):
        self.login_editor()
        url = self.url("accounting_list", kind="accounts")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["success"])
        self.assertEqual(
            [item["id"] for item in body["items"]], [self.account_a.pk]
        )
        self.assertNotIn(self.account_b.pk, [i["id"] for i in body["items"]])

        response = self.client.get(url, {"q": "B-only Customer"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["items"], [])

    def test_lookup_options_are_company_scoped(self):
        self.login_editor()
        response = self.client.get(
            self.url("accounting_list", kind="subheads"),
            {"lookups": "1"},
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()["lookups"]
        self.assertEqual(
            [row["id"] for row in data["main_heads"]], [self.head_a.pk]
        )
        self.assertEqual(
            [row["id"] for row in data["subheads"]], [self.subhead_a.pk]
        )

    def test_disabled_module_denies_even_assigned_members(self):
        CompanyModule.objects.filter(
            company=self.company_a, module_key="accounting"
        ).update(is_active=False)
        self.login_editor()
        for route in ("accounting_accounts", "accounting_list"):
            with self.subTest(route=route):
                kwargs = {"kind": "accounts"} if route == "accounting_list" else {}
                response = self.client.get(self.url(route, **kwargs))
                self.assertEqual(response.status_code, 403)

    def test_viewer_cannot_create_edit_or_delete(self):
        self.client.force_login(self.viewer)
        create_response = self.client.post(
            self.url("accounting_save", kind="main-heads"),
            {"code": "500", "name": "Not permitted", "is_active": "on"},
        )
        self.assertEqual(create_response.status_code, 403)

        edit_response = self.client.post(
            self.url("accounting_save", kind="main-heads"),
            {
                "id": str(self.head_a.pk),
                "code": "100",
                "name": "Changed by viewer",
                "is_active": "on",
            },
        )
        self.assertEqual(edit_response.status_code, 403)

        delete_response = self.client.post(
            self.url(
                "accounting_delete",
                kind="main-heads",
                item_id=self.head_a.pk,
            )
        )
        self.assertEqual(delete_response.status_code, 403)
        self.head_a.refresh_from_db()
        self.assertEqual(self.head_a.name, "Assets Tenant A")

    def test_other_tenant_foreign_keys_rejected_through_forms(self):
        self.login_editor()
        response = self.client.post(
            self.url("accounting_save", kind="subheads"),
            {
                "main_head": str(self.head_b.pk),
                "name": "Foreign parent",
                "frequency": "1",
                "is_active": "on",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("main_head", response.json()["errors"])
        self.assertFalse(
            AccountSubHead.objects.filter(
                company=self.company_a, name="Foreign parent"
            ).exists()
        )

        response = self.client.post(
            self.url("accounting_save", kind="accounts"),
            {
                "subhead": str(self.subhead_b.pk),
                "name": "Foreign account",
                "balance_type": "P",
                "opening_balance": "0.00",
                "is_active": "on",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("subhead", response.json()["errors"])

    def test_model_validation_blocks_cross_tenant_parents(self):
        bad_subhead = AccountSubHead(
            company=self.company_a,
            main_head=self.head_b,
            name="Invalid cross-tenant subhead",
        )
        with self.assertRaises(ValidationError) as context:
            bad_subhead.full_clean()
        self.assertIn("main_head", context.exception.message_dict)

        bad_account = AccountInformation(
            company=self.company_a,
            subhead=self.subhead_b,
            name="Invalid cross-tenant account",
        )
        with self.assertRaises(ValidationError) as context:
            bad_account.full_clean()
        self.assertIn("subhead", context.exception.message_dict)

    def test_account_opening_balance_rejects_negative_values(self):
        bad_account = AccountInformation(
            company=self.company_a,
            subhead=self.subhead_a,
            name="Negative balance",
            opening_balance=Decimal("-1.00"),
        )
        with self.assertRaises(ValidationError) as context:
            bad_account.full_clean()
        self.assertIn("opening_balance", context.exception.message_dict)

    def test_creating_main_head_uses_url_tenant_and_records_audit(self):
        self.login_editor()
        response = self.client.post(
            self.url("accounting_save", kind="main-heads"),
            {
                "company": str(self.company_b.pk),  # must be ignored
                "code": "200",
                "name": "Current Assets A",
                "account_type": "Asset",
                "is_active": "on",
            },
        )
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertTrue(body["success"])
        created = AccountMainHead.objects.get(pk=body["item"]["id"])
        self.assertEqual(created.company_id, self.company_a.pk)
        self.assertEqual(created.created_by_id, self.editor.pk)
        self.assertEqual(created.created_by_username, self.editor.get_username())
        event = CompanyActivityEvent.objects.get(
            company=self.company_a,
            module_key="accounting",
            entity_type="main-heads",
            record_pk=created.pk,
        )
        self.assertEqual(event.action, "create")
        self.assertEqual(event.actor_username, self.editor.get_username())

    def test_editing_foreign_tenant_record_returns_404(self):
        self.login_editor()
        response = self.client.post(
            self.url("accounting_save", kind="main-heads"),
            {
                "id": str(self.head_b.pk),
                "code": "100",
                "name": "Attempted tenant escape",
                "is_active": "on",
            },
        )
        self.assertEqual(response.status_code, 404)
        self.head_b.refresh_from_db()
        self.assertEqual(self.head_b.name, "Assets Tenant B")

    def test_editing_own_record_records_update_activity(self):
        self.login_editor()
        response = self.client.post(
            self.url("accounting_save", kind="main-heads"),
            {
                "id": str(self.head_a.pk),
                "code": "100",
                "name": "Assets Tenant A Updated",
                "account_type": "Asset",
                "is_active": "on",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.head_a.refresh_from_db()
        self.assertEqual(self.head_a.name, "Assets Tenant A Updated")
        self.assertTrue(
            CompanyActivityEvent.objects.filter(
                company=self.company_a,
                module_key="accounting",
                entity_type="main-heads",
                record_pk=self.head_a.pk,
                action="update",
            ).exists()
        )

    def test_referenced_main_head_cannot_be_deleted(self):
        self.login_editor()
        response = self.client.post(
            self.url(
                "accounting_delete",
                kind="main-heads",
                item_id=self.head_a.pk,
            )
        )
        self.assertEqual(response.status_code, 409)
        self.assertTrue(AccountMainHead.objects.filter(pk=self.head_a.pk).exists())

    def test_transport_delete_is_audited_and_scoped(self):
        self.login_editor()
        response = self.client.post(
            self.url(
                "accounting_delete",
                kind="transports",
                item_id=self.transport_a.pk,
            )
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            TransportInformation.objects.filter(pk=self.transport_a.pk).exists()
        )
        self.assertTrue(
            CompanyActivityEvent.objects.filter(
                company=self.company_a,
                entity_type="transports",
                record_pk=self.transport_a.pk,
                action="delete",
            ).exists()
        )
        self.assertTrue(
            TransportInformation.objects.filter(pk=self.transport_b.pk).exists()
        )

    def test_activity_feed_is_tenant_scoped(self):
        CompanyActivityEvent.objects.create(
            company=self.company_a,
            actor=self.editor,
            actor_username=self.editor.get_username(),
            module_key="accounting",
            entity_type="accounts",
            record_pk=self.account_a.pk,
            record_label=self.account_a.name,
            action="create",
        )
        CompanyActivityEvent.objects.create(
            company=self.company_b,
            actor=self.other_user,
            actor_username=self.other_user.get_username(),
            module_key="accounting",
            entity_type="accounts",
            record_pk=self.account_b.pk,
            record_label=self.account_b.name,
            action="create",
        )
        self.login_editor()
        response = self.client.get(self.url("accounting_activity"))
        self.assertEqual(response.status_code, 200)
        items = response.json()["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["record_label"], self.account_a.name)

    def test_infinite_scroll_page_boundaries_and_end_state(self):
        TransportInformation.objects.bulk_create([
            TransportInformation(
                company=self.company_a, name=f"Bulk Transport {i:02d}"
            )
            for i in range(21)
        ])
        self.login_editor()
        url = self.url("accounting_list", kind="transports")
        first = self.client.get(url, {"page": "1"})
        second = self.client.get(url, {"page": "2"})
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        one = first.json()
        two = second.json()
        self.assertEqual(one["count"], 22)
        self.assertEqual(len(one["items"]), 20)
        self.assertEqual(len(two["items"]), 2)
        self.assertTrue(one["has_more"])
        self.assertFalse(two["has_more"])
        self.assertEqual(one["next_page"], 2)
        self.assertIsNone(two["next_page"])
        self.assertTrue(
            {item["id"] for item in one["items"]}.isdisjoint(
                {item["id"] for item in two["items"]}
            )
        )

    def test_subhead_create_api_returns_generated_code_and_audits_it(self):
        """Generated identifiers must be visible to the frontend and audit trail."""
        self.login_editor()
        response = self.client.post(
            self.url("accounting_save", kind="subheads"),
            {
                "main_head": str(self.head_a.pk),
                "name": "A Newly Registered Sub Head",
                "short_name": "NR",
                "frequency": AccountSubHead.Frequency.APPLICATION,
                "is_active": "on",
            },
        )
        self.assertEqual(response.status_code, 201)
        item = response.json()["item"]
        self.assertEqual(item["code"], "10002")
        created = AccountSubHead.objects.get(pk=item["id"])
        self.assertEqual(created.company_id, self.company_a.pk)
        self.assertEqual(created.code, item["code"])

        detail = self.client.get(
            self.url("accounting_list", kind="subheads"),
            {"q": "10002"},
        )
        self.assertEqual(detail.status_code, 200)
        self.assertEqual([row["id"] for row in detail.json()["items"]], [created.pk])

        event = CompanyActivityEvent.objects.get(
            company=self.company_a,
            module_key="accounting",
            entity_type="subheads",
            record_pk=created.pk,
            action="create",
        )
        self.assertEqual(event.changed_fields["code"]["after"], created.code)

    def test_account_create_api_returns_generated_number_and_audits_it(self):
        """Accounts use a prefix based on the Sub Head short name."""
        self.login_editor()
        response = self.client.post(
            self.url("accounting_save", kind="accounts"),
            {
                "subhead": str(self.subhead_a.pk),
                "name": "A Numbered Customer",
                "balance_type": AccountInformation.BalanceType.RECEIVE,
                "opening_balance": "0.00",
                "is_active": "on",
            },
        )
        self.assertEqual(response.status_code, 201)
        item = response.json()["item"]
        # subhead_a lacks a short name: fallback is SH + generated code.
        self.assertEqual(item["account_number"], "SH10001-2")
        created = AccountInformation.objects.get(pk=item["id"])
        self.assertEqual(created.company_id, self.company_a.pk)
        self.assertEqual(created.account_number, item["account_number"])

        search = self.client.get(
            self.url("accounting_list", kind="accounts"),
            {"q": "SH10001-2"},
        )
        self.assertEqual(search.status_code, 200)
        self.assertEqual([row["id"] for row in search.json()["items"]], [created.pk])

        event = CompanyActivityEvent.objects.get(
            company=self.company_a,
            module_key="accounting",
            entity_type="accounts",
            record_pk=created.pk,
            action="create",
        )
        self.assertEqual(
            event.changed_fields["account_number"]["after"], created.account_number
        )

    def test_unknown_sections_return_404(self):
        self.login_editor()
        response = self.client.get(
            self.url("accounting_list", kind="not-registered")
        )
        self.assertEqual(response.status_code, 404)

    def test_standalone_forms_and_main_register_render(self):
        self.login_editor()
        endpoints = (
            self.url("accounting_subheads"),
            self.url("accounting_accounts"),
            self.url("accounting_transports"),
            self.url("accounting_create", kind="main-heads"),
            self.url("accounting_create", kind="subheads"),
            self.url("accounting_create", kind="accounts"),
            self.url("accounting_create", kind="transports"),
            self.url(
                "accounting_edit", kind="accounts", item_id=self.account_a.pk
            ),
        )
        for url in endpoints:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)


class AccountingNumberingTests(TestCase):
    """Regression tests for the A01/A02 model-level numbering service.

    These tests exercise model saves against Django's isolated test database.
    They cover tenant-local sequences, imported identifiers, edits, validation,
    and persistence, but do not substitute for a real multi-connection MySQL
    concurrency test in the deployment environment.
    """

    @classmethod
    def setUpTestData(cls):
        cls.company_a = Company.objects.create(
            name="Numbering Company A",
            code="NUM-A",
            slug="numbering-company-a",
        )
        cls.company_b = Company.objects.create(
            name="Numbering Company B",
            code="NUM-B",
            slug="numbering-company-b",
        )
        cls.head_a = AccountMainHead.objects.create(
            company=cls.company_a,
            code="105",
            name="Numbering Main Head A",
            account_type="Asset",
        )
        cls.head_b = AccountMainHead.objects.create(
            company=cls.company_b,
            code="105",
            name="Numbering Main Head B",
            account_type="Asset",
        )
        cls.head_a_other = AccountMainHead.objects.create(
            company=cls.company_a,
            code="106",
            name="Other Main Head A",
            account_type="Asset",
        )
        cls.head_a_text = AccountMainHead.objects.create(
            company=cls.company_a,
            code="EXP",
            name="Non-numeric Main Head A",
            account_type="Expense",
        )

    def setUp(self):
        self.subhead_counter = 0
        self.account_counter = 0

    def make_subhead(self, *, company=None, main_head=None, name=None, **extra):
        company = company or self.company_a
        if main_head is None:
            main_head = (
                self.head_b if company.pk == self.company_b.pk else self.head_a
            )
        self.subhead_counter += 1
        return AccountSubHead.objects.create(
            company=company,
            main_head=main_head,
            name=name or f"Numbered Sub Head {self.subhead_counter}",
            **extra,
        )

    def make_account(self, *, subhead, company=None, name=None, **extra):
        self.account_counter += 1
        return AccountInformation.objects.create(
            company=company or subhead.company,
            subhead=subhead,
            name=name or f"Numbered Account {self.account_counter}",
            **extra,
        )

    def test_subhead_generates_two_digit_sequence_using_numeric_main_head(self):
        first = self.make_subhead(name="First")
        second = self.make_subhead(name="Second")
        self.assertEqual(first.code, "10501")
        self.assertEqual(second.code, "10502")
        self.assertEqual(
            list(
                AccountSubHead.objects.filter(pk__in=[first.pk, second.pk])
                .order_by("pk")
                .values_list("code", flat=True)
            ),
            ["10501", "10502"],
        )

    def test_subhead_separate_companies_can_use_same_code(self):
        first = self.make_subhead(company=self.company_a)
        other_tenant = self.make_subhead(company=self.company_b)
        self.assertEqual(first.code, "10501")
        self.assertEqual(other_tenant.code, "10501")
        self.assertNotEqual(first.company_id, other_tenant.company_id)

    def test_subhead_separate_main_heads_use_their_own_sequence(self):
        first = self.make_subhead()
        other = self.make_subhead(main_head=self.head_a_other)
        self.assertEqual(first.code, "10501")
        self.assertEqual(other.code, "10601")

    def test_subhead_non_numeric_main_head_uses_hyphen(self):
        first = self.make_subhead(main_head=self.head_a_text)
        second = self.make_subhead(main_head=self.head_a_text)
        self.assertEqual(first.code, "EXP-01")
        self.assertEqual(second.code, "EXP-02")

    def test_subhead_imported_code_is_preserved_and_sequence_advances(self):
        imported = self.make_subhead(name="Imported Sub Head", code="10520")
        generated = self.make_subhead(name="Following Sub Head")
        self.assertEqual(imported.code, "10520")
        self.assertEqual(generated.code, "10521")

    def test_subhead_ignores_unrelated_legacy_codes(self):
        imported = self.make_subhead(name="Special Legacy Code", code="LEGACY")
        generated = self.make_subhead(name="First Numbered Code")
        self.assertEqual(imported.code, "LEGACY")
        self.assertEqual(generated.code, "10501")

    def test_subhead_edit_keeps_code_even_after_main_head_change(self):
        subhead = self.make_subhead()
        original = subhead.code
        subhead.main_head = self.head_a_other
        subhead.name = "Changed Main Head"
        subhead.save(update_fields={"main_head", "name"})
        subhead.refresh_from_db()
        self.assertEqual(subhead.code, original)
        self.assertEqual(subhead.main_head_id, self.head_a_other.pk)

    def test_missing_legacy_subhead_code_is_saved_with_update_fields(self):
        first = self.make_subhead(name="Numbered First")
        legacy = self.make_subhead(name="Legacy With Missing Code")
        # Simulate a pre-A01 row. Bypass save ONLY for this test fixture.
        AccountSubHead.objects.filter(pk=legacy.pk).update(code=None)
        legacy.refresh_from_db()
        self.assertIsNone(legacy.code)
        legacy.name = "Legacy Row Repaired"
        legacy.save(update_fields={"name"})
        legacy.refresh_from_db()
        self.assertEqual(first.code, "10501")
        self.assertEqual(legacy.code, "10502")
        self.assertEqual(legacy.name, "Legacy Row Repaired")

    def test_failed_subhead_save_does_not_leave_generated_code(self):
        self.make_subhead(name="Repeated Name")
        attempted = AccountSubHead(
            company=self.company_a,
            main_head=self.head_a,
            name="Repeated Name",
        )
        with self.assertRaises(ValidationError):
            attempted.save()
        self.assertIsNone(attempted.code)
        self.assertIsNone(attempted.pk)
        self.assertEqual(
            AccountSubHead.objects.filter(company=self.company_a).count(), 1
        )

    def test_duplicate_explicit_subhead_code_is_rejected(self):
        first = self.make_subhead(name="Original")
        attempted = AccountSubHead(
            company=self.company_a,
            main_head=self.head_a,
            name="Another Name",
            code=first.code,
        )
        with self.assertRaises(ValidationError):
            attempted.save()
        self.assertIsNone(attempted.pk)

    def test_account_numbers_use_normalized_short_name(self):
        first_subhead = self.make_subhead(name="Wholesale Customers", short_name="W C")
        second_subhead = self.make_subhead(name="Wholesale Suppliers", short_name="w-c")
        first = self.make_account(subhead=first_subhead)
        second = self.make_account(subhead=second_subhead)
        self.assertEqual(first.account_number, "WC-1")
        self.assertEqual(second.account_number, "WC-2")

    def test_account_numbers_restart_in_another_company(self):
        subhead_a = self.make_subhead(company=self.company_a, short_name="WC")
        subhead_b = self.make_subhead(company=self.company_b, short_name="WC")
        first = self.make_account(subhead=subhead_a)
        other = self.make_account(subhead=subhead_b)
        self.assertEqual(first.account_number, "WC-1")
        self.assertEqual(other.account_number, "WC-1")
        self.assertNotEqual(first.company_id, other.company_id)

    def test_imported_account_number_is_preserved_and_next_advances(self):
        subhead = self.make_subhead(short_name="WC")
        imported = self.make_account(
            subhead=subhead,
            name="Imported Customer",
            account_number="WC-1654",
            manual_account_number="MANUAL-99",
        )
        generated = self.make_account(subhead=subhead, name="New Customer")
        self.assertEqual(imported.account_number, "WC-1654")
        self.assertEqual(imported.manual_account_number, "MANUAL-99")
        self.assertEqual(generated.account_number, "WC-1655")

    def test_nonmatching_imported_account_number_is_preserved(self):
        subhead = self.make_subhead(short_name="WC")
        imported = self.make_account(
            subhead=subhead,
            name="External Legacy Account",
            account_number="EXTERNAL-42",
        )
        generated = self.make_account(subhead=subhead, name="New Numbered Account")
        self.assertEqual(imported.account_number, "EXTERNAL-42")
        self.assertEqual(generated.account_number, "WC-1")

    def test_account_without_short_name_uses_generated_subhead_code(self):
        subhead = self.make_subhead(short_name="")
        account = self.make_account(subhead=subhead)
        self.assertEqual(subhead.code, "10501")
        self.assertEqual(account.account_number, "SH10501-1")

    def test_edit_account_keeps_number_after_subhead_change(self):
        source_subhead = self.make_subhead(name="Original", short_name="WC")
        destination_subhead = self.make_subhead(name="Destination", short_name="RE")
        account = self.make_account(subhead=source_subhead)
        original = account.account_number
        account.subhead = destination_subhead
        account.name = "Renamed Account"
        account.save(update_fields={"subhead", "name"})
        account.refresh_from_db()
        self.assertEqual(account.account_number, original)
        self.assertEqual(account.subhead_id, destination_subhead.pk)
        self.assertEqual(account.name, "Renamed Account")

    def test_missing_legacy_account_number_saved_with_update_fields(self):
        subhead = self.make_subhead(short_name="WC")
        first = self.make_account(subhead=subhead, name="Existing Account")
        legacy = self.make_account(subhead=subhead, name="Unnumbered Legacy Account")
        # Simulate a pre-A02 row. Bypass save ONLY for this test fixture.
        AccountInformation.objects.filter(pk=legacy.pk).update(account_number=None)
        legacy.refresh_from_db()
        self.assertIsNone(legacy.account_number)
        legacy.name = "Repaired Legacy Account"
        legacy.save(update_fields={"name"})
        legacy.refresh_from_db()
        self.assertEqual(first.account_number, "WC-1")
        self.assertEqual(legacy.account_number, "WC-2")
        self.assertEqual(legacy.name, "Repaired Legacy Account")

    def test_failed_account_save_restores_unsaved_generated_number(self):
        subhead = self.make_subhead(short_name="WC")
        attempted = AccountInformation(
            company=self.company_a,
            subhead=subhead,
            name="Invalid Balance Account",
            opening_balance=Decimal("-10.00"),
        )
        with self.assertRaises(ValidationError):
            attempted.save()
        self.assertIsNone(attempted.account_number)
        self.assertIsNone(attempted.pk)
        self.assertFalse(
            AccountInformation.objects.filter(company=self.company_a).exists()
        )

    def test_duplicate_explicit_account_number_is_rejected(self):
        subhead = self.make_subhead(short_name="WC")
        existing = self.make_account(subhead=subhead, name="Existing Customer")
        duplicate = AccountInformation(
            company=self.company_a,
            subhead=subhead,
            name="Different Customer",
            account_number=existing.account_number,
        )
        with self.assertRaises(ValidationError):
            duplicate.save()
        self.assertIsNone(duplicate.pk)

    def test_noop_update_fields_does_not_assign_new_numbers(self):
        subhead = self.make_subhead(short_name="WC")
        account = self.make_account(subhead=subhead)
        # Legacy missing values; an explicit empty update_fields must stay a no-op.
        AccountSubHead.objects.filter(pk=subhead.pk).update(code=None)
        AccountInformation.objects.filter(pk=account.pk).update(account_number=None)
        subhead.refresh_from_db()
        account.refresh_from_db()
        subhead.save(update_fields=[])
        account.save(update_fields=[])
        subhead.refresh_from_db()
        account.refresh_from_db()
        self.assertIsNone(subhead.code)
        self.assertIsNone(account.account_number)


class AccountingReferenceDataTests(TestCase):
    """A05 reference lists, string choices, authorization and audit regression.

    The four dictionaries belong to the Accounting app. AccountInformation
    deliberately continues to store their *names* as text, never foreign keys.
    All HTTP calls use the real company-scoped Accounting routes.
    """

    REFERENCE_TYPES = (
        ("unit-projects", AccountingUnitProject, "unit_project_name", "unit_projects", "Mill Unit A", "UNIT-A"),
        ("regions", AccountingRegion, "region_name", "regions", "Dhaka North", "REG-A"),
        ("territories", AccountingTerritory, "territory_reference", "territories", "Territory East", "TER-A"),
        ("routes", AccountingRoute, "route_reference", "routes", "Route Central", "RTE-A"),
    )

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.editor = User.objects.create_user(
            username="a05_editor", password="test-password-a05"
        )
        cls.viewer = User.objects.create_user(
            username="a05_viewer", password="test-password-a05"
        )
        cls.other_editor = User.objects.create_user(
            username="a05_other_editor", password="test-password-a05"
        )
        cls.unassigned = User.objects.create_user(
            username="a05_unassigned", password="test-password-a05"
        )

        cls.company_a = Company.objects.create(
            name="Reference Tenant A", code="A05-A", slug="a05-reference-tenant-a"
        )
        cls.company_b = Company.objects.create(
            name="Reference Tenant B", code="A05-B", slug="a05-reference-tenant-b"
        )
        for company in (cls.company_a, cls.company_b):
            CompanyModule.objects.create(
                company=company,
                module_key="accounting",
                module_name="Accounts",
                is_active=True,
            )

        role_a = CompanyRole.objects.create(
            company=cls.company_a,
            name="A05 Editor",
            code="a05-editor",
            permissions=["workspace.view"],
            module_permissions={
                "accounting": ["view", "create", "edit", "delete"]
            },
        )
        viewer_role = CompanyRole.objects.create(
            company=cls.company_a,
            name="A05 Viewer",
            code="a05-viewer",
            permissions=["workspace.view"],
            module_permissions={"accounting": ["view"]},
        )
        role_b = CompanyRole.objects.create(
            company=cls.company_b,
            name="A05 Editor",
            code="a05-editor",
            permissions=["workspace.view"],
            module_permissions={
                "accounting": ["view", "create", "edit", "delete"]
            },
        )
        CompanyMembership.objects.create(
            company=cls.company_a, user=cls.editor, role=role_a
        )
        CompanyMembership.objects.create(
            company=cls.company_a, user=cls.viewer, role=viewer_role
        )
        CompanyMembership.objects.create(
            company=cls.company_b, user=cls.other_editor, role=role_b
        )
        cls.main_head = AccountMainHead.objects.create(
            company=cls.company_a, code="800", name="A05 Main Head"
        )
        cls.subhead = AccountSubHead.objects.create(
            company=cls.company_a,
            main_head=cls.main_head,
            name="A05 Customers",
            short_name="A05",
        )
        cls.foreign_head = AccountMainHead.objects.create(
            company=cls.company_b, code="800", name="Foreign A05 Main Head"
        )
        cls.foreign_subhead = AccountSubHead.objects.create(
            company=cls.company_b,
            main_head=cls.foreign_head,
            name="Foreign A05 Customers",
            short_name="A05",
        )

        cls.own_references = {}
        cls.foreign_references = {}
        for kind, model, field, lookup, name, code in cls.REFERENCE_TYPES:
            cls.own_references[kind] = model.objects.create(
                company=cls.company_a,
                name=name,
                code=code,
                description=f"Reference for {kind}",
            )
            cls.foreign_references[kind] = model.objects.create(
                company=cls.company_b,
                name=f"Foreign {name}",
                code=f"B-{code}",
            )

    def url(self, route, *, company=None, **kwargs):
        return reverse(
            "companies:" + route,
            kwargs={"slug": (company or self.company_a).slug, **kwargs},
        )

    def login_editor(self):
        self.client.force_login(self.editor)

    def account_with_reference(self, field, value, *, name="A05 Linked Customer"):
        return AccountInformation.objects.create(
            company=self.company_a,
            subhead=self.subhead,
            name=name,
            **{field: value},
        )

    def test_reference_models_keep_unique_names_and_codes_inside_company(self):
        for kind, model, field, lookup, name, code in self.REFERENCE_TYPES:
            with self.subTest(kind=kind, identifier="name"):
                duplicate = model(
                    company=self.company_a, name=name, code=f"ALT-{code}"
                )
                with self.assertRaises(ValidationError) as exc:
                    duplicate.save()
                self.assertTrue(exc.exception.message_dict)
                self.assertIsNone(duplicate.pk)
            with self.subTest(kind=kind, identifier="code"):
                duplicate = model(
                    company=self.company_a, name=f"Different {name}", code=code
                )
                with self.assertRaises(ValidationError) as exc:
                    duplicate.save()
                self.assertTrue(exc.exception.message_dict)
                self.assertIsNone(duplicate.pk)

    def test_names_and_codes_can_repeat_in_different_companies(self):
        for kind, model, field, lookup, name, code in self.REFERENCE_TYPES:
            with self.subTest(kind=kind):
                other = model.objects.create(
                    company=self.company_b, name=name, code=code
                )
                self.assertEqual(other.company_id, self.company_b.pk)
                self.assertEqual(other.name, name)
                self.assertEqual(other.code, code)

    def test_optional_codes_are_null_and_records_are_normalized(self):
        for kind, model, field, lookup, name, code in self.REFERENCE_TYPES:
            with self.subTest(kind=kind):
                first = model.objects.create(
                    company=self.company_a,
                    name=f"  Extra {name}  ",
                    code="   ",
                    description="  Some details  ",
                )
                second = model.objects.create(
                    company=self.company_a, name=f"Another {name}", code=""
                )
                self.assertEqual(first.name, f"Extra {name}")
                self.assertIsNone(first.code)
                self.assertEqual(first.description, "Some details")
                self.assertIsNone(second.code)
                self.assertNotEqual(first.pk, second.pk)

    def test_reference_model_requires_a_nonempty_name(self):
        for kind, model, field, lookup, name, code in self.REFERENCE_TYPES:
            with self.subTest(kind=kind):
                with self.assertRaises(ValidationError) as exc:
                    model(company=self.company_a, name="   ").save()
                self.assertIn("name", exc.exception.message_dict)

    def test_unauthenticated_users_cannot_list_references(self):
        for kind, model, field, lookup, name, code in self.REFERENCE_TYPES:
            with self.subTest(kind=kind):
                response = self.client.get(self.url("accounting_list", kind=kind))
                self.assertEqual(response.status_code, 302)

    def test_unassigned_user_cannot_discover_reference_data(self):
        self.client.force_login(self.unassigned)
        for kind, model, field, lookup, name, code in self.REFERENCE_TYPES:
            with self.subTest(kind=kind):
                response = self.client.get(self.url("accounting_list", kind=kind))
                self.assertEqual(response.status_code, 404)

    def test_reference_listing_search_and_sort_are_tenant_scoped(self):
        self.login_editor()
        for kind, model, field, lookup, name, code in self.REFERENCE_TYPES:
            with self.subTest(kind=kind):
                url = self.url("accounting_list", kind=kind)
                response = self.client.get(
                    url, {"sort": "code", "direction": "desc"}
                )
                self.assertEqual(response.status_code, 200)
                data = response.json()
                self.assertTrue(data["success"])
                self.assertEqual(data["count"], 1)
                self.assertEqual(
                    [row["id"] for row in data["items"]],
                    [self.own_references[kind].pk],
                )
                self.assertEqual(data["items"][0]["code"], code)
                self.assertNotIn(
                    self.foreign_references[kind].pk,
                    [row["id"] for row in data["items"]],
                )
                foreign_search = self.client.get(url, {"q": f"Foreign {name}"})
                self.assertEqual(foreign_search.status_code, 200)
                self.assertEqual(foreign_search.json()["items"], [])
                by_code = self.client.get(url, {"q": code})
                self.assertEqual(
                    [row["id"] for row in by_code.json()["items"]],
                    [self.own_references[kind].pk],
                )

    def test_reference_lists_reject_unknown_sort_field_and_direction(self):
        self.login_editor()
        for kind, model, field, lookup, name, code in self.REFERENCE_TYPES:
            with self.subTest(kind=kind):
                url = self.url("accounting_list", kind=kind)
                self.assertEqual(self.client.get(url, {"sort": "company_id"}).status_code, 400)
                self.assertEqual(
                    self.client.get(
                        url, {"sort": "name", "direction": "sideways"}
                    ).status_code, 400
                )
                self.assertEqual(
                    self.client.get(url, {"status": "unknown"}).status_code, 400
                )

    def test_cross_tenant_workspace_and_record_edits_are_hidden(self):
        self.login_editor()
        for kind, model, field, lookup, name, code in self.REFERENCE_TYPES:
            with self.subTest(kind=kind):
                foreign = self.foreign_references[kind]
                self.assertEqual(
                    self.client.get(
                        self.url("accounting_list", company=self.company_b, kind=kind)
                    ).status_code, 404
                )
                edit = self.client.post(
                    self.url("accounting_save", kind=kind),
                    {"id": foreign.pk, "name": "Illegal change", "code": "ILLEGAL"},
                )
                self.assertEqual(edit.status_code, 404)
                delete = self.client.post(
                    self.url("accounting_delete", kind=kind, item_id=foreign.pk)
                )
                self.assertEqual(delete.status_code, 404)
                foreign.refresh_from_db()
                self.assertEqual(foreign.name, f"Foreign {name}")

    def test_viewer_can_read_but_cannot_create_update_or_delete_references(self):
        self.client.force_login(self.viewer)
        for kind, model, field, lookup, name, code in self.REFERENCE_TYPES:
            with self.subTest(kind=kind):
                record = self.own_references[kind]
                self.assertEqual(
                    self.client.get(self.url("accounting_list", kind=kind)).status_code,
                    200,
                )
                self.assertEqual(
                    self.client.post(
                        self.url("accounting_save", kind=kind),
                        {"name": "Blocked New Reference", "code": "BLOCKED"},
                    ).status_code, 403,
                )
                self.assertEqual(
                    self.client.post(
                        self.url("accounting_save", kind=kind),
                        {"id": record.pk, "name": "Blocked Update", "code": code},
                    ).status_code, 403,
                )
                self.assertEqual(
                    self.client.post(
                        self.url("accounting_delete", kind=kind, item_id=record.pk)
                    ).status_code, 403,
                )
                record.refresh_from_db()
                self.assertEqual(record.name, name)

    def test_disabled_accounting_module_denies_reference_data(self):
        CompanyModule.objects.filter(
            company=self.company_a, module_key="accounting"
        ).update(is_active=False)
        self.login_editor()
        for kind, model, field, lookup, name, code in self.REFERENCE_TYPES:
            with self.subTest(kind=kind):
                self.assertEqual(
                    self.client.get(self.url("accounting_list", kind=kind)).status_code,
                    403,
                )
                self.assertEqual(
                    self.client.post(
                        self.url("accounting_save", kind=kind),
                        {"name": "Blocked Reference"},
                    ).status_code, 403,
                )

    def test_reference_create_edit_delete_and_audit_for_all_kinds(self):
        self.login_editor()
        for kind, model, field, lookup, name, code in self.REFERENCE_TYPES:
            with self.subTest(kind=kind):
                create = self.client.post(
                    self.url("accounting_save", kind=kind),
                    {
                        "name": f"Second {name}",
                        "code": f"NEW-{code}",
                        "description": "Created via API",
                        "is_active": "on",
                        "company": str(self.company_b.pk),  # must be ignored
                    },
                )
                self.assertEqual(create.status_code, 201)
                created_data = create.json()["item"]
                created = model.objects.get(pk=created_data["id"])
                self.assertEqual(created.company_id, self.company_a.pk)
                self.assertEqual(created.created_by_id, self.editor.pk)
                self.assertEqual(created.created_by_username, self.editor.get_username())
                self.assertEqual(created_data["description"], "Created via API")
                self.assertTrue(
                    CompanyActivityEvent.objects.filter(
                        company=self.company_a,
                        entity_type=kind,
                        record_pk=created.pk,
                        action="create",
                    ).exists()
                )

                update = self.client.post(
                    self.url("accounting_save", kind=kind),
                    {
                        "id": str(created.pk),
                        "name": f"Updated {name}",
                        "code": f"UPD-{code}",
                        "description": "Updated via API",
                        "is_active": "on",
                    },
                )
                self.assertEqual(update.status_code, 200)
                created.refresh_from_db()
                self.assertEqual(created.name, f"Updated {name}")
                self.assertEqual(created.updated_by_id, self.editor.pk)
                self.assertTrue(
                    CompanyActivityEvent.objects.filter(
                        company=self.company_a,
                        entity_type=kind,
                        record_pk=created.pk,
                        action="update",
                    ).exists()
                )

                delete = self.client.post(
                    self.url("accounting_delete", kind=kind, item_id=created.pk)
                )
                self.assertEqual(delete.status_code, 200)
                self.assertFalse(model.objects.filter(pk=created.pk).exists())
                self.assertTrue(
                    CompanyActivityEvent.objects.filter(
                        company=self.company_a,
                        entity_type=kind,
                        record_pk=created.pk,
                        action="delete",
                    ).exists()
                )

    def test_reference_list_filters_status_and_has_stable_pagination(self):
        self.login_editor()
        for kind, model, field, lookup, name, code in self.REFERENCE_TYPES:
            with self.subTest(kind=kind):
                model.objects.create(
                    company=self.company_a,
                    name=f"Inactive {name}",
                    is_active=False,
                )
                url = self.url("accounting_list", kind=kind)
                all_records = self.client.get(url, {"status": "all"}).json()
                active_records = self.client.get(url, {"status": "active"}).json()
                inactive_records = self.client.get(url, {"status": "inactive"}).json()
                self.assertEqual(all_records["count"], 2)
                self.assertEqual(active_records["count"], 1)
                self.assertEqual(inactive_records["count"], 1)
                # Bulk insert bypasses validation only for test fixtures.
                model.objects.bulk_create([
                    model(company=self.company_a, name=f"Paged {kind} {i:02d}")
                    for i in range(20)
                ])
                first = self.client.get(url, {"page": 1, "sort": "name"}).json()
                second = self.client.get(url, {"page": 2, "sort": "name"}).json()
                self.assertEqual(first["count"], 22)
                self.assertEqual(len(first["items"]), 20)
                self.assertEqual(len(second["items"]), 2)
                self.assertTrue(first["has_more"])
                self.assertFalse(second["has_more"])
                self.assertIsNone(second["next_page"])
                self.assertTrue(
                    {item["id"] for item in first["items"]}.isdisjoint(
                        {item["id"] for item in second["items"]}
                    )
                )

    def test_company_lookups_contain_all_four_active_reference_lists(self):
        self.login_editor()
        response = self.client.get(
            self.url("accounting_list", kind="accounts"),
            {"lookups": "1"},
        )
        self.assertEqual(response.status_code, 200)
        lookups = response.json()["lookups"]
        for kind, model, field, key, name, code in self.REFERENCE_TYPES:
            with self.subTest(kind=kind):
                self.assertIn(key, lookups)
                self.assertEqual(
                    lookups[key],
                    [{
                        "id": self.own_references[kind].pk,
                        "code": code,
                        "name": name,
                        "value": name,  # existing AccountInformation string format
                    }],
                )
        self.assertIn("main_heads", lookups)
        self.assertIn("subheads", lookups)
        self.assertIn("account_types", lookups)
        self.assertIn("frequencies", lookups)
        self.assertIn("balance_types", lookups)

    def test_inactive_references_disappear_from_lookups_not_existing_data(self):
        for kind, model, field, key, name, code in self.REFERENCE_TYPES:
            model.objects.filter(pk=self.own_references[kind].pk).update(
                is_active=False
            )
        self.login_editor()
        response = self.client.get(
            self.url("accounting_list", kind="subheads"),
            {"lookups": "1"},
        )
        self.assertEqual(response.status_code, 200)
        for kind, model, field, key, name, code in self.REFERENCE_TYPES:
            with self.subTest(kind=kind):
                self.assertEqual(response.json()["lookups"][key], [])
                self.assertTrue(model.objects.filter(pk=self.own_references[kind].pk).exists())

    def test_account_create_form_populates_company_only_choices(self):
        self.login_editor()
        response = self.client.get(self.url("accounting_create", kind="accounts"))
        self.assertEqual(response.status_code, 200)
        form = response.context["form"]
        for kind, model, field, lookup, name, code in self.REFERENCE_TYPES:
            with self.subTest(kind=kind):
                choices = dict(form.fields[field].choices)
                self.assertIn(name, choices)
                self.assertNotIn(f"Foreign {name}", choices)
                self.assertEqual(choices[name], name)

    def test_account_form_retains_text_widget_when_no_active_choices_exist(self):
        for kind, model, field, lookup, name, code in self.REFERENCE_TYPES:
            model.objects.filter(company=self.company_a).update(is_active=False)
        self.login_editor()
        response = self.client.get(self.url("accounting_create", kind="accounts"))
        self.assertEqual(response.status_code, 200)
        form = response.context["form"]
        for kind, model, field, lookup, name, code in self.REFERENCE_TYPES:
            with self.subTest(kind=kind):
                self.assertEqual(form.fields[field].widget.__class__.__name__, "TextInput")

    def test_existing_historical_reference_value_remains_editable(self):
        account = self.account_with_reference(
            "region_name", "Legacy Unregistered Region"
        )
        self.login_editor()
        response = self.client.get(
            self.url("accounting_edit", kind="accounts", item_id=account.pk)
        )
        self.assertEqual(response.status_code, 200)
        choices = dict(response.context["form"].fields["region_name"].choices)
        self.assertIn("Legacy Unregistered Region", choices)
        self.assertIn("Dhaka North", choices)
        self.assertIn("existing value", choices["Legacy Unregistered Region"])
        # Saving an unrelated account field does not erase the historical value.
        update = self.client.post(
            self.url("accounting_save", kind="accounts"),
            {
                "id": str(account.pk),
                "subhead": str(self.subhead.pk),
                "name": "Updated Historical Account",
                "region_name": "Legacy Unregistered Region",
                "balance_type": "P",
                "opening_balance": "0.00",
                "is_active": "on",
            },
        )
        self.assertEqual(update.status_code, 200)
        account.refresh_from_db()
        self.assertEqual(account.region_name, "Legacy Unregistered Region")

    def test_account_create_persists_reference_names_not_ids(self):
        self.login_editor()
        data = {
            "subhead": str(self.subhead.pk),
            "name": "Customer Linked to A05 Masters",
            "balance_type": "P",
            "opening_balance": "0.00",
            "is_active": "on",
        }
        for kind, model, field, lookup, name, code in self.REFERENCE_TYPES:
            data[field] = name
        response = self.client.post(
            self.url("accounting_save", kind="accounts"), data
        )
        self.assertEqual(response.status_code, 201)
        account = AccountInformation.objects.get(pk=response.json()["item"]["id"])
        for kind, model, field, lookup, name, code in self.REFERENCE_TYPES:
            with self.subTest(kind=kind):
                self.assertEqual(getattr(account, field), name)
                self.assertEqual(response.json()["item"][field], name)
                self.assertNotEqual(getattr(account, field), str(self.own_references[kind].pk))

    def test_account_save_rejects_foreign_and_unregistered_reference_names(self):
        self.login_editor()
        for kind, model, field, lookup, name, code in self.REFERENCE_TYPES:
            with self.subTest(kind=kind):
                data = {
                    "subhead": str(self.subhead.pk),
                    "name": f"Blocked Customer {kind}",
                    "balance_type": "P",
                    "opening_balance": "0.00",
                    field: f"Foreign {name}",
                    "is_active": "on",
                }
                response = self.client.post(
                    self.url("accounting_save", kind="accounts"), data
                )
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.json()["errors"])
                self.assertFalse(
                    AccountInformation.objects.filter(
                        company=self.company_a, name=f"Blocked Customer {kind}"
                    ).exists()
                )
                data[field] = "Unregistered Choice"
                response = self.client.post(
                    self.url("accounting_save", kind="accounts"), data
                )
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.json()["errors"])

    def test_cannot_delete_references_used_by_accounts_by_name(self):
        self.login_editor()
        for kind, model, field, lookup, name, code in self.REFERENCE_TYPES:
            with self.subTest(kind=kind):
                self.account_with_reference(
                    field, name, name=f"Account using {kind} name"
                )
                ref = self.own_references[kind]
                response = self.client.post(
                    self.url("accounting_delete", kind=kind, item_id=ref.pk)
                )
                self.assertEqual(response.status_code, 409)
                self.assertTrue(model.objects.filter(pk=ref.pk).exists())

    def test_cannot_delete_references_used_by_accounts_by_code(self):
        self.login_editor()
        for kind, model, field, lookup, name, code in self.REFERENCE_TYPES:
            with self.subTest(kind=kind):
                self.account_with_reference(
                    field, code, name=f"Account using {kind} code"
                )
                ref = self.own_references[kind]
                response = self.client.post(
                    self.url("accounting_delete", kind=kind, item_id=ref.pk)
                )
                self.assertEqual(response.status_code, 409)
                self.assertTrue(model.objects.filter(pk=ref.pk).exists())

    def test_cannot_rename_or_recode_reference_used_by_accounts(self):
        self.login_editor()
        for kind, model, field, lookup, name, code in self.REFERENCE_TYPES:
            with self.subTest(kind=kind):
                self.account_with_reference(
                    field, name, name=f"Account referencing {kind}"
                )
                ref = self.own_references[kind]
                for changed in (
                    {"name": f"Renamed {name}", "code": code},
                    {"name": name, "code": f"CHANGED-{code}"},
                ):
                    response = self.client.post(
                        self.url("accounting_save", kind=kind),
                        {"id": ref.pk, "is_active": "on", **changed},
                    )
                    self.assertEqual(response.status_code, 409)
                    ref.refresh_from_db()
                    self.assertEqual(ref.name, name)
                    self.assertEqual(ref.code, code)

    def test_used_reference_can_change_description_and_active_status(self):
        self.login_editor()
        for kind, model, field, lookup, name, code in self.REFERENCE_TYPES:
            with self.subTest(kind=kind):
                self.account_with_reference(
                    field, name, name=f"Reference account {kind}"
                )
                ref = self.own_references[kind]
                response = self.client.post(
                    self.url("accounting_save", kind=kind),
                    {
                        "id": ref.pk, "name": name, "code": code,
                        "description": "Updated metadata", "is_active": "false",
                    },
                )
                self.assertEqual(response.status_code, 200)
                ref.refresh_from_db()
                self.assertEqual(ref.description, "Updated metadata")
                self.assertFalse(ref.is_active)
                account = AccountInformation.objects.get(
                    company=self.company_a, name=f"Reference account {kind}"
                )
                self.assertEqual(getattr(account, field), name)

    def test_reference_name_is_bounded_by_destination_account_field_length(self):
        self.login_editor()
        scenarios = (
            ("regions", AccountingRegion, "region_name", 121),
            ("territories", AccountingTerritory, "territory_reference", 81),
            ("routes", AccountingRoute, "route_reference", 81),
        )
        for kind, model, field, length in scenarios:
            with self.subTest(kind=kind):
                response = self.client.post(
                    self.url("accounting_save", kind=kind),
                    {"name": "X" * length, "code": "OVERLIMIT"},
                )
                self.assertEqual(response.status_code, 400)
                self.assertIn("name", response.json()["errors"])
                self.assertFalse(
                    model.objects.filter(
                        company=self.company_a, name="X" * length
                    ).exists()
                )

    def test_reference_standalone_forms_render_for_all_four_kinds(self):
        self.login_editor()
        for kind, model, field, lookup, name, code in self.REFERENCE_TYPES:
            with self.subTest(kind=kind):
                create = self.client.get(self.url("accounting_create", kind=kind))
                edit = self.client.get(
                    self.url(
                        "accounting_edit", kind=kind,
                        item_id=self.own_references[kind].pk,
                    )
                )
                self.assertEqual(create.status_code, 200)
                self.assertEqual(edit.status_code, 200)
                self.assertIn("name", create.context["form"].fields)
                self.assertIn("code", create.context["form"].fields)

    def test_reference_audit_feed_is_tenant_scoped_and_filterable(self):
        self.login_editor()
        created = self.client.post(
            self.url("accounting_save", kind="regions"),
            {"name": "Region Audit Test", "code": "AUD-REG"},
        )
        self.assertEqual(created.status_code, 201)
        other = CompanyActivityEvent.objects.create(
            company=self.company_b,
            actor=self.other_editor,
            actor_username=self.other_editor.get_username(),
            module_key="accounting",
            entity_type="regions",
            record_pk=self.foreign_references["regions"].pk,
            record_label="Foreign Region Audit",
            action="create",
        )
        response = self.client.get(
            self.url("accounting_activity"), {"kind": "regions"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["count"], 1)
        self.assertEqual(response.json()["items"][0]["entity_type"], "regions")
        self.assertNotEqual(response.json()["items"][0]["record_id"], other.record_pk)


class AccountingPrivatePhotoTests(TestCase):
    """A06 authenticated account-photo integration and filesystem regression.

    Every test uses a disposable storage root, never the application's real
    MEDIA_ROOT or ACCOUNTING_PRIVATE_MEDIA_ROOT. Django TestCase wraps each test
    in a transaction; on_commit cleanup must be explicitly captured/executed.
    """

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.editor = User.objects.create_user(
            username="a06_photo_editor", password="a06-test-password"
        )
        cls.viewer = User.objects.create_user(
            username="a06_photo_viewer", password="a06-test-password"
        )
        cls.foreign_editor = User.objects.create_user(
            username="a06_foreign_editor", password="a06-test-password"
        )
        cls.unassigned = User.objects.create_user(
            username="a06_unassigned", password="a06-test-password"
        )
        cls.company_a = Company.objects.create(
            name="A06 Photo Tenant A", code="A06-A", slug="a06-photo-tenant-a"
        )
        cls.company_b = Company.objects.create(
            name="A06 Photo Tenant B", code="A06-B", slug="a06-photo-tenant-b"
        )
        for company in (cls.company_a, cls.company_b):
            CompanyModule.objects.create(
                company=company, module_key="accounting",
                module_name="Accounts", is_active=True,
            )
        editor_role = CompanyRole.objects.create(
            company=cls.company_a, name="A06 Editor", code="a06-editor",
            permissions=["workspace.view"],
            module_permissions={
                "accounting": ["view", "create", "edit", "delete"]
            },
        )
        viewer_role = CompanyRole.objects.create(
            company=cls.company_a, name="A06 Viewer", code="a06-viewer",
            permissions=["workspace.view"],
            module_permissions={"accounting": ["view"]},
        )
        foreign_role = CompanyRole.objects.create(
            company=cls.company_b, name="A06 Editor", code="a06-editor",
            permissions=["workspace.view"],
            module_permissions={
                "accounting": ["view", "create", "edit", "delete"]
            },
        )
        CompanyMembership.objects.create(
            company=cls.company_a, user=cls.editor, role=editor_role
        )
        CompanyMembership.objects.create(
            company=cls.company_a, user=cls.viewer, role=viewer_role
        )
        CompanyMembership.objects.create(
            company=cls.company_b, user=cls.foreign_editor, role=foreign_role
        )
        head_a = AccountMainHead.objects.create(
            company=cls.company_a, code="901", name="A06 Head A"
        )
        head_b = AccountMainHead.objects.create(
            company=cls.company_b, code="901", name="A06 Head B"
        )
        cls.subhead_a = AccountSubHead.objects.create(
            company=cls.company_a, main_head=head_a,
            name="A06 Customers A", short_name="PH",
        )
        cls.subhead_b = AccountSubHead.objects.create(
            company=cls.company_b, main_head=head_b,
            name="A06 Customers B", short_name="PH",
        )
        cls.account_a = AccountInformation.objects.create(
            company=cls.company_a, subhead=cls.subhead_a,
            name="A06 Customer A",
        )
        cls.account_b = AccountInformation.objects.create(
            company=cls.company_b, subhead=cls.subhead_b,
            name="A06 Customer B",
        )

    def setUp(self):
        # ImageField.storage is created at import time. Rebind that field to an
        # isolated instance *after* enabling temporary settings; overriding
        # ACCOUNTING_PRIVATE_MEDIA_ROOT alone would not relocate that instance.
        temporary = TemporaryDirectory(prefix="erp-a06-photos-")
        self.addCleanup(temporary.cleanup)
        self.test_root = Path(temporary.name)
        self.private_root = self.test_root / "private"
        self.public_root = self.test_root / "public"
        self.private_root.mkdir()
        self.public_root.mkdir()
        override = override_settings(
            ACCOUNTING_PRIVATE_MEDIA_ROOT=self.private_root,
            MEDIA_ROOT=self.public_root,
        )
        override.enable()
        self.addCleanup(override.disable)
        self.storage = PrivateAccountPhotoStorage()
        storage_patch = patch.object(
            AccountInformation._meta.get_field("photo"), "storage", self.storage
        )
        storage_patch.start()
        self.addCleanup(storage_patch.stop)

    def url(self, name, *, company=None, **kwargs):
        return reverse(
            "companies:" + name,
            kwargs={"slug": (company or self.company_a).slug, **kwargs},
        )

    def photo_url(self, account=None, *, company=None):
        return self.url(
            "accounting_photo", company=company,
            item_id=(account or self.account_a).pk,
        )

    def login_editor(self):
        self.client.force_login(self.editor)

    @staticmethod
    def make_image(name="customer.png", *, fmt="PNG", size=(40, 32),
                   color=(27, 78, 145), animated=False):
        buffer = BytesIO()
        image = Image.new("RGB", size, color)
        if animated:
            second = Image.new("RGB", size, (220, 160, 80))
            image.save(
                buffer, format=fmt, save_all=True,
                append_images=[second], duration=80, loop=0,
            )
        else:
            image.save(buffer, format=fmt)
        content_type = {
            "JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp",
        }.get(fmt, "application/octet-stream")
        return SimpleUploadedFile(name, buffer.getvalue(), content_type=content_type)

    def valid_data(self, account=None, **overrides):
        account = account or self.account_a
        payload = {
            "id": str(account.pk),
            "subhead": str(account.subhead_id),
            "name": account.name,
            "balance_type": "P",
            "opening_balance": "0.00",
            "is_active": "on",
        }
        payload.update(overrides)
        return payload

    def upload_to_account(self, account=None, *, image=None, **data):
        account = account or self.account_a
        self.login_editor()
        payload = self.valid_data(account, **data)
        payload["photo"] = image or self.make_image()
        return self.client.post(
            self.url("accounting_save", kind="accounts"), payload
        )

    def stored_files(self):
        return sorted(path for path in self.private_root.rglob("*") if path.is_file())

    def test_photo_route_resolves_under_company_namespace(self):
        self.assertTrue(
            self.photo_url().endswith(
                f"/accounting/accounts/{self.account_a.pk}/photo/"
            )
        )

    def test_account_without_photo_returns_404(self):
        self.login_editor()
        response = self.client.get(self.photo_url())
        self.assertEqual(response.status_code, 404)

    def test_anonymous_and_unassigned_cannot_view_photos(self):
        self.upload_to_account()
        self.client.logout()
        self.assertEqual(self.client.get(self.photo_url()).status_code, 302)
        self.client.force_login(self.unassigned)
        self.assertEqual(self.client.get(self.photo_url()).status_code, 404)

    def test_cross_company_member_cannot_read_or_guess_photo(self):
        self.upload_to_account()
        self.client.force_login(self.foreign_editor)
        # A foreign member cannot open Company A's workspace.
        self.assertEqual(self.client.get(self.photo_url()).status_code, 404)
        # Supplying Company B's own slug cannot change the account's owner.
        self.assertEqual(
            self.client.get(
                self.photo_url(self.account_a, company=self.company_b)
            ).status_code, 404
        )

    def test_view_only_member_may_stream_authorized_photo(self):
        self.assertEqual(self.upload_to_account().status_code, 200)
        self.client.force_login(self.viewer)
        response = self.client.get(self.photo_url())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/jpeg")
        self.assertEqual(response["Cache-Control"], "private, no-store, max-age=0")
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response["Cross-Origin-Resource-Policy"], "same-origin")
        self.assertIn("no-referrer", response["Referrer-Policy"])
        self.assertIn("sandbox", response["Content-Security-Policy"])
        self.assertIn("inline", response["Content-Disposition"])
        # Django's test client wraps streaming_content and closes the response
        # when the iterator is exhausted. That wrapper temporarily disconnects
        # close_old_connections to preserve TestCase's transaction-owned DB
        # connection. Do NOT call response.close() a second time: the extra
        # request_finished signal would close MySQL mid-test suite.
        image_bytes = b"".join(response.streaming_content)
        self.assertTrue(response.closed)
        self.assertTrue(image_bytes.startswith(b"\xff\xd8\xff"))
        with Image.open(BytesIO(image_bytes)) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertEqual(image.size, (40, 32))
            self.assertEqual(image.mode, "RGB")
            self.assertNotIn("exif", image.info)

    def test_viewer_cannot_upload_replace_or_remove_photo(self):
        self.upload_to_account()
        self.client.force_login(self.viewer)
        for extra in (
            {"photo": self.make_image()},
            {"remove_photo": "on"},
        ):
            with self.subTest(operation=tuple(extra)):
                response = self.client.post(
                    self.url("accounting_save", kind="accounts"),
                    self.valid_data(**extra),
                )
                self.assertEqual(response.status_code, 403)
        self.account_a.refresh_from_db()
        self.assertTrue(self.account_a.photo)
        self.assertEqual(len(self.stored_files()), 1)

    def test_photo_upload_requires_create_or_edit_permission(self):
        self.client.force_login(self.viewer)
        response = self.client.post(
            self.url("accounting_save", kind="accounts"),
            {
                "subhead": str(self.subhead_a.pk), "name": "Viewer created",
                "photo": self.make_image(),
            },
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(
            AccountInformation.objects.filter(name="Viewer created").exists()
        )
        self.assertFalse(self.stored_files())

    def test_disabled_module_blocks_photo_read_and_write(self):
        self.upload_to_account()
        CompanyModule.objects.filter(
            company=self.company_a, module_key="accounting"
        ).update(is_active=False)
        self.login_editor()
        self.assertEqual(self.client.get(self.photo_url()).status_code, 403)
        self.assertEqual(
            self.client.post(
                self.url("accounting_save", kind="accounts"),
                self.valid_data(remove_photo="on"),
            ).status_code, 403,
        )
        self.assertEqual(len(self.stored_files()), 1)

    def test_photo_endpoint_is_read_only(self):
        self.upload_to_account()
        self.assertEqual(self.client.post(self.photo_url()).status_code, 405)

    def test_png_upload_is_private_and_reencoded_to_jpeg(self):
        response = self.upload_to_account(
            image=self.make_image("portrait.png", fmt="PNG", size=(65, 43))
        )
        self.assertEqual(response.status_code, 200)
        item = response.json()["item"]
        self.assertTrue(item["has_photo"])
        self.assertEqual(item["photo_url"], self.photo_url())
        self.assertNotIn("photo", item)
        self.account_a.refresh_from_db()
        name = self.account_a.photo.name
        self.assertRegex(
            name,
            rf"^erp_accounting/company_{self.company_a.pk}/"
            r"account_photos/[0-9a-f]{32}\.jpg$",
        )
        self.assertNotIn(str(self.private_root), str(response.content))
        self.assertNotIn(name, str(response.content))
        self.assertTrue(self.storage.exists(name))
        # macOS may expose the same temporary directory as /var/... while
        # FileSystemStorage.resolve() yields /private/var/... (a symlink).
        # Compare canonical paths while still enforcing private-root containment.
        private_root = self.private_root.resolve(strict=True)
        stored_path = Path(self.storage.path(name)).resolve(strict=True)
        self.assertTrue(
            stored_path.is_relative_to(private_root),
            f"Private photo escaped its storage root: {stored_path}",
        )
        self.assertFalse(any(self.public_root.rglob("*")))
        with self.storage.open(name, "rb") as stored:
            raw = stored.read()
        self.assertTrue(raw.startswith(b"\xff\xd8\xff"))
        with Image.open(BytesIO(raw)) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertEqual(image.size, (65, 43))
            self.assertNotIn("exif", image.info)

    def test_account_create_with_photo_keeps_generated_account_number(self):
        self.login_editor()
        result = self.client.post(
            self.url("accounting_save", kind="accounts"),
            {
                "subhead": str(self.subhead_a.pk),
                "name": "New A06 photo account",
                "photo": self.make_image("new.webp", fmt="WEBP"),
                "opening_balance": "0.00",
                "balance_type": "R",
                "is_active": "on",
            },
        )
        self.assertEqual(result.status_code, 201)
        item = result.json()["item"]
        self.assertEqual(item["account_number"], "PH-2")
        self.assertTrue(item["has_photo"])
        record = AccountInformation.objects.get(pk=item["id"])
        self.assertEqual(record.company_id, self.company_a.pk)
        self.assertTrue(self.storage.exists(record.photo.name))

    def test_account_list_and_photo_filters_expose_only_safe_photo_url(self):
        self.upload_to_account()
        self.login_editor()
        url = self.url("accounting_list", kind="accounts")
        with_image = self.client.get(url, {"has_photo": "yes"})
        without_image = self.client.get(url, {"has_photo": "no"})
        self.assertEqual(with_image.status_code, 200)
        self.assertEqual(without_image.status_code, 200)
        self.assertEqual(
            [x["id"] for x in with_image.json()["items"]],
            [self.account_a.pk],
        )
        self.assertEqual(without_image.json()["items"], [])
        serialized = with_image.json()["items"][0]
        self.assertEqual(serialized["photo_url"], self.photo_url())
        self.assertNotIn("photo", serialized)
        self.assertNotIn("private", str(with_image.content).lower())
        self.assertEqual(self.client.get(url, {"has_photo": "invalid"}).status_code, 400)

    def test_cross_tenant_account_list_never_reveals_photo_metadata(self):
        self.upload_to_account()
        self.login_editor()
        response = self.client.get(
            self.url("accounting_list", kind="accounts"), {"has_photo": "yes"}
        )
        self.assertEqual(response.json()["count"], 1)
        self.assertNotIn(self.account_b.pk, [r["id"] for r in response.json()["items"]])
        self.client.force_login(self.foreign_editor)
        other_response = self.client.get(
            self.url("accounting_list", company=self.company_b, kind="accounts"),
            {"has_photo": "yes"},
        )
        self.assertEqual(other_response.status_code, 200)
        self.assertEqual(other_response.json()["items"], [])

    def test_invalid_or_disguised_images_are_rejected_without_storage(self):
        files = (
            SimpleUploadedFile("portrait.exe", b"invalid", content_type="image/jpeg"),
            SimpleUploadedFile("portrait.jpg", b"not-jpeg", content_type="image/jpeg"),
            self.make_image("portrait.jpg", fmt="PNG"),
            self.make_image("portrait.png", fmt="JPEG"),
            SimpleUploadedFile("empty.webp", b"not-webp", content_type="image/webp"),
        )
        for uploaded in files:
            with self.subTest(name=uploaded.name, size=uploaded.size):
                response = self.upload_to_account(image=uploaded)
                self.assertEqual(response.status_code, 400)
                self.assertIn("photo", response.json()["errors"])
                self.account_a.refresh_from_db()
                self.assertFalse(self.account_a.photo)
                self.assertFalse(self.stored_files())

    def test_photo_exceeding_file_limit_is_rejected(self):
        with override_settings(ACCOUNTING_PHOTO_MAX_UPLOAD_BYTES=100):
            response = self.upload_to_account(image=self.make_image())
        self.assertEqual(response.status_code, 400)
        self.assertIn("photo", response.json()["errors"])
        self.assertFalse(self.stored_files())

    def test_photo_exceeding_maximum_dimension_is_rejected(self):
        with override_settings(ACCOUNTING_PHOTO_MAX_DIMENSION=40):
            response = self.upload_to_account(
                image=self.make_image("too-wide.png", size=(60, 32))
            )
        self.assertEqual(response.status_code, 400)
        self.assertIn("photo", response.json()["errors"])
        self.assertFalse(self.stored_files())

    def test_photo_exceeding_pixel_limit_is_rejected(self):
        with override_settings(ACCOUNTING_PHOTO_MAX_PIXELS=500):
            response = self.upload_to_account(
                image=self.make_image("too-many.png", size=(30, 30))
            )
        self.assertEqual(response.status_code, 400)
        self.assertIn("photo", response.json()["errors"])
        self.assertFalse(self.stored_files())

    def test_animated_webp_is_rejected(self):
        try:
            image = self.make_image("animated.webp", fmt="WEBP", animated=True)
        except (OSError, ValueError):
            self.skipTest("Pillow was built without animated WebP encoding support")
        response = self.upload_to_account(image=image)
        self.assertEqual(response.status_code, 400)
        self.assertIn("photo", response.json()["errors"])
        self.assertFalse(self.stored_files())

    def test_simultaneous_upload_and_remove_is_rejected(self):
        response = self.upload_to_account(remove_photo="on")
        self.assertEqual(response.status_code, 400)
        self.assertIn("photo", response.json()["errors"])
        self.assertFalse(self.stored_files())

    def test_photo_replacement_deletes_old_file_only_after_commit(self):
        self.assertEqual(self.upload_to_account().status_code, 200)
        self.account_a.refresh_from_db()
        old_number = self.account_a.account_number
        old_name = self.account_a.photo.name
        self.assertTrue(self.storage.exists(old_name))
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            result = self.upload_to_account(
                image=self.make_image("replacement.jpg", fmt="JPEG", color=(4, 205, 90))
            )
            self.assertEqual(result.status_code, 200)
            # The prior image still exists while the DB transaction is pending.
            self.assertTrue(self.storage.exists(old_name))
        self.assertEqual(len(callbacks), 1)
        self.account_a.refresh_from_db()
        self.assertEqual(self.account_a.account_number, old_number)
        self.assertNotEqual(self.account_a.photo.name, old_name)
        self.assertTrue(self.storage.exists(self.account_a.photo.name))
        self.assertFalse(self.storage.exists(old_name))
        self.assertEqual(len(self.stored_files()), 1)

    def test_photo_removal_clears_database_and_deletes_file_on_commit(self):
        self.upload_to_account()
        self.account_a.refresh_from_db()
        old_name = self.account_a.photo.name
        self.login_editor()
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            response = self.client.post(
                self.url("accounting_save", kind="accounts"),
                self.valid_data(remove_photo="on"),
            )
            self.assertEqual(response.status_code, 200)
            self.assertTrue(self.storage.exists(old_name))
        self.assertEqual(len(callbacks), 1)
        self.account_a.refresh_from_db()
        self.assertFalse(self.account_a.photo)
        self.assertFalse(response.json()["item"]["has_photo"])
        self.assertEqual(response.json()["item"]["photo_url"], "")
        self.assertFalse(self.storage.exists(old_name))
        self.assertEqual(self.client.get(self.photo_url()).status_code, 404)

    def test_edit_without_photo_change_keeps_original_file(self):
        self.upload_to_account()
        self.account_a.refresh_from_db()
        name = self.account_a.photo.name
        self.login_editor()
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            response = self.client.post(
                self.url("accounting_save", kind="accounts"),
                self.valid_data(name="A06 Customer renamed", remove_photo="false"),
            )
            self.assertEqual(response.status_code, 200)
        self.assertEqual(callbacks, [])
        self.account_a.refresh_from_db()
        self.assertEqual(self.account_a.name, "A06 Customer renamed")
        self.assertEqual(self.account_a.photo.name, name)
        self.assertTrue(self.storage.exists(name))

    def test_invalid_account_form_cannot_replace_photo_or_leave_new_file(self):
        self.upload_to_account()
        self.account_a.refresh_from_db()
        original = self.account_a.photo.name
        response = self.upload_to_account(
            image=self.make_image("another.png"), name=""
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("name", response.json()["errors"])
        self.account_a.refresh_from_db()
        self.assertEqual(self.account_a.photo.name, original)
        self.assertTrue(self.storage.exists(original))
        self.assertEqual(len(self.stored_files()), 1)

    def test_foreign_account_cannot_be_replaced_or_removed(self):
        self.login_editor()
        for extra in (
            {"photo": self.make_image()},
            {"remove_photo": "on"},
        ):
            with self.subTest(operation=tuple(extra)):
                response = self.client.post(
                    self.url("accounting_save", kind="accounts"),
                    self.valid_data(self.account_b, **extra),
                )
                self.assertEqual(response.status_code, 404)
        self.assertFalse(self.stored_files())

    def test_audit_trail_captures_upload_and_removal_without_file_paths(self):
        self.upload_to_account()
        self.account_a.refresh_from_db()
        private_name = self.account_a.photo.name
        self.login_editor()
        event = CompanyActivityEvent.objects.filter(
            company=self.company_a, module_key="accounting",
            entity_type="accounts", record_pk=self.account_a.pk,
            action="update",
        ).latest("pk")
        self.assertEqual(event.changed_fields["photo_change"]["after"], "uploaded")
        self.assertNotIn(private_name, str(event.after))
        self.assertNotIn(str(self.private_root), str(event.after))
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                self.url("accounting_save", kind="accounts"),
                self.valid_data(remove_photo="on"),
            )
        self.assertEqual(response.status_code, 200)
        event = CompanyActivityEvent.objects.filter(
            company=self.company_a, module_key="accounting",
            entity_type="accounts", record_pk=self.account_a.pk,
            action="update",
        ).latest("pk")
        self.assertEqual(event.changed_fields["photo_change"]["after"], "removed")
        self.assertNotIn(private_name, str(event.after))

    def test_photo_stream_refuses_legacy_public_storage_path(self):
        self.login_editor()
        AccountInformation.objects.filter(pk=self.account_a.pk).update(
            photo="erp_accounting/company_1/account_photos/old-file.jpg"
        )
        self.assertEqual(self.client.get(self.photo_url()).status_code, 404)
        result = self.client.get(
            self.url("accounting_list", kind="accounts"), {"has_photo": "yes"}
        )
        self.assertEqual(result.status_code, 200)
        data = result.json()["items"][0]
        self.assertTrue(data["has_photo"])
        self.assertEqual(data["photo_url"], "")
        self.assertNotIn("old-file.jpg", str(result.content))

    def test_photo_stream_refuses_other_tenant_storage_prefix(self):
        self.login_editor()
        another_name = (
            f"erp_accounting/company_{self.company_b.pk}/account_photos/"
            + ("b" * 32) + ".jpg"
        )
        AccountInformation.objects.filter(pk=self.account_a.pk).update(
            photo=another_name
        )
        self.assertEqual(self.client.get(self.photo_url()).status_code, 404)

    def test_photo_stream_refuses_path_traversal(self):
        self.login_editor()
        AccountInformation.objects.filter(pk=self.account_a.pk).update(
            photo="../../private/accounting_photos/secret.jpg"
        )
        self.assertEqual(self.client.get(self.photo_url()).status_code, 404)

    def test_missing_private_photo_returns_404(self):
        self.upload_to_account()
        self.account_a.refresh_from_db()
        stored_name = self.account_a.photo.name
        self.storage.delete(stored_name)
        self.assertEqual(self.client.get(self.photo_url()).status_code, 404)

    def test_standalone_edit_form_passes_authorized_preview_link(self):
        self.upload_to_account()
        self.account_a.refresh_from_db()
        self.login_editor()
        response = self.client.get(
            self.url(
                "accounting_edit", kind="accounts", item_id=self.account_a.pk
            )
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["photo_preview_url"], self.photo_url())
        self.assertNotIn(str(self.private_root), response.content.decode())
        self.assertNotIn(self.account_a.photo.name, response.content.decode())

    def test_deleting_account_removes_private_file_after_commit(self):
        self.upload_to_account()
        self.account_a.refresh_from_db()
        old_name = self.account_a.photo.name
        self.login_editor()
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            response = self.client.post(
                self.url(
                    "accounting_delete", kind="accounts",
                    item_id=self.account_a.pk,
                )
            )
            self.assertEqual(response.status_code, 200)
            self.assertTrue(self.storage.exists(old_name))
        self.assertEqual(len(callbacks), 1)
        self.assertFalse(AccountInformation.objects.filter(pk=self.account_a.pk).exists())
        self.assertFalse(self.storage.exists(old_name))

    def test_database_rollback_cleans_new_image_and_retains_old(self):
        self.upload_to_account()
        self.account_a.refresh_from_db()
        original = self.account_a.photo.name
        self.login_editor()
        # Force the audit insert to fail *after* the new photo is stored, so
        # the DB transaction must roll back and the new file must be removed.
        with patch("erp_accounting.views._audit", side_effect=IntegrityError("forced audit error")):
            with self.captureOnCommitCallbacks(execute=True) as callbacks:
                response = self.client.post(
                    self.url("accounting_save", kind="accounts"),
                    self.valid_data(photo=self.make_image("replacement.png")),
                )
                self.assertEqual(response.status_code, 409)
        self.assertEqual(callbacks, [])
        self.account_a.refresh_from_db()
        self.assertEqual(self.account_a.photo.name, original)
        self.assertTrue(self.storage.exists(original))
        self.assertEqual(len(self.stored_files()), 1)

    def test_failed_create_removes_new_photo_and_does_not_create_account(self):
        self.login_editor()
        with patch("erp_accounting.views._audit", side_effect=IntegrityError("forced audit error")):
            response = self.client.post(
                self.url("accounting_save", kind="accounts"),
                {
                    "subhead": str(self.subhead_a.pk),
                    "name": "Must not persist on rollback",
                    "balance_type": "P",
                    "opening_balance": "0.00",
                    "photo": self.make_image(),
                },
            )
        self.assertEqual(response.status_code, 409)
        self.assertFalse(
            AccountInformation.objects.filter(name="Must not persist on rollback").exists()
        )
        self.assertFalse(self.stored_files())

    def test_photo_storage_does_not_provide_public_url(self):
        self.assertIsNone(self.storage.base_url)
        with self.assertRaises(ValueError):
            self.storage.url("erp_accounting/example.jpg")

    def test_private_storage_cannot_be_inside_public_media_root(self):
        with override_settings(
            ACCOUNTING_PRIVATE_MEDIA_ROOT=self.public_root / "not-private"
        ):
            with self.assertRaises(ImproperlyConfigured):
                PrivateAccountPhotoStorage()

    def test_raw_photo_path_is_not_assignable_through_browser_form(self):
        self.login_editor()
        forged_name = (
            f"erp_accounting/company_{self.company_b.pk}/account_photos/"
            + ("f" * 32) + ".jpg"
        )
        response = self.client.post(
            self.url("accounting_save", kind="accounts"),
            self.valid_data(photo=forged_name),
        )
        self.assertEqual(response.status_code, 200)
        self.account_a.refresh_from_db()
        self.assertFalse(self.account_a.photo)
        self.assertFalse(self.stored_files())
