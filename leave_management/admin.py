from django.contrib import admin
from .models import LeaveApplication, LeaveApplicationDate


class LeaveApplicationDateInline(admin.TabularInline):
    model = LeaveApplicationDate
    extra = 1
    fields = (
        'leave_date',
        'status',
        'admin_note',
        'created_at',
    )
    readonly_fields = (
        'created_at',
    )


@admin.register(LeaveApplication)
class LeaveApplicationAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'employee',
        'status',
        'total_days',
        'approved_days',
        'rejected_days',
        'pending_days',
        'date_list',
        'created_by',
        'reviewed_by',
        'reviewed_at',
        'created_at',
    )

    search_fields = (
        'employee__username',
        'employee__first_name',
        'employee__last_name',
        'reason',
        'admin_note',
    )

    list_filter = (
        'status',
        'created_at',
        'reviewed_at',
    )

    readonly_fields = (
        'created_at',
        'updated_at',
    )

    fields = (
        'employee',
        'reason',
        'status',
        'admin_note',
        'created_by',
        'reviewed_by',
        'reviewed_at',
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
        'status',
        'admin_note',
        'created_at',
    )

    search_fields = (
        'leave_application__employee__username',
        'leave_application__employee__first_name',
        'leave_application__employee__last_name',
        'admin_note',
    )

    list_filter = (
        'status',
        'leave_date',
        'created_at',
    )

    readonly_fields = (
        'created_at',
    )