from django.urls import path

from .views import (
    leave_list,
    leave_create,
    leave_update,
    leave_detail,
    leave_delete,
    leave_user_search_ajax,
)

urlpatterns = [
    path('', leave_list, name='leave_list'),
    path('create/', leave_create, name='leave_create'),
    path('<int:leave_id>/detail/', leave_detail, name='leave_detail'),
    path('<int:leave_id>/edit/', leave_update, name='leave_update'),
    path('<int:leave_id>/delete/', leave_delete, name='leave_delete'),

    path('search-users/', leave_user_search_ajax, name='leave_user_search_ajax'),
]