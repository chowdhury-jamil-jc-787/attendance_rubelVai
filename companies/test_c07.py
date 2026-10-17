"""C07 smoke / tenant isolation tests. Run with: python manage.py test companies.test_c07"""
from datetime import date
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from .models import Company, CompanyModule, MasterSupplier, MasterGodown, MasterCategory, MasterUnit, MasterProduct, PurchaseOrder


class PurchaseIsolationTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(username="c07_admin", email="c07@example.test", password="SafeTemporaryPassword123!")
        self.client.force_login(self.user)
        self.a = Company.objects.create(name="Company C07 A", code="C07-A")
        self.b = Company.objects.create(name="Company C07 B", code="C07-B")
        for company in (self.a, self.b):
            CompanyModule.objects.create(company=company, module_key="purchasing", module_name="Purchasing", is_active=True)
        self.supplier = MasterSupplier.objects.create(company=self.a, name="Supplier A")
        self.godown = MasterGodown.objects.create(company=self.a, name="Warehouse A", number="WH-A")
        cat = MasterCategory.objects.create(company=self.a, name="Paddy")
        unit = MasterUnit.objects.create(company=self.a, name="Kilogram", symbol="kg")
        self.product = MasterProduct.objects.create(company=self.a, name="Paddy A", code="PA-1", category=cat, unit=unit, purchase_rate=Decimal("45.00"))

    def test_company_a_cannot_save_company_b_supplier(self):
        supplier_b = MasterSupplier.objects.create(company=self.b, name="Supplier B")
        response = self.client.post(reverse("companies:purchase_save", kwargs={"slug": self.a.slug}), {
            "purchase_date": date.today().isoformat(), "supplier": str(supplier_b.pk),
            "godown": str(self.godown.pk), "items": '[{"product": %d, "quantity": "2", "rate": "45.00"}]' % self.product.pk,
        })
        self.assertEqual(response.status_code, 400)
        self.assertEqual(PurchaseOrder.objects.count(), 0)

    def test_draft_total_and_confirm_once(self):
        import json
        url = reverse("companies:purchase_save", kwargs={"slug": self.a.slug})
        response = self.client.post(url, {"purchase_date": date.today().isoformat(), "supplier": str(self.supplier.pk), "godown": str(self.godown.pk),
             "items": json.dumps([{"product": self.product.pk, "quantity": "2.5", "rate": "40.00"}])})
        self.assertEqual(response.status_code, 200)
        purchase = PurchaseOrder.objects.get(pk=response.json()["id"])
        self.assertEqual(purchase.total, Decimal("100.00"))
        confirm_url = reverse("companies:purchase_transition", kwargs={"slug": self.a.slug, "purchase_id": purchase.pk, "operation": "confirm"})
        self.assertEqual(self.client.post(confirm_url).status_code, 200)
        self.assertEqual(self.client.post(confirm_url).status_code, 409)
        self.assertEqual(self.client.get(reverse("companies:purchase_detail", kwargs={"slug": self.b.slug, "purchase_id": purchase.pk})).status_code, 404)
