"""C05: ERP-only roles, memberships and guards.

Never use an ERP grant as a Django auth.Group permission. Django legacy
management permissions remain owned by their existing apps.
"""

from dataclasses import dataclass
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404

from .models import Company, CompanyMembership, CompanyRole


PERMISSION_LABELS = {
    "workspace.view": "View company workspace",
    "members.view": "View company members",
    "members.manage": "Assign and update members",
    "roles.view": "View company roles",
    "roles.manage": "Create and edit roles",
    "modules.manage": "Configure company applications",
}
MODULE_ACTIONS = ("view", "create", "edit", "delete")

DEFAULT_ROLES = (
    (
        "company-admin", "Company Admin",
        "Manage this company's applications, members and access.",
        tuple(PERMISSION_LABELS),
        {"*": list(MODULE_ACTIONS)},
    ),
    (
        "company-manager", "Company Manager",
        "Operate permitted company applications.",
        ("workspace.view", "members.view"),
        {},
    ),
    (
        "company-staff", "Company Staff",
        "Read permitted company applications.",
        ("workspace.view",),
        {},
    ),
)


def validate_role_permissions(company, permissions, module_permissions):
    """Reject client-supplied unknown grants and foreign-company module keys."""
    if not isinstance(permissions, list) or any(
        not isinstance(code, str) or code not in PERMISSION_LABELS
        for code in permissions
    ):
        raise ValueError("Unsupported company permission.")
    if len(permissions) != len(set(permissions)):
        raise ValueError("Duplicate company permission.")
    if any(code != "workspace.view" for code in permissions) and "workspace.view" not in permissions:
        raise ValueError("Other ERP permissions require workspace access.")
    if not isinstance(module_permissions, dict):
        raise ValueError("Invalid application access configuration.")

    allowed_modules = set(
        company.modules.values_list("module_key", flat=True)
    )
    for key, actions in module_permissions.items():
        if key != "*" and key not in allowed_modules:
            raise ValueError("Application does not belong to this company.")
        if not isinstance(actions, list) or any(
            not isinstance(action, str) or action not in MODULE_ACTIONS
            for action in actions
        ):
            raise ValueError("Unsupported application permission.")
        if len(actions) != len(set(actions)):
            raise ValueError("Duplicate application permission.")
        if any(action != "view" for action in actions) and "view" not in actions:
            raise ValueError("Application edit permissions require view access.")


def ensure_company_roles(company):
    """Seed missing standard roles without modifying any existing role settings.

    Safe to call after company creation or on opening the access center.
    Not called for every workspace request.
    """
    for code, name, description, permissions, modules in DEFAULT_ROLES:
        CompanyRole.objects.get_or_create(
            company=company,
            code=code,
            defaults={
                "name": name,
                "description": description,
                "permissions": list(permissions),
                "module_permissions": modules,
                "is_system": True,
            },
        )


@dataclass
class CompanyAccess:
    company: Company
    user: object
    membership: CompanyMembership | None = None

    @property
    def is_platform_admin(self):
        return bool(self.user.is_superuser)

    @property
    def role(self):
        return self.membership.role if self.membership is not None else None

    def can(self, permission):
        if not self.company.is_active and not self.is_platform_admin:
            return False
        if self.is_platform_admin:
            return True
        return bool(
            self.membership
            and self.membership.is_active
            and getattr(self.user, "is_active", True)
            and self.role
            and "workspace.view" in (self.role.permissions or [])
            and permission in (self.role.permissions or [])
        )

    def can_module(self, module_key, action="view"):
        if action not in MODULE_ACTIONS:
            return False
        if not self.company.is_active:
            return False
        if self.is_platform_admin:
            return True
        if not self.can("workspace.view"):
            return False
        mapping = self.role.module_permissions or {}
        # Explicit per-module grants override wildcard grants, including []
        actions = mapping.get(module_key, mapping.get("*", []))
        return action in actions

    def allowed_module_keys(self, keys):
        return [key for key in keys if self.can_module(key)]

    def template_flags(self):
        return {
            "can_manage_modules": self.can("modules.manage"),
            "can_view_members": self.can("members.view"),
            "can_manage_members": self.can("members.manage"),
            "can_view_roles": self.can("roles.view"),
            "can_manage_roles": self.can("roles.manage"),
            "can_manage_company": self.is_platform_admin,
            "can_view_access_center": (
                self.can("members.view") or self.can("roles.view")
                or self.can("members.manage") or self.can("roles.manage")
            ),
        }


def get_company_access(request, slug):
    """Resolve the URL's company and the requesting user's exact membership."""
    company = get_object_or_404(Company, slug=slug)
    if not request.user.is_authenticated or not getattr(request.user, "is_active", True):
        raise PermissionDenied
    if request.user.is_superuser:
        return CompanyAccess(company=company, user=request.user)
    if not getattr(request.user, "pk", None):
        raise PermissionDenied
    if not company.is_active:
        raise Http404("Company workspace is not available.")
    membership = (
        CompanyMembership.objects.select_related("role")
        .filter(company=company, user=request.user, is_active=True)
        .first()
    )
    if membership is None:
        # Do not reveal the existence of other companies to unassigned users.
        raise Http404("Company workspace not found.")
    return CompanyAccess(
        company=company, user=request.user, membership=membership
    )


def company_permission_required(permission):
    if permission not in PERMISSION_LABELS:
        raise ValueError("Unknown ERP permission: " + str(permission))

    def decorate(view_func):
        @wraps(view_func)
        @login_required
        def wrapped(request, *args, **kwargs):
            slug = kwargs.get("slug")
            if not slug:
                raise Http404("Company slug is required.")
            access = get_company_access(request, slug)
            if not access.can(permission):
                raise PermissionDenied
            request.company_access = access
            request.workspace_company = access.company
            return view_func(request, *args, **kwargs)

        return wrapped

    return decorate


def company_access_center_required(view_func):
    @wraps(view_func)
    @login_required
    def wrapped(request, *args, **kwargs):
        slug = kwargs.get("slug")
        if not slug:
            raise Http404("Company slug is required.")
        access = get_company_access(request, slug)
        if not any(access.can(code) for code in (
            "members.view", "members.manage", "roles.view", "roles.manage"
        )):
            raise PermissionDenied
        request.company_access = access
        request.workspace_company = access.company
        return view_func(request, *args, **kwargs)

    return wrapped
