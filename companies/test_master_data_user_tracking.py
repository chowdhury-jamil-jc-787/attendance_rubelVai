"""Focused regression tests for screenshot fields, username attribution and tenant scope.

Run after creating and applying the normal `companies` migrations.
"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import Company, CompanyModule, MasterCategory, MasterProduct, MasterUnit


class MasterDataUsernameTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.first_user = user_model.objects.create_superuser(
            username="first_editor", email="first@example.test", password="Test-Pass1234!"
        )
        cls.second_user = user_model.objects.create_superuser(
            username="second_editor", email="second@example.test", password="Test-Pass1234!"
        )
        cls.a = Company.objects.create(name="First Rice Mill", code="FIRST-MILL")
        cls.b = Company.objects.create(name="Second Rice Mill", code="SECOND-MILL")
        for company in (cls.a, cls.b):
            CompanyModule.objects.create(
                company=company, module_key="master-data", module_name="Master Data"
            )
        cls.a_unit = MasterUnit.objects.create(company=cls.a, name="Bag", symbol="bag")
        cls.b_unit = MasterUnit.objects.create(company=cls.b, name="Bag", symbol="bag")
        cls.b_category = MasterCategory.objects.create(company=cls.b, name="Other paddy")

    def url(self, name, kind):
        return reverse(name, kwargs={"slug": self.a.slug, "kind": kind})

    def test_form_hides_product_unit_tab_but_keeps_product_unit_relation(self):
        self.client.force_login(self.first_user)
        response = self.client.get(reverse("companies:master_data", kwargs={"slug": self.a.slug}))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'data-kind="units"')
        self.assertContains(response, 'data-kind="products"')

    def test_creator_username_is_server_owned_and_immutable_on_edit(self):
        self.client.force_login(self.first_user)
        response = self.client.post(self.url("companies:master_data_save", "categories"), {
            "name": "Paddy", "is_bag": "true", "is_card": "false",
            "product_type": "main", "is_sale_item": "true", "is_active": "true",
            "created_by_username": "spoofed_user",
        })
        self.assertEqual(response.status_code, 200, response.content)
        obj = MasterCategory.objects.get(company=self.a, name="Paddy")
        self.assertEqual(obj.created_by_id, self.first_user.pk)
        self.assertEqual(obj.created_by_username, "first_editor")
        self.assertEqual(obj.updated_by_username, "first_editor")
        self.assertTrue(obj.is_bag)
        self.assertTrue(obj.is_sale_item)

        self.client.force_login(self.second_user)
        response = self.client.post(self.url("companies:master_data_save", "categories"), {
            "id": str(obj.pk), "name": "Updated Paddy", "product_type": "sub",
            "is_active": "true", "created_by_username": "malicious",
            "updated_by_username": "malicious",
        })
        self.assertEqual(response.status_code, 200, response.content)
        obj.refresh_from_db()
        self.assertEqual(obj.created_by_username, "first_editor")
        self.assertEqual(obj.updated_by_username, "second_editor")
        self.assertEqual(obj.updated_by_id, self.second_user.pk)
        self.assertEqual(obj.product_type, "sub")

        payload = self.client.get(self.url("companies:master_data_list", "categories")).json()
        self.assertEqual(payload["items"][0]["created_by_username"], "first_editor")
        self.assertTrue(payload["items"][0]["created_at"])

    def test_product_cannot_use_foreign_company_category(self):
        self.client.force_login(self.first_user)
        response = self.client.post(self.url("companies:master_data_save", "products"), {
            "name": "Invalid Product", "code": "BAD-P", "category": self.b_category.pk,
            "unit": self.a_unit.pk, "units_per_bag": "1", "units_per_mon": "40",
            "purchase_rate": "20.00", "sales_rate": "30.00", "is_active": "true",
        })
        self.assertEqual(response.status_code, 400)
        self.assertFalse(MasterProduct.objects.filter(company=self.a, code="BAD-P").exists())

    def test_sales_rate_changes_single_field_without_changing_creator(self):
        self.client.force_login(self.first_user)
        category = MasterCategory.objects.create(company=self.a, name="Paddy")
        product = MasterProduct.objects.create(
            company=self.a, name="Rice", code="RICE-A", category=category,
            unit=self.a_unit, created_by=self.first_user,
            created_by_username="first_editor", purchase_rate="20.00", sales_rate="30.00"
        )
        self.client.force_login(self.second_user)
        response = self.client.post(self.url("companies:master_data_save", "sales-rates"), {
            "id": str(product.pk), "sales_rate": "42.50",
            "purchase_rate": "99999", "created_by_username": "spoofed"
        })
        self.assertEqual(response.status_code, 200, response.content)
        product.refresh_from_db()
        self.assertEqual(str(product.sales_rate), "42.50")
        self.assertEqual(str(product.purchase_rate), "20.00")
        self.assertEqual(product.created_by_username, "first_editor")
        self.assertEqual(product.updated_by_username, "second_editor")
