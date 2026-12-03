"""
URL configuration for config project.
"""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path


urlpatterns = [
    # =========================================================
    # DJANGO ADMIN
    # =========================================================
    path(
        "admin/",
        admin.site.urls,
    ),

    # =========================================================
    # AUTHENTICATION
    # =========================================================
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

    # =========================================================
    # SINGLE DYNAMIC DASHBOARD
    # =========================================================
    path(
        "dashboard/",
        include("dashboard.urls"),
    ),

    # =========================================================
    # ATTENDANCE
    # =========================================================
    path(
        "attendance/",
        include("attendance.urls"),
    ),

    # =========================================================
    # ACCOUNTS
    # =========================================================
    path(
        "accounts/",
        include("accounts.urls"),
    ),

    # =========================================================
    # PROFILES
    # =========================================================
    path(
        "profiles/",
        include("profiles.urls"),
    ),

    # =========================================================
    # SHIFTS
    # =========================================================
    path(
        "shifts/",
        include("shifts.urls"),
    ),

    # =========================================================
    # SHIFT ASSIGNMENTS
    # =========================================================
    path(
        "shift-assignments/",
        include("shift_assignment.urls"),
    ),

    # =========================================================
    # LEAVE MANAGEMENT
    # =========================================================
    path(
        "leaves/",
        include("leave_management.urls"),
    ),

    # =========================================================
    # SALARY MANAGEMENT
    # =========================================================
    path(
        "salary-management/",
        include("salary_management.urls"),
    ),

    # =========================================================
    # MULTI-COMPANY ERP SYSTEM
    # =========================================================
    # Includes:
    # - Company Management
    # - Master Data
    # - Accounting
    # - Purchases
    # - Inventory
    # - Transactions
    # - Reports (after companies/urls.py integration)
    # =========================================================
    path(
        "companies/",
        include("companies.urls"),
    ),
]


# =============================================================
# MEDIA FILES - DEVELOPMENT ONLY
# =============================================================

if settings.DEBUG:
    urlpatterns += static(
        settings.MEDIA_URL,
        document_root=settings.MEDIA_ROOT,
    )