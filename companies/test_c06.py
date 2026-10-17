"""C06 tests. Run after applying new models and migrations."""
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from .models import Company, CompanyModule, MasterCategory, MasterProduct, MasterUnit


class MasterDataIsolationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.admin = User.objects.create_superuser(username="c06admin", email="c06@example.test", password="VeryStrongTestPass123!")
        cls.a = Company.objects.create(name="Rice A", code="C06A")
        cls.b = Company.objects.create(name="Rice B", code="C06B")
        for company in (cls.a, cls.b):
            CompanyModule.objects.create(company=company, module_key="master-data", module_name="Master Data")
        cls.unit_a = MasterUnit.objects.create(company=cls.a, name="Kilogram", symbol="kg")
        cls.unit_b = MasterUnit.objects.create(company=cls.b, name="Kilogram", symbol="kg")
        cls.category_a = MasterCategory.objects.create(company=cls.a, name="Paddy")
        cls.category_b = MasterCategory.objects.create(company=cls.b, name="Paddy")

    def setUp(self):
        self.client.force_login(self.admin)

    def test_company_lists_are_isolated(self):
        response = self.client.get(reverse("companies:master_data_list", kwargs={"slug": self.a.slug, "kind": "categories"}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["count"], 1)
        self.assertEqual(response.json()["items"][0]["id"], self.category_a.pk)

    def test_cross_company_product_rejected(self):
        response = self.client.post(reverse("companies:master_data_save", kwargs={"slug": self.a.slug, "kind": "products"}), {
            "name": "Paddy Item", "code": "PD-1", "category": self.category_b.pk,
            "unit": self.unit_a.pk, "purchase_rate": "120.00", "sales_rate": "150.00", "is_active": "on",
        })
        self.assertEqual(response.status_code, 400)
        self.assertFalse(MasterProduct.objects.filter(company=self.a, code="PD-1").exists())

    def test_cross_company_record_update_is_404(self):
        response = self.client.post(reverse("companies:master_data_save", kwargs={"slug": self.a.slug, "kind": "categories"}), {
            "id": self.category_b.pk, "name": "Changed", "is_active": "on",
        })
        self.assertEqual(response.status_code, 404)

    def test_disabled_module_forbids_access(self):
        CompanyModule.objects.filter(company=self.a, module_key="master-data").update(is_active=False)
        response = self.client.get(reverse("companies:master_data", kwargs={"slug": self.a.slug}))
        self.assertEqual(response.status_code, 403)

    def test_model_validation_rejects_cross_company_keys(self):
        product = MasterProduct(company=self.a, name="Invalid", code="BAD", category=self.category_b, unit=self.unit_a)
        with self.assertRaises(ValidationError):
            product.full_clean()
