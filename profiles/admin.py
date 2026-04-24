from django.contrib import admin
from .models import Profile


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'enrollid', 'machine_name', 'mobile_no', 'department', 'designation', 'is_active')
    search_fields = ('user__username', 'enrollid', 'machine_name', 'mobile_no', 'nid_number')