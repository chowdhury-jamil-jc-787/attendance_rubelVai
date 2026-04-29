from functools import wraps
from django.http import HttpResponseForbidden
from .utils import is_admin, is_employee


def admin_required(view_func):
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        if not is_admin(request.user):
            return HttpResponseForbidden("You are not allowed to access this page.")
        return view_func(request, *args, **kwargs)
    return _wrapped_view


def employee_required(view_func):
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        if not (is_admin(request.user) or is_employee(request.user)):
            return HttpResponseForbidden("You are not allowed to access this page.")
        return view_func(request, *args, **kwargs)
    return _wrapped_view


def permission_required_custom(permission_name):
    def decorator(view_func):
        @wraps(view_func)
        def _wrapped_view(request, *args, **kwargs):
            user = request.user

            if user.is_authenticated and user.is_superuser:
                return view_func(request, *args, **kwargs)

            if user.is_authenticated and user.groups.filter(name='Super Admin').exists():
                return view_func(request, *args, **kwargs)

            if user.is_authenticated and user.has_perm(permission_name):
                return view_func(request, *args, **kwargs)

            return HttpResponseForbidden("You do not have permission to access this page.")

        return _wrapped_view
    return decorator