"""C05 company-scoped access regressions; no legacy HR models are touched."""

import json
from types import MappingProxyType
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.test import RequestFactory, TestCase
from django.urls import resolve, reverse

from .access_forms import CompanyMemberForm, CompanyRoleForm
from .company_access import ensure_company_roles, get_company_access
from .models import Company, CompanyMembership, CompanyModule, CompanyRole
from .module_registry import ModuleRoute
from .views import company_module_navigation_data, company_module_manage
from .access_views import company_role_update, company_member_update
from .workspace_security import company_module_required


class CompanyAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.platform_admin = user_model.objects.create_superuser(
            username="erp_platform_admin", email="admin@example.com", password="test-admin-pass"
        )
        cls.alice = user_model.objects.create_user(
            username="erp_alice", email="alice@example.com", password="test-alice-pass"
        )
        cls.bob = user_model.objects.create_user(
            username="erp_bob", email="bob@example.com", password="test-bob-pass"
        )
        cls.alpha = Company.objects.create(name="C05 Alpha", code="C05ALPHA")
        cls.beta = Company.objects.create(name="C05 Beta", code="C05BETA")
        ensure_company_roles(cls.alpha)
        ensure_company_roles(cls.beta)
        cls.alpha_admin_role = CompanyRole.objects.get(company=cls.alpha, code="company-admin")
        cls.alpha_staff_role = CompanyRole.objects.get(company=cls.alpha, code="company-staff")
        cls.beta_admin_role = CompanyRole.objects.get(company=cls.beta, code="company-admin")
        cls.member_alice = CompanyMembership.objects.create(
            company=cls.alpha, user=cls.alice, role=cls.alpha_staff_role
        )
        cls.module = CompanyModule.objects.create(
            company=cls.alpha, module_key="purchasing", module_name="Purchasing", is_active=True
        )
        cls.beta_module = CompanyModule.objects.create(
            company=cls.beta, module_key="purchasing", module_name="Purchasing", is_active=True
        )
        # Explicit least-privilege grant: staff is not granted every future app.
        cls.alpha_staff_role.module_permissions = {"purchasing": ["view"]}
        cls.alpha_staff_role.save(update_fields=["module_permissions"])


    def setUp(self):
        self.factory = RequestFactory()

    def request_for(self, user, path, **query):
        request = self.factory.get(path, query)
        request.user = user
        request.resolver_match = resolve(path)
        return request

    def test_one_user_can_have_multiple_company_memberships(self):
        CompanyMembership.objects.create(
            company=self.beta, user=self.alice, role=self.beta_admin_role
        )
        alpha_req = self.request_for(
            self.alice, reverse("companies:detail", kwargs={"slug": self.alpha.slug})
        )
        beta_req = self.request_for(
            self.alice, reverse("companies:detail", kwargs={"slug": self.beta.slug})
        )
        self.assertNotEqual(
            get_company_access(alpha_req, self.alpha.slug).role.code,
            get_company_access(beta_req, self.beta.slug).role.code,
        )

    def test_unassigned_company_is_hidden(self):
        request = self.request_for(
            self.alice, reverse("companies:detail", kwargs={"slug": self.beta.slug})
        )
        with self.assertRaises(Http404):
            get_company_access(request, self.beta.slug)

    def test_wrong_company_role_is_rejected(self):
        form = CompanyMemberForm({
            "user_id": self.bob.pk,
            "role_id": self.beta_admin_role.pk,
            "is_active": "1",
        }, company=self.alpha)
        self.assertFalse(form.is_valid())
        self.assertIn("role_id", form.errors)

    def test_model_denies_cross_company_role(self):
        member = CompanyMembership(
            company=self.alpha, user=self.bob, role=self.beta_admin_role
        )
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            member.save()

    def test_role_cannot_import_another_company_module_key(self):
        CompanyModule.objects.create(
            company=self.beta, module_key="private-beta", module_name="Private beta"
        )
        form = CompanyRoleForm({
            "name": "Risky role",
            "code": "risky",
            "permissions": json.dumps(["workspace.view"]),
            "module_permissions": json.dumps({"private-beta": ["view"]}),
        }, company=self.alpha)
        self.assertFalse(form.is_valid())
        self.assertIn("module_permissions", form.errors)

    def test_module_permission_cannot_escalate_legacy_django_rights(self):
        access = get_company_access(
            self.request_for(self.alice, reverse("companies:detail", kwargs={"slug": self.alpha.slug})),
            self.alpha.slug,
        )
        self.assertTrue(access.can_module("purchasing", "view"))
        self.assertFalse(access.can_module("purchasing", "edit"))
        self.assertFalse(self.alice.is_staff)
        self.assertFalse(self.alice.is_superuser)

    def test_unassigned_user_cannot_list_module_navigation(self):
        url = reverse("companies:module_navigation_data", kwargs={"slug": self.alpha.slug})
        request = self.request_for(self.bob, url)
        with self.assertRaises(Http404):
            company_module_navigation_data(request, slug=self.alpha.slug)

    def test_member_cannot_manage_company_modules(self):
        url = reverse("companies:module_manage", kwargs={"slug": self.alpha.slug})
        request = self.request_for(self.alice, url)
        with self.assertRaises(PermissionDenied):
            company_module_manage(request, slug=self.alpha.slug)

    def test_role_permissions_control_registered_module_actions(self):
        url = reverse("companies:detail", kwargs={"slug": self.alpha.slug})
        request = self.request_for(self.alice, url)

        @company_module_required("purchasing", action="edit")
        def edit_page(request, slug):
            return HttpResponse("Editing " + request.workspace_company.code)

        @company_module_required("purchasing", action="view")
        def view_page(request, slug):
            return HttpResponse("Viewing " + request.workspace_company.code)

        registered = MappingProxyType({
            "purchasing": ModuleRoute(home_url_name="companies:detail")
        })
        with patch("companies.module_registry.MODULE_ROUTE_REGISTRY", registered):
            with self.assertRaises(PermissionDenied):
                edit_page(request, slug=self.alpha.slug)
            response = view_page(request, slug=self.alpha.slug)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"Viewing C05ALPHA")

    def test_inactive_membership_revokes_company_access(self):
        self.member_alice.is_active = False
        self.member_alice.save(update_fields=["is_active"])
        url = reverse("companies:detail", kwargs={"slug": self.alpha.slug})
        with self.assertRaises(Http404):
            get_company_access(self.request_for(self.alice, url), self.alpha.slug)

    def test_role_update_is_always_company_scoped(self):
        # A company admin does not gain access to Beta's role through the ID.
        self.member_alice.role = self.alpha_admin_role
        self.member_alice.save(update_fields=["role"])
        url = reverse("companies:role_update", kwargs={
            "slug": self.alpha.slug, "role_id": self.beta_admin_role.pk,
        })
        request = self.factory.post(url, {
            "name": "Tampered",
            "permissions": json.dumps(["workspace.view"]),
            "module_permissions": "{}",
        })
        request.user = self.alice
        with self.assertRaises(Http404):
            company_role_update(
                request, slug=self.alpha.slug,
                role_id=self.beta_admin_role.pk,
            )

    def test_membership_update_does_not_use_foreign_company_member_id(self):
        foreign = CompanyMembership.objects.create(
            company=self.beta, user=self.bob, role=self.beta_admin_role
        )
        self.member_alice.role = self.alpha_admin_role
        self.member_alice.save(update_fields=["role"])
        url = reverse("companies:member_update", kwargs={
            "slug": self.alpha.slug, "member_id": foreign.pk,
        })
        request = self.factory.post(url, {
            "role_id": self.alpha_staff_role.pk, "is_active": "0",
        })
        request.user = self.alice
        with self.assertRaises(Http404):
            company_member_update(
                request, slug=self.alpha.slug, member_id=foreign.pk,
            )
        foreign.refresh_from_db()
        self.assertTrue(foreign.is_active)

    def test_role_cannot_grant_legacy_permissions_as_erp_rights(self):
        form = CompanyRoleForm({
            "name": "Bad permission",
            "code": "bad-permission",
            "permissions": json.dumps(["auth.change_user", "workspace.view"]),
            "module_permissions": "{}",
        }, company=self.alpha)
        self.assertFalse(form.is_valid())
        self.assertIn("module_permissions", form.errors)

    def test_default_roles_are_idempotent(self):
        before = CompanyRole.objects.filter(company=self.alpha).count()
        ensure_company_roles(self.alpha)
        ensure_company_roles(self.alpha)
        self.assertEqual(CompanyRole.objects.filter(company=self.alpha).count(), before)
