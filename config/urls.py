"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
"""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.urls import include, path

from attendance.decorators import permission_required_custom


@login_required
def dashboard_redirect(request):
    user = request.user

    if user.is_superuser:
        return redirect("admin_dashboard")

    if user.has_perm("accounts.view_admin_dashboard"):
        return redirect("admin_dashboard")

    if user.has_perm("accounts.view_hr_dashboard"):
        return redirect("hr_dashboard")

    if user.has_perm("accounts.view_manager_dashboard"):
        return redirect("manager_dashboard")

    if user.has_perm("accounts.view_employee_dashboard"):
        return redirect("employee_dashboard")

    return redirect("no_dashboard_permission")


@login_required
@permission_required_custom("accounts.view_admin_dashboard")
def admin_dashboard(request):
    return render(request, "backend/dashboard.html")


@login_required
@permission_required_custom("accounts.view_hr_dashboard")
def hr_dashboard(request):
    return render(request, "backend/hr_dashboard.html")


@login_required
@permission_required_custom("accounts.view_manager_dashboard")
def manager_dashboard(request):
    return render(request, "backend/manager_dashboard.html")


@login_required
@permission_required_custom("accounts.view_employee_dashboard")
def employee_dashboard(request):
    return render(request, "backend/employee_dashboard.html")


@login_required
def no_dashboard_permission(request):
    return render(request, "backend/no_dashboard_permission.html")


urlpatterns = [
    path("admin/", admin.site.urls),

    path(
        "",
        auth_views.LoginView.as_view(
            template_name="authentication/login.html",
            redirect_authenticated_user=True,
        ),
        name="login",
    ),

    path(
        "logout/",
        auth_views.LogoutView.as_view(
            next_page="login",
        ),
        name="logout",
    ),

    path(
        "dashboard/",
        dashboard_redirect,
        name="dashboard",
    ),
    path(
        "admin-dashboard/",
        admin_dashboard,
        name="admin_dashboard",
    ),
    path(
        "hr-dashboard/",
        hr_dashboard,
        name="hr_dashboard",
    ),
    path(
        "manager-dashboard/",
        manager_dashboard,
        name="manager_dashboard",
    ),
    path(
        "employee-dashboard/",
        employee_dashboard,
        name="employee_dashboard",
    ),
    path(
        "no-dashboard-permission/",
        no_dashboard_permission,
        name="no_dashboard_permission",
    ),

    path(
        "attendance/",
        include("attendance.urls"),
    ),
    path(
        "accounts/",
        include("accounts.urls"),
    ),
    path(
        "profiles/",
        include("profiles.urls"),
    ),
    path(
        "shifts/",
        include("shifts.urls"),
    ),
    path(
        "shift-assignments/",
        include("shift_assignment.urls"),
    ),
    path(
        "leaves/",
        include("leave_management.urls"),
    ),
    path(
        "salary-management/",
        include("salary_management.urls"),
    ),
]


if settings.DEBUG:
    urlpatterns += static(
        settings.MEDIA_URL,
        document_root=settings.MEDIA_ROOT,
    )