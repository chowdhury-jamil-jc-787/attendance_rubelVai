"""Run after integrating the app: python manage.py test reports."""

from datetime import date
from decimal import Decimal
from io import BytesIO

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse, resolve

from companies.models import (
    Company,
    CompanyModule,
    CompanyRole,
    CompanyMembership,
    MasterCategory,
    MasterUnit,
    MasterProduct,
    MasterGodown,
    StockBalance,
)

from companies.module_registry import (
    MODULE_ROUTE_REGISTRY,
    module_navigation_entry,
)

from erp_accounting.models import (
    AccountMainHead,
    AccountSubHead,
    AccountInformation,
)

from .catalog import REPORTS, GROUPS
from .datasets import DATASETS
from .services import PAGE_SIZE, columns


class ReportsTests(TestCase):

    # ========================================================
    # TEST DATABASE SETUP
    # ========================================================

    @classmethod
    def setUpTestData(cls):

        User = get_user_model()

        cls.user = User.objects.create_user(
            username="reports_viewer",
        )

        cls.outsider = User.objects.create_user(
            username="reports_outsider",
        )

        cls.a = Company.objects.create(
            name="Report Company Alpha",
            code="RP-A",
        )

        cls.b = Company.objects.create(
            name="Report Company Beta",
            code="RP-B",
        )

        for company in (cls.a, cls.b):

            CompanyModule.objects.create(
                company=company,
                module_key="reports",
                module_name="Reports",
                is_active=True,
            )

            unit = MasterUnit.objects.create(
                company=company,
                name="Kilogram",
                symbol="kg",
            )

            category = MasterCategory.objects.create(
                company=company,
                name="Paddy",
            )

            godown = MasterGodown.objects.create(
                company=company,
                number="G01",
                name="Warehouse",
            )

            product = MasterProduct.objects.create(
                company=company,
                name=company.code + " Product",
                code="P01",
                unit=unit,
                category=category,
                alert_quantity=Decimal("10"),
            )

            StockBalance.objects.create(
                company=company,
                godown=godown,
                product=product,
                quantity=Decimal("5"),
            )

            head = AccountMainHead.objects.create(
                company=company,
                name="Assets",
                code="A",
                account_type="Asset",
            )

            sub = AccountSubHead.objects.create(
                company=company,
                main_head=head,
                name="Parties",
                short_name="PT",
            )

            account = AccountInformation.objects.create(
                company=company,
                subhead=sub,
                name=company.code + " Account",
                opening_balance=Decimal("50"),
            )

            if company == cls.a:

                cls.product = product
                cls.account = account
                cls.godown = godown
                cls.category = category
                cls.unit = unit

            else:

                cls.foreign_product = product

        role = CompanyRole.objects.create(
            company=cls.a,
            name="Report viewer",
            code="report-viewer",
            permissions=["workspace.view"],
            module_permissions={
                "reports": ["view"],
            },
        )

        CompanyMembership.objects.create(
            company=cls.a,
            user=cls.user,
            role=role,
        )

    def setUp(self):

        self.client.force_login(self.user)

    # ========================================================
    # URL HELPERS
    # ========================================================

    def url(
        self,
        key="stock-report",
        suffix="data",
        company=None,
        **kwargs,
    ):

        return reverse(
            "companies:reports_" + suffix,
            kwargs={
                "slug": (company or self.a).slug,
                "key": key,
                **kwargs,
            },
        )

    def home_url(self, company=None):

        return reverse(
            "companies:reports",
            kwargs={
                "slug": (company or self.a).slug,
            },
        )

    def named_report_url(self, report, company=None):

        return reverse(
            f"companies:reports_{report.key.replace('-', '_')}",
            kwargs={
                "slug": (company or self.a).slug,
            },
        )

    # ========================================================
    # NEW — REPORT HOME REDIRECT
    # ========================================================

    def test_reports_home_redirect(self):

        first_report = REPORTS[0]

        response = self.client.get(
            self.home_url(),
        )

        expected_url = reverse(
            "companies:reports_detail",
            kwargs={
                "slug": self.a.slug,
                "key": first_report.key,
            },
        )

        self.assertRedirects(
            response,
            expected_url,
            status_code=302,
            fetch_redirect_response=False,
        )

    # ========================================================
    # NEW — ALL INDIVIDUAL REPORT ROUTES
    # ========================================================

    def test_individual_named_report_routes(self):

        self.assertEqual(len(REPORTS), 27)

        urls = set()

        for report in REPORTS:

            with self.subTest(report=report.key):

                named_url = self.named_report_url(report)

                generic_url = reverse(
                    "companies:reports_detail",
                    kwargs={
                        "slug": self.a.slug,
                        "key": report.key,
                    },
                )

                self.assertEqual(
                    named_url,
                    generic_url,
                )

                resolved = resolve(named_url)

                self.assertEqual(
                    resolved.view_name,
                    f"companies:reports_{report.key.replace('-', '_')}",
                )

                self.assertEqual(
                    resolved.kwargs["key"],
                    report.key,
                )

                self.assertEqual(
                    resolved.kwargs["slug"],
                    self.a.slug,
                )

                urls.add(named_url)

        self.assertEqual(len(urls), 27)

    # ========================================================
    # NEW — REPORTS MODULE REGISTRATION
    # ========================================================

    def test_reports_module_registration(self):

        self.assertIn(
            "reports",
            MODULE_ROUTE_REGISTRY,
        )

        registration = MODULE_ROUTE_REGISTRY["reports"]

        self.assertEqual(
            registration.home_url_name,
            "companies:reports",
        )

        self.assertEqual(
            len(registration.children),
            len(REPORTS),
        )

        for report, child in zip(
            REPORTS,
            registration.children,
        ):

            with self.subTest(report=report.key):

                self.assertEqual(
                    child.title,
                    report.title,
                )

                self.assertEqual(
                    child.group,
                    report.group,
                )

                self.assertEqual(
                    child.url_name,
                    f"companies:reports_{report.key.replace('-', '_')}",
                )

    # ========================================================
    # NEW — GROUPED SIDEBAR NAVIGATION
    # ========================================================

    def test_reports_sidebar_groups(self):

        module = CompanyModule.objects.get(
            company=self.a,
            module_key="reports",
        )

        entry = module_navigation_entry(
            self.a,
            module,
        )

        self.assertIsNotNone(entry)

        self.assertTrue(
            entry["is_implemented"],
        )

        self.assertEqual(
            len(entry["children"]),
            27,
        )

        sidebar_groups = entry["sidebar_children"]

        self.assertEqual(
            len(sidebar_groups),
            3,
        )

        expected_groups = {
            group: [
                report
                for report in REPORTS
                if report.group == group
            ]
            for group in GROUPS
        }

        actual_group_names = [
            group["title"]
            for group in sidebar_groups
        ]

        self.assertEqual(
            actual_group_names,
            list(GROUPS),
        )

        for group in sidebar_groups:

            with self.subTest(group=group["title"]):

                self.assertEqual(
                    group["type"],
                    "group",
                )

                expected_reports = expected_groups[
                    group["title"]
                ]

                self.assertEqual(
                    len(group["children"]),
                    len(expected_reports),
                )

                for link, report in zip(
                    group["children"],
                    expected_reports,
                ):

                    self.assertEqual(
                        link["type"],
                        "link",
                    )

                    self.assertEqual(
                        link["title"],
                        report.title,
                    )

                    self.assertEqual(
                        link["url"],
                        self.named_report_url(report),
                    )

    # ========================================================
    # NEW — REPORT PAGE RENDERING
    # ========================================================

    def test_report_detail_page(self):

        response = self.client.get(
            self.url(
                key="stock-report",
                suffix="detail",
            ),
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertTemplateUsed(
            response,
            "reports/detail.html",
        )

        self.assertContains(response, 'id="rpDetail"')
        self.assertContains(response, 'id="rpFilters"')
        self.assertContains(response, 'id="rpTable"')
        self.assertContains(response, 'id="rpSentinel"')
        self.assertContains(response, 'id="rpExcel"')
        self.assertContains(response, 'id="rpPdf"')

        self.assertNotContains(
            response,
            "All reports",
        )

        self.assertNotContains(
            response,
            "Browse available reports",
        )

    # ========================================================
    # REPORT CATALOG AND QUERY VALIDATION
    # ========================================================

    def test_catalog_and_all_query_shapes(self):

        self.assertEqual(len(REPORTS), 27)

        for report in REPORTS:

            for variant in (
                report.selected("default"),
                *report.variants.values(),
            ):

                if variant.dataset:

                    self.assertIn(
                        variant.dataset,
                        DATASETS,
                    )

        for key, dataset in DATASETS.items():

            for source in dataset.sources:

                with self.subTest(
                    dataset=key,
                    model=source.model,
                ):

                    self.assertEqual(
                        len(source.columns),
                        len(dataset.columns),
                    )

                    # Compile and execute the actual ORM query
                    # against the isolated test database.

                    list(
                        source.query(self.a, {})[:1],
                    )

    # ========================================================
    # COMPANY DATA ISOLATION
    # ========================================================

    def test_company_isolation(self):

        response = self.client.get(
            self.url(),
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        text = response.content.decode()

        self.assertIn(
            "RP-A Product",
            text,
        )

        self.assertNotIn(
            "RP-B Product",
            text,
        )

        self.assertEqual(
            self.client.get(
                self.url(company=self.b),
            ).status_code,
            404,
        )

        self.assertEqual(
            self.client.get(
                self.url(),
                {
                    "product": self.foreign_product.pk,
                },
            ).status_code,
            400,
        )

    # ========================================================
    # DISABLED REPORTS MODULE
    # ========================================================

    def test_disabled_module(self):

        CompanyModule.objects.filter(
            company=self.a,
            module_key="reports",
        ).update(
            is_active=False,
        )

        self.assertEqual(
            self.client.get(
                self.url(),
            ).status_code,
            404,
        )

        self.assertEqual(
            self.client.get(
                self.home_url(),
            ).status_code,
            404,
        )

    # ========================================================
    # UNAUTHORIZED COMPANY ACCESS
    # ========================================================

    def test_no_membership(self):

        self.client.force_login(
            self.outsider,
        )

        self.assertEqual(
            self.client.get(
                self.url(),
            ).status_code,
            404,
        )

        self.assertEqual(
            self.client.get(
                self.home_url(),
            ).status_code,
            404,
        )

    # ========================================================
    # FINANCIAL DATA INTEGRITY
    # ========================================================

    def test_unavailable_finance_is_not_zero(self):

        response = self.client.get(
            self.url("balance-sheet"),
        )

        self.assertEqual(
            response.status_code,
            422,
        )

        self.assertNotIn(
            "rows",
            response.json(),
        )

    # ========================================================
    # FILTER VALIDATION AND SIGNED CURSORS
    # ========================================================

    def test_filter_validation_and_signed_cursor(self):

        self.assertEqual(
            self.client.get(
                self.url("product-ledger"),
                {
                    "from_date": "2026-12-02",
                    "to_date": "2026-12-01",
                },
            ).status_code,
            400,
        )

        self.assertEqual(
            self.client.get(
                self.url(),
                {
                    "cursor": "forged",
                },
            ).status_code,
            400,
        )

        self.assertEqual(
            self.client.get(
                self.url(),
                {
                    "unknown": "1",
                },
            ).status_code,
            400,
        )

    # ========================================================
    # INFINITE SCROLL — PREVENT DUPLICATE RECORDS
    # ========================================================

    def test_pages_do_not_repeat_records(self):

        for index in range(PAGE_SIZE + 3):

            product = MasterProduct.objects.create(
                company=self.a,
                name=f"Pagination product {index}",
                code=f"PG{index}",
                category=self.category,
                unit=self.unit,
            )

            StockBalance.objects.create(
                company=self.a,
                godown=self.godown,
                product=product,
                quantity=1,
            )

        first = self.client.get(
            self.url(),
        ).json()

        self.assertEqual(
            len(first["rows"]),
            PAGE_SIZE,
        )

        second = self.client.get(
            self.url(),
            {
                "cursor": first["next_cursor"],
            },
        ).json()

        self.assertFalse(
            second["has_more"],
        )

        self.assertEqual(
            len(second["rows"]),
            4,
        )

        first_ids = {
            row["id"]
            for row in first["rows"]
        }

        second_ids = {
            row["id"]
            for row in second["rows"]
        }

        self.assertFalse(
            first_ids & second_ids,
        )

        self.assertEqual(
            self.client.get(
                self.url(),
                {
                    "cursor": first["next_cursor"],
                    "q": "changed",
                },
            ).status_code,
            400,
        )

    # ========================================================
    # EXCEL EXPORT — COMPANY DATA ISOLATION
    # ========================================================

    def test_excel_export_scope(self):

        from openpyxl import load_workbook

        response = self.client.get(
            self.url(
                suffix="export",
                format="xlsx",
            ),
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        workbook = load_workbook(
            BytesIO(response.content),
            read_only=True,
        )

        try:

            sheet = workbook.active

            text = " ".join(
                str(value)
                for row in sheet.values
                for value in row
            )

            self.assertIn(
                "RP-A Product",
                text,
            )

            self.assertNotIn(
                "RP-B Product",
                text,
            )

        finally:

            workbook.close()