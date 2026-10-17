"""Run with: python manage.py test companies.test_c08"""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import (
    Company, CompanyModule, MasterCategory, MasterGodown, MasterProduct,
    MasterSupplier, MasterUnit, PurchaseOrder, PurchaseOrderItem,
    StockBalance, StockMovement,
)


class InventoryReceiptTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(username="stock_admin", email="stock@example.test", password="sample-pass-83752")
        self.client.force_login(self.user)
        self.a = Company.objects.create(name="Warehouse A", code="STOCK-A")
        self.b = Company.objects.create(name="Warehouse B", code="STOCK-B")
        for company in (self.a, self.b):
            CompanyModule.objects.create(company=company, module_key="inventory", module_name="Inventory", is_active=True)
        category = MasterCategory.objects.create(company=self.a, name="Paddy")
        unit = MasterUnit.objects.create(company=self.a, name="KG", symbol="kg")
        self.product = MasterProduct.objects.create(company=self.a, name="Paddy Rice", code="PD-001", category=category, unit=unit)
        self.godown = MasterGodown.objects.create(company=self.a, number="G1", name="Main")
        supplier = MasterSupplier.objects.create(company=self.a, name="Supplier")
        self.purchase = PurchaseOrder.objects.create(company=self.a, number="PO-SAMPLE-1", supplier=supplier, godown=self.godown, purchase_date=date.today(), status=PurchaseOrder.Status.CONFIRMED, total=Decimal("120.00"), created_by=self.user)
        PurchaseOrderItem.objects.create(purchase=self.purchase, product=self.product, product_name=self.product.name, product_code=self.product.code, unit_name="KG", quantity=Decimal("3.000"), rate=Decimal("40.00"), line_total=Decimal("120.00"))

    def receipt_url(self, company):
        return reverse("companies:inventory_receive_purchase", kwargs={"slug": company.slug, "purchase_id": self.purchase.pk})

    def test_receipt_is_exactly_once(self):
        url = self.receipt_url(self.a)
        first = self.client.post(url)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(self.client.post(url).status_code, 409)
        self.assertEqual(StockMovement.objects.filter(company=self.a).count(), 1)
        self.assertEqual(StockBalance.objects.get(company=self.a, godown=self.godown, product=self.product).quantity, Decimal("3.000"))

    def test_foreign_company_cannot_receive_purchase(self):
        response = self.client.post(self.receipt_url(self.b))
        self.assertEqual(response.status_code, 404)
        self.assertFalse(StockMovement.objects.exists())

    def test_unconfirmed_purchase_cannot_post(self):
        self.purchase.status = PurchaseOrder.Status.DRAFT
        self.purchase.save(update_fields=["status"])
        self.assertEqual(self.client.post(self.receipt_url(self.a)).status_code, 409)
        self.assertFalse(StockBalance.objects.exists())

    def test_unregistered_company_module_is_blocked(self):
        CompanyModule.objects.filter(company=self.a, module_key="inventory").update(is_active=False)
        self.assertEqual(self.client.get(reverse("companies:inventory", kwargs={"slug": self.a.slug})).status_code, 403)
