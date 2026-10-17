"""Regression tests for audited product registration and non-JS POST fallback."""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import Company, CompanyActivityEvent, CompanyModule, MasterCategory, MasterProduct, MasterUnit


class ProductSubmitFixTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_superuser(
            username="product-entry-admin",
            email="product-entry@example.test",
            password="TestSecurePass123!",
        )
        cls.company = Company.objects.create(name="Product Test Mill", code="PRODUCT-TEST-MILL")
        CompanyModule.objects.create(
            company=cls.company, module_key="master-data", module_name="Master Data", is_active=True,
        )
        cls.category = MasterCategory.objects.create(company=cls.company, name="Rice")
        cls.unit = MasterUnit.objects.create(company=cls.company, name="Bag", symbol="bag")

    def setUp(self):
        self.client.force_login(self.user)

    def url(self, name, **kwargs):
        return reverse("companies:" + name, kwargs={"slug": self.company.slug, **kwargs})

    def payload(self, code="RICE-25"):
        return {
            "name": "25kg Rice", "code": code,
            "category": str(self.category.pk), "unit": str(self.unit.pk),
            "units_per_bag": "25", "units_per_mon": "40", "is_active": "true",
        }

    def test_form_uses_real_post_and_django_save_url(self):
        response = self.client.get(self.url("master_data_create", kind="products"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="rmdForm" method="post"')
        self.assertContains(response, 'action="' + self.url("master_data_save", kind="products") + '"')
        self.assertContains(response, 'name="purchase_rate" value="0.00"')
        self.assertNotContains(response, "Purchase &amp; sales pricing")

    def test_direct_browser_post_creates_product_and_redirects(self):
        response = self.client.post(
            self.url("master_data_save", kind="products"),
            self.payload(),
            HTTP_ACCEPT="text/html,application/xhtml+xml",
        )
        self.assertEqual(response.status_code, 302, response.content)
        self.assertIn("?result=created", response["Location"])
        product = MasterProduct.objects.get(company=self.company, code="RICE-25")
        self.assertEqual(product.purchase_rate, Decimal("0.00"))
        self.assertEqual(product.sales_rate, Decimal("0.00"))
        self.assertEqual(product.created_by_username, self.user.get_username())
        self.assertTrue(CompanyActivityEvent.objects.filter(
            company=self.company, entity_type="products", record_pk=product.pk,
            action="create", actor_username=self.user.get_username(),
        ).exists())

    def test_json_api_remains_compatible(self):
        response = self.client.post(self.url("master_data_save", kind="products"), self.payload("RICE-JSON"))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()["success"])

    def test_browser_validation_returns_form_with_errors_and_keeps_name(self):
        data = self.payload("RICE-BAD")
        data["name"] = "Typed Product Name"
        data["category"] = ""
        response = self.client.post(
            self.url("master_data_save", kind="products"), data,
            HTTP_ACCEPT="text/html,application/xhtml+xml",
        )
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "Please correct the highlighted fields.", status_code=400)
        self.assertContains(response, 'value="Typed Product Name"', status_code=400)
        self.assertFalse(MasterProduct.objects.filter(company=self.company, code="RICE-BAD").exists())

    def test_atomic_inline_unit_rolls_back_after_product_error(self):
        data = self.payload("RICE-NO-CATEGORY")
        data.update({"unit": "__new__", "new_unit_name": "Test Sack", "new_unit_symbol": "ts", "category": ""})
        response = self.client.post(self.url("master_data_save", kind="products"), data)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertFalse(MasterUnit.objects.filter(company=self.company, name="Test Sack").exists())
