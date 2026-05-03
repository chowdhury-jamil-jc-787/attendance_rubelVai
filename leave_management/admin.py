from django.contrib import admin
from .models import LeaveApplication, LeaveApplicationDate


class LeaveApplicationDateInline(admin.TabularInline):
    model = LeaveApplicationDate
    extra = 1


@admin.register(LeaveApplication)
class LeaveApplicationAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'employee',
        'total_days',
        'date_list',
        'created_by',
        'created_at',
    )
    search_fields = (
        'employee__username',
        'employee__first_name',
        'employee__last_name',
        'reason',
    )
    list_filter = (
        'created_at',
    )
    readonly_fields = (
        'created_at',
        'updated_at',
    )
    inlines = [
        LeaveApplicationDateInline,
    ]


@admin.register(LeaveApplicationDate)
class LeaveApplicationDateAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'leave_application',
        'leave_date',
        'created_at',
    )
    search_fields = (
        'leave_application__employee__username',
        'leave_application__employee__first_name',
        'leave_application__employee__last_name',
    )
    list_filter = (
        'leave_date',
        'created_at',
    )