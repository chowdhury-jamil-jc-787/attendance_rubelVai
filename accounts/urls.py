from django.urls import path

from .views import (
    user_list,
    sync_users_ajax,
    user_create,
    user_update,
    user_delete,
    user_change_password,

    role_list,
    role_create,
    role_update,
    role_delete,

    user_suggestion_list,
    sync_user_suggestions_ajax,
    user_suggestion_approve,
    user_suggestion_remove,
    check_username_ajax,

    quick_create_factory_ajax,
    quick_create_department_ajax,
    quick_update_department_ajax,
    quick_delete_department_ajax,
)


urlpatterns = [
    # =========================
    # User Management
    # =========================
    path('users/', user_list, name='user_list'),
    path('users/sync/', sync_users_ajax, name='sync_users_ajax'),
    path('users/create/', user_create, name='user_create'),
    path('users/<int:user_id>/edit/', user_update, name='user_update'),
    path('users/<int:user_id>/delete/', user_delete, name='user_delete'),
    path(
        'users/<int:user_id>/change-password/',
        user_change_password,
        name='user_change_password'
    ),

    # =========================
    # User Suggestions
    # =========================
    path(
        'user-suggestions/',
        user_suggestion_list,
        name='user_suggestion_list'
    ),
    path(
        'user-suggestions/sync/',
        sync_user_suggestions_ajax,
        name='sync_user_suggestions_ajax'
    ),
    path(
        'user-suggestions/<int:suggestion_id>/approve/',
        user_suggestion_approve,
        name='user_suggestion_approve'
    ),
    path(
        'user-suggestions/<int:suggestion_id>/remove/',
        user_suggestion_remove,
        name='user_suggestion_remove'
    ),

    # =========================
    # AJAX
    # =========================
    path(
        'check-username/',
        check_username_ajax,
        name='check_username_ajax'
    ),
    path(
        'ajax/factory/create/',
        quick_create_factory_ajax,
        name='quick_create_factory_ajax'
    ),
    path(
        'ajax/department/create/',
        quick_create_department_ajax,
        name='quick_create_department_ajax'
    ),
    path(
        'ajax/department/<int:department_id>/update/',
        quick_update_department_ajax,
        name='quick_update_department_ajax'
    ),
    path(
        'ajax/department/<int:department_id>/delete/',
        quick_delete_department_ajax,
        name='quick_delete_department_ajax'
    ),

    # =========================
    # Role Management
    # =========================
    path('roles/', role_list, name='role_list'),
    path('roles/create/', role_create, name='role_create'),
    path('roles/<int:role_id>/edit/', role_update, name='role_update'),
    path('roles/<int:role_id>/delete/', role_delete, name='role_delete'),
]