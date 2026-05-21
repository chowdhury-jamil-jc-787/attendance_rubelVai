"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect
from django.conf import settings
from django.conf.urls.static import static

from attendance.utils import is_admin
from attendance.decorators import admin_required, employee_required


@login_required
def dashboard_redirect(request):
    if is_admin(request.user):
        return redirect('admin_dashboard')
    return redirect('employee_dashboard')


@login_required
@admin_required
def admin_dashboard(request):
    return render(request, 'backend/dashboard.html')


@login_required
@employee_required
def employee_dashboard(request):
    return render(request, 'backend/employee_dashboard.html')


urlpatterns = [
    path('admin/', admin.site.urls),

    path(
        '',
        auth_views.LoginView.as_view(
            template_name='authentication/login.html',
            redirect_authenticated_user=True
        ),
        name='login'
    ),

    path('logout/', auth_views.LogoutView.as_view(), name='logout'),

    path('dashboard/', dashboard_redirect, name='dashboard'),
    path('admin-dashboard/', admin_dashboard, name='admin_dashboard'),
    path('employee-dashboard/', employee_dashboard, name='employee_dashboard'),

    path('attendance/', include('attendance.urls')),
    path('accounts/', include('accounts.urls')),
    path('shifts/', include('shifts.urls')),
    path('shift-assignments/', include('shift_assignment.urls')),
    path('leaves/', include('leave_management.urls')),
    path('salary-management/', include('salary_management.urls')),
]


if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)