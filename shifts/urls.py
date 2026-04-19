from django.urls import path
from .views import shift_list, shift_create, shift_update, shift_delete

urlpatterns = [
    path('', shift_list, name='shift_list'),
    path('create/', shift_create, name='shift_create'),
    path('<int:shift_id>/edit/', shift_update, name='shift_update'),
    path('<int:shift_id>/delete/', shift_delete, name='shift_delete'),
]