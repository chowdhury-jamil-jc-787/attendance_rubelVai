"""C06 Master Data page-splitting regression checks.

Run locally after migrations:
    python manage.py test companies.test_master_data_redesign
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


class MasterDataRedesignTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.admin = user_model.objects.create_superuser(
            username="rmd_admin", email="admin@sample.test", password="AdminPass123!"
        )
        cls.company = Company.objects.create(name="Rice Mill One", code="RMD-A")
        cls.other = Company.objects.create(name="Rice Mill Two", code="RMD-B")
        for company in (cls.company, cls.other):
            CompanyModule.objects.create(
                company=company, module_key="master-data",
                module_name="Master Data", is_active=True,
            )
        cls.category = MasterCategory.objects.create(
            company=cls.company, name="Paddy", is_active=True,
        )
        cls.foreign_category = MasterCategory.objects.create(
            company=cls.other, name="Foreign Paddy", is_active=True,
        )
        cls.unit = MasterUnit.objects.create(
            company=cls.company, name="Bag", symbol="bag", is_active=True,
        )
        cls.product = MasterProduct.objects.create(
            company=cls.company, name="28 No Paddy", code="28NO",
            category=cls.category, unit=cls.unit,
            purchase_rate="28.75", sales_rate="31.00", is_active=True,
        )

    def setUp(self):
        self.client.force_login(self.admin)

    def endpoint(self, name, *, slug=None, **kwargs):
        return reverse("companies:" + name, kwargs={
            "slug": slug or self.company.slug, **kwargs,
        })

    def test_each_master_list_is_dedicated_and_does_not_embed_edit_form(self):
        pages = {
            "master_data_categories": "categories",
            "master_data_products": "products",
            "master_data_sales_rates": "sales-rates",
            "master_data_purchase_rates": "purchase-rates",
            "master_data_godowns": "godowns",
            "master_data_suppliers": "suppliers",
        }
        for route, kind in pages.items():
            with self.subTest(section=kind):
                response = self.client.get(self.endpoint(route))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'data-mode="list"')
                self.assertContains(response, 'data-kind="' + kind + '"')
                self.assertNotContains(response, 'id="rmdForm"')

    def test_create_page_is_separate_and_has_current_company(self):
        for kind in ("categories", "products", "godowns", "suppliers"):
            with self.subTest(kind=kind):
                response = self.client.get(self.endpoint("master_data_create", kind=kind))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'data-mode="form"')
                self.assertContains(response, self.company.name)
                self.assertContains(response, 'id="rmdForm"')

    def test_cannot_create_standalone_rate_without_product(self):
        response = self.client.get(self.endpoint("master_data_create", kind="purchase-rates"))
        self.assertEqual(response.status_code, 404)

    def test_rate_edit_is_separate_and_keeps_product_identity(self):
        response = self.client.get(self.endpoint(
            "master_data_edit", kind="purchase-rates", item_id=self.product.pk,
        ))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-mode="form"')
        self.assertContains(response, 'name="purchase_rate"')
        self.assertContains(response, self.product.name)
        self.assertNotContains(response, 'name="sales_rate"')

    def test_cannot_edit_another_company_record(self):
        response = self.client.get(self.endpoint(
            "master_data_edit", kind="categories", item_id=self.foreign_category.pk,
        ))
        self.assertEqual(response.status_code, 404)

    def test_suggestions_are_company_scoped(self):
        response = self.client.get(self.endpoint("master_data_suggestions", kind="categories"), {"q": "paddy"})
        self.assertEqual(response.status_code, 200)
        labels = [row["label"] for row in response.json()["suggestions"]]
        self.assertIn("Paddy", labels)
        self.assertNotIn("Foreign Paddy", labels)

    def test_suggestions_match_product_code(self):
        response = self.client.get(self.endpoint("master_data_suggestions", kind="products"), {"q": "28NO"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["suggestions"][0]["label"], self.product.name)

    def test_short_suggestions_do_not_query_all(self):
        response = self.client.get(self.endpoint("master_data_suggestions", kind="products"), {"q": "a"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["suggestions"], [])

    def test_create_updates_username_and_audit_via_original_endpoint(self):
        response = self.client.post(self.endpoint("master_data_save", kind="categories"), {
            "name": "Maize", "is_bag": "true", "product_type": "main",
            "is_active": "true", "created_by_username": "fake-user",
        })
        self.assertEqual(response.status_code, 200, response.content)
        record = MasterCategory.objects.get(company=self.company, name="Maize")
        self.assertEqual(record.created_by_username, self.admin.get_username())
        self.assertTrue(CompanyActivityEvent.objects.filter(
            company=self.company, entity_type="categories", action="create",
            actor_username=self.admin.get_username(), record_pk=record.pk,
        ).exists())

    def test_disabled_module_blocks_form_pages_and_suggestions(self):
        CompanyModule.objects.filter(company=self.company, module_key="master-data").update(is_active=False)
        for name, kwargs in (
            ("master_data_create", {"kind": "categories"}),
            ("master_data_edit", {"kind": "categories", "item_id": self.category.pk}),
            ("master_data_suggestions", {"kind": "categories"}),
        ):
            with self.subTest(route=name):
                response = self.client.get(self.endpoint(name, **kwargs))
                self.assertEqual(response.status_code, 403)
