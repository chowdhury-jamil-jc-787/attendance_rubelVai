"""Regression tests for optional Product Short Name and simplified Create/Edit UI.

Run: python manage.py test companies.test_master_data_optional_code
"""

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import (
    Company, CompanyActivityEvent, CompanyModule,
    MasterCategory, MasterProduct, MasterUnit,
)


class OptionalProductCodeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_superuser(
            username="optional-code-admin",
            email="optional-code@example.test",
            password="TestSecurePass123!",
        )
        cls.company = Company.objects.create(name="Optional Code Mill", code="OPT-CODE-MILL")
        CompanyModule.objects.create(
            company=cls.company,
            module_key="master-data",
            module_name="Master Data",
            is_active=True,
        )
        cls.category = MasterCategory.objects.create(company=cls.company, name="Rice")
        cls.other_category = MasterCategory.objects.create(
            company=cls.company, name="Legacy Byproduct"
        )
        cls.unit = MasterUnit.objects.create(company=cls.company, name="Bag", symbol="bag")

    def setUp(self):
        self.client.force_login(self.user)

    def endpoint(self, name, **kwargs):
        return reverse("companies:" + name, kwargs={"slug": self.company.slug, **kwargs})

    def payload(self, name, **extra):
        return {
            "name": name,
            "category": str(self.category.pk),
            "unit": str(self.unit.pk),
            "units_per_bag": "25",
            "units_per_mon": "40",
            "is_active": "true",
            **extra,
        }

    def test_create_form_code_optional_and_additional_category_hidden(self):
        response = self.client.get(self.endpoint("master_data_create", kind="products"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="code"')
        self.assertContains(response, "Leave blank to generate a unique code")
        self.assertNotContains(response, 'name="additional_category"')
        self.assertNotContains(response, 'id="rmdAdditionalCategory"')
        self.assertNotContains(response, 'name="code" maxlength="60" type="text" required')

    def test_multiple_products_can_omit_short_name(self):
        endpoint = self.endpoint("master_data_save", kind="products")
        for name in ("First Rice", "Second Rice"):
            response = self.client.post(endpoint, self.payload(name, code=""))
            self.assertEqual(response.status_code, 200, response.content)
            self.assertTrue(response.json()["success"])

        products = list(MasterProduct.objects.filter(company=self.company).order_by("pk"))
        self.assertEqual(len(products), 2)
        self.assertNotEqual(products[0].code, products[1].code)
        for product in products:
            self.assertTrue(product.code.startswith("PRD-"))
            self.assertEqual(product.created_by_username, self.user.get_username())
            self.assertTrue(CompanyActivityEvent.objects.filter(
                company=self.company, entity_type="products",
                record_pk=product.pk, action="create",
                actor_username=self.user.get_username(),
            ).exists())

    def test_missing_code_key_also_generates_code(self):
        result = self.client.post(
            self.endpoint("master_data_save", kind="products"),
            self.payload("Code Omitted Entirely"),
        )
        self.assertEqual(result.status_code, 200, result.content)
        product = MasterProduct.objects.get(company=self.company, name="Code Omitted Entirely")
        self.assertTrue(product.code.startswith("PRD-"))

    def test_edit_keeps_existing_code_and_unshown_legacy_category(self):
        create = self.client.post(
            self.endpoint("master_data_save", kind="products"),
            self.payload("Legacy Rice", code="ORIGINAL", additional_category=str(self.other_category.pk)),
        )
        self.assertEqual(create.status_code, 200, create.content)
        product = MasterProduct.objects.get(company=self.company, code="ORIGINAL")
        self.assertEqual(product.additional_category_id, self.other_category.pk)

        update = self.client.post(
            self.endpoint("master_data_save", kind="products"),
            self.payload("Updated Rice", id=str(product.pk), code=""),
        )
        self.assertEqual(update.status_code, 200, update.content)
        product.refresh_from_db()
        self.assertEqual(product.code, "ORIGINAL")
        self.assertEqual(product.additional_category_id, self.other_category.pk)
        self.assertEqual(product.name, "Updated Rice")
        self.assertEqual(product.updated_by_username, self.user.get_username())

    def test_explicit_code_still_respected(self):
        result = self.client.post(
            self.endpoint("master_data_save", kind="products"),
            self.payload("Manual Code Rice", code="MANUAL-123"),
        )
        self.assertEqual(result.status_code, 200, result.content)
        self.assertTrue(MasterProduct.objects.filter(
            company=self.company, code="MANUAL-123"
        ).exists())
