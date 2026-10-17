"""Regression tests: route separation, complete master CRUD and audit integrity.

Run locally after applying `companies` migrations:
python manage.py test companies.test_master_data_complete
"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import (
    Company,
    CompanyActivityEvent,
    CompanyModule,
    MasterCategory,
    MasterProduct,
    MasterUnit,
)


class MasterDataCompletionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.admin_a = user_model.objects.create_superuser(
            username="data_creator", email="creator@example.test", password="StrongTestPass123!",
        )
        cls.admin_b = user_model.objects.create_superuser(
            username="data_editor", email="editor@example.test", password="StrongTestPass123!",
        )
        cls.company = Company.objects.create(name="Test Mill", code="MC-TEST-A")
        cls.other = Company.objects.create(name="Another Mill", code="MC-TEST-B")
        for company in (cls.company, cls.other):
            CompanyModule.objects.create(
                company=company, module_key="master-data", module_name="Master Data",
            )
        cls.bag = MasterUnit.objects.create(company=cls.company, name="Bag", symbol="bag")
        cls.foreign_category = MasterCategory.objects.create(
            company=cls.other, name="Foreign Paddy",
        )

    def setUp(self):
        self.client.force_login(self.admin_a)

    def api(self, name, kind=None, company=None, **extra):
        kwargs = {"slug": (company or self.company).slug, **extra}
        if kind is not None:
            kwargs["kind"] = kind
        return reverse(name, kwargs=kwargs)

    def create_category(self):
        result = self.client.post(
            self.api("companies:master_data_save", "categories"),
            {"name": "Paddy", "is_bag": "true", "is_card": "false",
             "product_type": "main", "is_sale_item": "true", "is_active": "true",
             "created_by_username": "spoofed", "updated_by_username": "spoofed"},
        )
        self.assertEqual(result.status_code, 200, result.content)
        return MasterCategory.objects.get(company=self.company, name="Paddy")

    def test_each_sidebar_route_returns_correct_section_without_javascript(self):
        cases = (
            ("master_data_categories", "categories", "Category / Item Information"),
            ("master_data_products", "products", "Product / Subitem Information"),
            ("master_data_sales_rates", "sales-rates", "Sales Rate Information"),
            ("master_data_purchase_rates", "purchase-rates", "Purchase Rate Information"),
            ("master_data_godowns", "godowns", "Godown Information"),
            ("master_data_suppliers", "suppliers", "Supplier Information"),
        )
        for url_name, kind, title in cases:
            with self.subTest(url_name=url_name):
                response = self.client.get(self.api(f"companies:{url_name}"))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, f'data-kind="{kind}"')
                self.assertContains(response, f"<h1>{title}</h1>", html=False)
                self.assertNotContains(response, 'data-kind="units"')

    def test_create_update_delete_have_immutable_username_snapshots(self):
        category = self.create_category()
        self.assertEqual(category.created_by_username, "data_creator")
        self.assertEqual(category.updated_by_username, "data_creator")
        first = CompanyActivityEvent.objects.get(
            company=self.company, module_key="master-data", entity_type="categories",
            action="create", record_pk=category.pk,
        )
        self.assertEqual(first.actor_username, "data_creator")
        self.assertEqual(first.after["name"], "Paddy")
        self.assertTrue(first.after["is_bag"])

        self.client.force_login(self.admin_b)
        result = self.client.post(self.api("companies:master_data_save", "categories"), {
            "id": str(category.pk), "name": "Paddy Improved", "product_type": "sub",
            "is_active": "true", "created_by_username": "fake-creator",
            "updated_by_username": "fake-editor",
        })
        self.assertEqual(result.status_code, 200, result.content)
        category.refresh_from_db()
        self.assertEqual(category.created_by_username, "data_creator")
        self.assertEqual(category.updated_by_username, "data_editor")
        changed = CompanyActivityEvent.objects.get(
            company=self.company, entity_type="categories", action="update",
            record_pk=category.pk,
        )
        self.assertEqual(changed.actor_username, "data_editor")
        self.assertEqual(changed.changed_fields["name"]["before"], "Paddy")
        self.assertEqual(changed.changed_fields["name"]["after"], "Paddy Improved")

        response = self.client.post(self.api(
            "companies:master_data_delete", "categories", item_id=category.pk,
        ))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(MasterCategory.objects.filter(pk=category.pk).exists())
        deleted = CompanyActivityEvent.objects.get(
            company=self.company, entity_type="categories", action="delete",
            record_pk=category.pk,
        )
        self.assertEqual(deleted.actor_username, "data_editor")
        self.assertEqual(deleted.before["name"], "Paddy Improved")
        self.assertEqual(deleted.after, {})

        activity = self.client.get(self.api("companies:master_data_activity"), {
            "kind": "categories"
        })
        self.assertEqual(activity.status_code, 200)
        self.assertEqual(activity.json()["count"], 3)
        self.assertEqual(activity.json()["items"][0]["action"], "delete")

    def test_inline_unit_and_product_created_in_one_transaction(self):
        category = self.create_category()
        response = self.client.post(self.api("companies:master_data_save", "products"), {
            "name": "Rice 28", "code": "RICE-28", "category": category.pk,
            "unit": "__new__", "new_unit_name": "Maund", "new_unit_symbol": "mon",
            "units_per_bag": "1", "units_per_mon": "40", "is_active": "true",
            "purchase_rate": "29.25", "sales_rate": "32.00",
        })
        self.assertEqual(response.status_code, 200, response.content)
        product = MasterProduct.objects.get(company=self.company, code="RICE-28")
        self.assertEqual(product.unit.name, "Maund")
        self.assertEqual(product.created_by_username, "data_creator")
        self.assertTrue(CompanyActivityEvent.objects.filter(
            company=self.company, entity_type="units", action="create",
            record_pk=product.unit_id,
        ).exists())
        self.assertTrue(CompanyActivityEvent.objects.filter(
            company=self.company, entity_type="products", action="create",
            record_pk=product.pk,
        ).exists())

    def test_failed_product_create_rolls_back_inline_unit_and_audit(self):
        response = self.client.post(self.api("companies:master_data_save", "products"), {
            "name": "Cross-company Item", "code": "NOT-ALLOWED",
            "category": self.foreign_category.pk, "unit": "__new__",
            "new_unit_name": "Test Unit", "new_unit_symbol": "test",
            "units_per_bag": "1", "units_per_mon": "40",
            "purchase_rate": "10", "sales_rate": "20",
        })
        self.assertEqual(response.status_code, 400)
        self.assertFalse(MasterUnit.objects.filter(company=self.company, name="Test Unit").exists())
        self.assertFalse(CompanyActivityEvent.objects.filter(
            company=self.company, record_label="Test Unit",
        ).exists())

    def test_rates_update_only_selected_field_and_log_actor(self):
        category = self.create_category()
        product = MasterProduct.objects.create(
            company=self.company, name="Paddy A", code="PD-A",
            category=category, unit=self.bag,
            purchase_rate="29.25", sales_rate="31.50",
            created_by=self.admin_a, created_by_username="data_creator",
        )
        self.client.force_login(self.admin_b)
        response = self.client.post(self.api("companies:master_data_save", "purchase-rates"), {
            "id": str(product.pk), "purchase_rate": "30.75",
            "sales_rate": "88888", "updated_by_username": "spoof",
        })
        self.assertEqual(response.status_code, 200, response.content)
        product.refresh_from_db()
        self.assertEqual(str(product.sales_rate), "31.50")
        self.assertEqual(str(product.purchase_rate), "30.75")
        self.assertEqual(product.created_by_username, "data_creator")
        self.assertEqual(product.updated_by_username, "data_editor")
        event = CompanyActivityEvent.objects.get(
            company=self.company, entity_type="purchase-rates", action="update",
        )
        self.assertEqual(event.actor_username, "data_editor")
        self.assertIn("purchase_rate", event.changed_fields)
        self.assertNotIn("sales_rate", event.changed_fields)

    def test_cross_company_edits_and_deletes_are_blocked(self):
        foreign = self.foreign_category
        save = self.client.post(self.api("companies:master_data_save", "categories"), {
            "id": str(foreign.pk), "name": "Infiltrated",
        })
        self.assertEqual(save.status_code, 404)
        delete = self.client.post(self.api(
            "companies:master_data_delete", "categories", item_id=foreign.pk,
        ))
        self.assertEqual(delete.status_code, 404)
        self.assertFalse(CompanyActivityEvent.objects.filter(
            company=self.company, entity_type="categories", record_pk=foreign.pk,
        ).exists())

    def test_protected_delete_is_rejected_without_false_audit_event(self):
        category = self.create_category()
        MasterProduct.objects.create(
            company=self.company, name="Protected Paddy", code="LOCKED",
            category=category, unit=self.bag,
        )
        response = self.client.post(self.api(
            "companies:master_data_delete", "categories", item_id=category.pk,
        ))
        self.assertEqual(response.status_code, 409)
        self.assertTrue(MasterCategory.objects.filter(pk=category.pk).exists())
        self.assertFalse(CompanyActivityEvent.objects.filter(
            company=self.company, action="delete", record_pk=category.pk,
        ).exists())

    def test_company_activity_isolation(self):
        self.create_category()
        second = self.client.get(self.api(
            "companies:master_data_activity", company=self.other
        ))
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json()["count"], 0)
