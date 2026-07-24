from django.urls import path

from .views import (
    shift_assignment_create,
    shift_assignment_delete,
    shift_assignment_list,
    shift_assignment_sync_ajax,
    shift_assignment_update,
    shift_suggestion_approve,
    shift_suggestion_delete,
    shift_suggestion_list,
    shift_suggestion_reject,
    shift_suggestion_update,
)


urlpatterns = [
    path(
        "",
        shift_assignment_list,
        name="shift_assignment_list",
    ),
    path(
        "sync/",
        shift_assignment_sync_ajax,
        name="shift_assignment_sync_ajax",
    ),
    path(
        "create/",
        shift_assignment_create,
        name="shift_assignment_create",
    ),
    path(
        "<int:assignment_id>/edit/",
        shift_assignment_update,
        name="shift_assignment_update",
    ),
    path(
        "<int:assignment_id>/delete/",
        shift_assignment_delete,
        name="shift_assignment_delete",
    ),
    path(
        "suggestions/",
        shift_suggestion_list,
        name="shift_suggestion_list",
    ),
    path(
        "suggestions/<int:suggestion_id>/edit/",
        shift_suggestion_update,
        name="shift_suggestion_update",
    ),
    path(
        "suggestions/<int:suggestion_id>/approve/",
        shift_suggestion_approve,
        name="shift_suggestion_approve",
    ),
    path(
        "suggestions/<int:suggestion_id>/reject/",
        shift_suggestion_reject,
        name="shift_suggestion_reject",
    ),
    path(
        "suggestions/<int:suggestion_id>/delete/",
        shift_suggestion_delete,
        name="shift_suggestion_delete",
    ),
]