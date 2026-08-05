from django.urls import path

from . import views


urlpatterns = [
    path(
        "factories/",
        views.factory_list,
        name="factory_list",
    ),
    path(
        "factories/create/",
        views.factory_create,
        name="factory_create",
    ),
    path(
        "factories/<int:pk>/edit/",
        views.factory_update,
        name="factory_update",
    ),
    path(
        "factories/<int:pk>/delete/",
        views.factory_delete,
        name="factory_delete",
    ),
]