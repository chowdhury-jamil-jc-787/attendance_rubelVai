"""T01 integration tests — run against Django's isolated test database.

python manage.py test erp_transactions.tests --verbosity 2
"""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from companies.models import (
    Company, CompanyModule, CompanyRole, CompanyMembership,
    CompanyActivityEvent, StockMovement,
)
from erp_accounting.models import AccountMainHead, AccountSubHead, AccountInformation

from .models import CashTransaction, TransactionSequence


class TransactionFoundationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.editor = user_model.objects.create_user(
            username="t01_editor", password="TestPassWord1009!"
        )
        cls.viewer = user_model.objects.create_user(
            username="t01_viewer", password="TestPassWord1010!"
        )
        cls.other = user_model.objects.create_user(
            username="t01_other", password="TestPassWord1011!"
        )
        cls.unassigned = user_model.objects.create_user(
            username="t01_unassigned", password="TestPassWord1012!"
        )
        cls.a = Company.objects.create(name="T01 First Mill", code="T01-FIRST")
        cls.b = Company.objects.create(name="T01 Second Mill", code="T01-SECOND")
        for co in (cls.a, cls.b):
            CompanyModule.objects.create(
                company=co, module_key="transaction",
                module_name="Transaction", is_active=True,
            )
        role_a = CompanyRole.objects.create(
            company=cls.a, name="Transaction Editor", code="transaction-editor",
            permissions=["workspace.view"],
            module_permissions={"transaction": ["view", "create", "edit", "delete"]},
        )
        role_view = CompanyRole.objects.create(
            company=cls.a, name="Transaction Viewer", code="transaction-viewer",
            permissions=["workspace.view"],
            module_permissions={"transaction": ["view"]},
        )
        role_b = CompanyRole.objects.create(
            company=cls.b, name="Transaction Editor", code="transaction-editor",
            permissions=["workspace.view"],
            module_permissions={"transaction": ["view", "create", "edit", "delete"]},
        )
        CompanyMembership.objects.create(company=cls.a, user=cls.editor, role=role_a)
        CompanyMembership.objects.create(company=cls.a, user=cls.viewer, role=role_view)
        CompanyMembership.objects.create(company=cls.b, user=cls.other, role=role_b)
        for company, mark in ((cls.a, "A"), (cls.b, "B")):
            head = AccountMainHead.objects.create(
                company=company, code=f"10{mark}", name=f"Assets {mark}",
                account_type="Asset",
            )
            sub = AccountSubHead.objects.create(
                company=company, main_head=head, name=f"Customers {mark}",
            )
            first = AccountInformation.objects.create(
                company=company, subhead=sub, name=f"Customer {mark} One",
                opening_balance=Decimal("127.50"),
            )
            second = AccountInformation.objects.create(
                company=company, subhead=sub, name=f"Customer {mark} Two",
                opening_balance=Decimal("28.00"),
            )
            setattr(cls, f"account_{mark.lower()}", first)
            setattr(cls, f"second_{mark.lower()}", second)

    def url(self, name, company=None, **kwargs):
        return reverse(
            "companies:" + name,
            kwargs={"slug": (company or self.a).slug, **kwargs},
        )

    def draft(self, **overrides):
        data = {
            "transaction_date": "2026-11-12",
            "entry_type": "CASH",
            "direction": "PAYMENT",
            "account": str(self.account_a.pk),
            "amount": "100.25",
            "description": "Draft only, not posted",
        }
        data.update(overrides)
        return data

    def save_as_editor(self, **data):
        self.client.force_login(self.editor)
        return self.client.post(
            self.url("transaction_cash_save"), self.draft(**data),
        )

    def test_new_module_navigation_has_real_route(self):
        from companies.module_registry import module_navigation_entry
        module = CompanyModule.objects.get(company=self.a, module_key="transaction")
        entry = module_navigation_entry(self.a, module)
        self.assertTrue(entry["is_implemented"])
        self.assertEqual(entry["url"], self.url("transaction"))
        self.assertEqual(entry["children"][0]["title"], "Cash Transaction")

    def test_page_requires_company_membership(self):
        self.client.force_login(self.unassigned)
        response = self.client.get(self.url("transaction_cash"))
        self.assertEqual(response.status_code, 404)

    def test_page_requires_active_module(self):
        self.client.force_login(self.editor)
        CompanyModule.objects.filter(company=self.a, module_key="transaction").update(is_active=False)
        self.assertEqual(self.client.get(self.url("transaction_cash")).status_code, 403)
        self.assertEqual(self.client.get(self.url("transaction_cash_data")).status_code, 403)

    def test_cash_draft_creates_memo_and_audit_without_posting(self):
        before_stock = StockMovement.objects.count()
        before_account = self.account_a.opening_balance
        result = self.save_as_editor()
        self.assertEqual(result.status_code, 201, result.content)
        item = CashTransaction.objects.get(pk=result.json()["item"]["id"])
        self.assertEqual(item.company_id, self.a.pk)
        self.assertTrue(item.reference.startswith(f"CT-{self.a.code}-2026-"))
        self.assertEqual(item.status, "DRAFT")
        self.assertEqual(item.created_by_username, self.editor.username)
        self.assertEqual(item.amount, Decimal("100.25"))
        self.account_a.refresh_from_db()
        self.assertEqual(self.account_a.opening_balance, before_account)
        self.assertEqual(StockMovement.objects.count(), before_stock)
        self.assertTrue(CompanyActivityEvent.objects.filter(
            company=self.a, module_key="transaction",
            record_pk=item.pk, action="create",
        ).exists())

    def test_transfer_requires_two_different_accounts(self):
        invalid = self.save_as_editor(entry_type="TRANSFER", direction="TRANSFER", transfer_account=str(self.account_a.pk))
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(CashTransaction.objects.count(), 0)
        good = self.save_as_editor(entry_type="TRANSFER", direction="TRANSFER", transfer_account=str(self.second_a.pk))
        self.assertEqual(good.status_code, 201, good.content)
        self.assertEqual(good.json()["item"]["transfer_account"], self.second_a.pk)

    def test_transfer_rejects_other_company_destination(self):
        response = self.save_as_editor(entry_type="TRANSFER", direction="TRANSFER", transfer_account=str(self.account_b.pk))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(CashTransaction.objects.count(), 0)

    def test_cash_rejects_foreign_company_account(self):
        response = self.save_as_editor(account=str(self.account_b.pk))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(CashTransaction.objects.count(), 0)

    def test_cash_rejects_zero_and_negative_amount(self):
        self.assertEqual(self.save_as_editor(amount="0").status_code, 400)
        self.assertEqual(self.save_as_editor(amount="-1").status_code, 400)
        self.assertEqual(CashTransaction.objects.count(), 0)

    def test_account_lookup_is_company_scoped(self):
        self.client.force_login(self.editor)
        result = self.client.get(self.url("transaction_cash_lookup"), {"q": "Customer"})
        self.assertEqual(result.status_code, 200)
        ids = {row["id"] for row in result.json()["items"]}
        self.assertIn(self.account_a.pk, ids)
        self.assertNotIn(self.account_b.pk, ids)

    def test_readonly_role_cannot_create_or_void(self):
        result = self.save_as_editor()
        item_id = result.json()["item"]["id"]
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(self.url("transaction_cash")).status_code, 200)
        self.assertEqual(self.client.get(self.url("transaction_cash_data")).status_code, 200)
        self.assertEqual(self.client.post(self.url("transaction_cash_save"), self.draft()).status_code, 403)
        self.assertEqual(self.client.post(self.url("transaction_cash_void", item_id=item_id), {"version": "1", "reason": "Not needed"}).status_code, 403)

    def test_other_company_cannot_view_edit_or_void_id(self):
        created = self.save_as_editor().json()["item"]
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.url("transaction_cash_detail", company=self.b, item_id=created["id"])).status_code, 404)
        self.assertEqual(self.client.post(self.url("transaction_cash_save", company=self.b), self.draft(id=str(created["id"]), version="1", account=str(self.account_b.pk))).status_code, 404)
        self.assertEqual(self.client.post(self.url("transaction_cash_void", company=self.b, item_id=created["id"]), {"reason": "Wrong entry", "version": "1"}).status_code, 404)

    def test_edit_updates_version_and_audit(self):
        created = self.save_as_editor().json()["item"]
        edited = self.save_as_editor(
            id=str(created["id"]), version=str(created["version"]),
            amount="198.75", description="Corrected draft",
        )
        self.assertEqual(edited.status_code, 200, edited.content)
        self.assertEqual(edited.json()["item"]["version"], 2)
        self.assertEqual(edited.json()["item"]["amount"], "198.75")
        self.assertEqual(self.save_as_editor(id=str(created["id"]), version="1").status_code, 409)
        updated_event = CompanyActivityEvent.objects.get(
            company=self.a, record_pk=created["id"], action="update",
        )
        self.assertEqual(updated_event.changed_fields["amount"]["before"], "100.25")
        self.assertEqual(updated_event.changed_fields["amount"]["after"], "198.75")

    def test_transaction_year_cannot_be_changed_after_issuance(self):
        created = self.save_as_editor().json()["item"]
        edited = self.save_as_editor(
            id=str(created["id"]), version="1", transaction_date="2027-01-01",
        )
        self.assertEqual(edited.status_code, 400, edited.content)
        row = CashTransaction.objects.get(pk=created["id"])
        self.assertEqual(row.transaction_date.year, 2026)

    def test_void_requires_reason_and_preserves_history(self):
        created = self.save_as_editor().json()["item"]
        url = self.url("transaction_cash_void", item_id=created["id"])
        self.assertEqual(self.client.post(url, {"reason": "", "version": "1"}).status_code, 400)
        response = self.client.post(url, {"reason": "Duplicate draft", "version": "1"})
        self.assertEqual(response.status_code, 200, response.content)
        item = CashTransaction.objects.get(pk=created["id"])
        self.assertEqual(item.status, "VOID")
        self.assertEqual(item.void_reason, "Duplicate draft")
        self.assertEqual(self.client.post(url, {"reason": "Again", "version": "2"}).status_code, 409)
        self.assertEqual(CashTransaction.objects.count(), 1)
        self.assertEqual(self.save_as_editor(id=str(item.pk), version="2").status_code, 409)
        self.assertTrue(CompanyActivityEvent.objects.filter(
            company=self.a, record_pk=item.pk, action="void",
        ).exists())

    def test_document_number_is_unique_and_company_scoped(self):
        first = self.save_as_editor().json()["item"]["reference"]
        second = self.save_as_editor().json()["item"]["reference"]
        self.assertNotEqual(first, second)
        self.assertEqual(TransactionSequence.objects.get(company=self.a, year=2026).last_number, 2)
        self.assertFalse(TransactionSequence.objects.filter(company=self.b).exists())

    def test_filtered_list_does_not_leak_other_company_data(self):
        self.save_as_editor()
        self.client.force_login(self.other)
        response = self.client.get(self.url("transaction_cash_data", company=self.b), {"q": "CT-T01-FIRST"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["items"], [])

    def test_model_disallows_cross_company_fk_bypass(self):
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            CashTransaction.objects.create(
                company=self.a, reference="FORGED", transaction_date="2026-11-12",
                account=self.account_b, amount=Decimal("5"),
                created_by_username="test", updated_by_username="test",
            )
