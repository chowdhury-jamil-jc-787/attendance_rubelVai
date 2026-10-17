
"""C04-C/C05: Strict company/module guard, independent of legacy HR.

C05 permits an assigned company member only when their active role grants
this exact module action, the company module is enabled, and a trusted route
registration exists. Nothing here grants Django auth.Group permissions.
"""

from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404

from . import module_registry as registry
from .company_access import MODULE_ACTIONS, get_company_access
from .models import CompanyModule


def company_module_required(module_key: str, action: str = "view"):
    """Deny disabled/inactive/unregistered modules BEFORE business view code.

    The decorated view must ALSO scope all of its business queries and writes
    to request.workspace_company.
    """
    if not isinstance(module_key, str) or not module_key:
        raise ValueError("A fixed, non-empty module key is required.")
    if action not in MODULE_ACTIONS:
        raise ValueError("Unknown company module action.")

    def decorate(view_func):
        @wraps(view_func)
        @login_required
        def guarded(request, *args, **kwargs):
            slug = kwargs.get("slug")
            if not slug:
                raise Http404("Company workspace not found.")

            access = get_company_access(request, slug)
            company = access.company

            if not company.is_active:
                raise Http404("Company workspace is inactive.")
            if not access.can_module(module_key, action):
                raise PermissionDenied

            registration = registry.MODULE_ROUTE_REGISTRY.get(module_key)
            if registration is None:
                raise Http404("Application is not registered.")

            module = CompanyModule.objects.filter(
                company=company,
                module_key=module_key,
                is_active=True,
            ).first()
            if module is None:
                raise Http404("Application is not enabled for this company.")

            menu = registry.module_navigation_entry(company, module)
            if menu is None or not menu["is_implemented"]:
                raise Http404("Application route is not available.")

            allowed_names = {registration.home_url_name}
            allowed_names.update(
                child.url_name for child in registration.children
            )

            resolved = getattr(request, "resolver_match", None)
            if resolved is None or resolved.view_name not in allowed_names:
                raise Http404("Application route is not registered.")

            request.workspace_company = company
            request.company_access = access

            return view_func(request, *args, **kwargs)

        return guarded

    return decorate
