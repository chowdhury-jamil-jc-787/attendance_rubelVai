from django.urls import path

from .views import (
    company_create,
    company_detail,
    company_list,
    company_list_data,
    company_modules_data,
    company_toggle_status,
    company_update,
)


app_name = "companies"


urlpatterns = [
    path(
        "",
        company_list,
        name="list",
    ),

    path(
        "data/",
        company_list_data,
        name="data",
    ),

    path(
        "create/",
        company_create,
        name="create",
    ),

    path(
        "<slug:slug>/",
        company_detail,
        name="detail",
    ),

    path(
        "<slug:slug>/modules/data/",
        company_modules_data,
        name="modules_data",
    ),

    path(
        "<slug:slug>/edit/",
        company_update,
        name="update",
    ),

    path(
        "<slug:slug>/toggle-status/",
        company_toggle_status,
        name="toggle_status",
    ),
]