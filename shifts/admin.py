from django.contrib import admin
from .models import Shift


@admin.register(Shift)
class ShiftAdmin(admin.ModelAdmin):
    list_display = (
        'name',
        'category',
        'login_start',
        'login_end',
        'logout_start',
        'logout_end',
        'duration_hours',
        'crosses_midnight',
        'is_active',
    )
    search_fields = ('name',)
    list_filter = ('category', 'crosses_midnight', 'is_active')