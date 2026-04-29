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
)

urlpatterns = [
    path('users/', user_list, name='user_list'),
    path('users/sync/', sync_users_ajax, name='sync_users_ajax'),
    path('users/create/', user_create, name='user_create'),
    path('users/<int:user_id>/edit/', user_update, name='user_update'),
    path('users/<int:user_id>/delete/', user_delete, name='user_delete'),
    path('users/<int:user_id>/change-password/', user_change_password, name='user_change_password'),

    path('roles/', role_list, name='role_list'),
    path('roles/create/', role_create, name='role_create'),
    path('roles/<int:role_id>/edit/', role_update, name='role_update'),
    path('roles/<int:role_id>/delete/', role_delete, name='role_delete'),
]