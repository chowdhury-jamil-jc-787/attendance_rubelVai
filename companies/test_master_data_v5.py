"""V5 field, permission, company-isolation and auditing regression tests.

Run after applying generated migrations:
    python manage.py test companies.test_master_data_v5
"""
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import (
    Company, CompanyActivityEvent, CompanyModule,
    MasterCategory, MasterProduct, MasterUnit,
)


class MasterDataV5Tests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_type = get_user_model()
        cls.creator = user_type.objects.create_superuser(
            username="v5creator", email="v5creator@example.test", password="TestPass123!"
        )
        cls.editor = user_type.objects.create_superuser(
            username="v5editor", email="v5editor@example.test", password="TestPass123!"
        )
        cls.company = Company.objects.create(name="V5 Rice Mill", code="V5-MILL")
        cls.other = Company.objects.create(name="V5 Other Mill", code="V5-OTHER")
        for company in (cls.company, cls.other):
            CompanyModule.objects.create(
                company=company, module_key="master-data",
                module_name="Master Data", is_active=True,
            )
        cls.other_category = MasterCategory.objects.create(
            company=cls.other, name="Foreign Category"
        )
        cls.unit = MasterUnit.objects.create(
            company=cls.company, name="Bag", symbol="bag"
        )

    def setUp(self):
        self.client.force_login(self.creator)

    def address(self, url_name, **kwargs):
        return reverse("companies:" + url_name, kwargs={
            "slug": self.company.slug, **kwargs
        })

    def create_category(self):
        response = self.client.post(self.address("master_data_save", kind="categories"), {
            "name": "Rice", "product_type": "main", "interest_rate": "2.1250",
            "report_type_sl": "105", "is_bag": "true", "is_active": "true",
            "created_by_username": "not-real",
        })
        self.assertEqual(response.status_code, 200, response.content)
        return MasterCategory.objects.get(company=self.company, name="Rice")

    def test_interest_rate_report_type_and_user_are_persisted(self):
        item = self.create_category()
        self.assertEqual(str(item.interest_rate), "2.1250")
        self.assertEqual(item.report_type_sl, "105")
        self.assertEqual(item.created_by_username, "v5creator")
        event = CompanyActivityEvent.objects.get(
            company=self.company, entity_type="categories", action="create",
            record_pk=item.pk,
        )
        self.assertEqual(event.actor_username, "v5creator")
        self.assertEqual(event.after["interest_rate"], "2.1250")
        self.assertEqual(event.after["report_type_sl"], "105")

    def test_product_bag_rates_insert_bag_and_second_category(self):
        category = self.create_category()
        alternative = MasterCategory.objects.create(company=self.company, name="Byproduct")
        response = self.client.post(self.address("master_data_save", kind="products"), {
            "name": "25 Kg Rice", "code": "RICE25", "category": str(category.pk),
            "unit": str(self.unit.pk), "additional_category": str(alternative.pk),
            "units_per_bag": "25", "units_per_mon": "40",
            "purchase_rate_bag": "500.75", "sales_rate_bag": "550.50",
            "purchase_rate": "20.03", "sales_rate": "22.02",
            "insert_bag": "on", "insert_card": "on", "is_active": "true",
        })
        self.assertEqual(response.status_code, 200, response.content)
        product = MasterProduct.objects.get(company=self.company, code="RICE25")
        self.assertEqual(product.additional_category_id, alternative.pk)
        self.assertTrue(product.insert_bag)
        self.assertTrue(product.insert_card)
        self.assertEqual(str(product.purchase_rate_bag), "500.75")
        self.assertEqual(str(product.sales_rate_bag), "550.50")
        self.assertEqual(product.created_by_username, "v5creator")
        self.assertEqual(product.updated_by_username, "v5creator")
        self.assertTrue(CompanyActivityEvent.objects.filter(
            company=self.company, entity_type="products", action="create",
            record_pk=product.pk,
        ).exists())

    def test_other_company_additional_category_is_rejected(self):
        category = self.create_category()
        response = self.client.post(self.address("master_data_save", kind="products"), {
            "name": "Wrong Category", "code": "WRONG", "category": str(category.pk),
            "additional_category": str(self.other_category.pk),
            "unit": str(self.unit.pk), "units_per_bag": "1", "units_per_mon": "40",
            "purchase_rate": "1.00", "sales_rate": "1.00",
            "purchase_rate_bag": "1.00", "sales_rate_bag": "1.00",
            "is_active": "true",
        })
        self.assertEqual(response.status_code, 400, response.content)
        self.assertFalse(MasterProduct.objects.filter(code="WRONG").exists())

    def test_update_keeps_creator_and_logs_editor(self):
        category = self.create_category()
        self.client.force_login(self.editor)
        result = self.client.post(self.address("master_data_save", kind="categories"), {
            "id": str(category.pk), "name": "Rice", "product_type": "main",
            "interest_rate": "3.7500", "report_type_sl": "115",
            "is_active": "true", "created_by_username": "fake",
        })
        self.assertEqual(result.status_code, 200, result.content)
        category.refresh_from_db()
        self.assertEqual(category.created_by_username, "v5creator")
        self.assertEqual(category.updated_by_username, "v5editor")
        event = CompanyActivityEvent.objects.get(
            company=self.company, entity_type="categories", action="update",
            record_pk=category.pk,
        )
        self.assertEqual(event.actor_username, "v5editor")
        self.assertEqual(event.changed_fields["interest_rate"]["after"], "3.7500")

    def test_new_unit_button_uses_existing_audited_endpoint(self):
        response = self.client.post(self.address("master_data_save", kind="units"), {
            "name": "Mon", "symbol": "mon", "is_active": "true",
        })
        self.assertEqual(response.status_code, 200, response.content)
        unit = MasterUnit.objects.get(company=self.company, name="Mon")
        self.assertEqual(unit.created_by_username, "v5creator")
        self.assertTrue(CompanyActivityEvent.objects.filter(
            company=self.company, entity_type="units", action="create",
            record_pk=unit.pk,
        ).exists())

    def test_form_has_submit_button_and_new_fields(self):
        response = self.client.get(self.address("master_data_create", kind="products"))
        self.assertEqual(response.status_code, 200)
        for name in (
            "purchase_rate_bag", "sales_rate_bag", "insert_bag",
            "insert_card", "additional_category", "units_per_mon",
        ):
            self.assertContains(response, 'name="' + name + '"')
        self.assertContains(response, 'id="rmdAddUnit"')
        self.assertContains(response, 'id="rmdSubmit"')
        category = self.client.get(self.address("master_data_create", kind="categories"))
        self.assertContains(category, 'name="interest_rate"')
        self.assertContains(category, 'name="report_type_sl"')
