from django.contrib import admin
from .models import Profile, Factory, Department


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'user',
        'enrollid',
        'machine_name',
        'mobile_no',
        'father_name',
        'father_mobile_no',
        'father_nid',
        'factory',
        'department',
        'designation',
        'bank_account_no',
        'nominee_name',
        'nominee_phone_no',
        'is_active',
    )

    search_fields = (
        'user__username',
        'user__first_name',
        'user__last_name',
        'enrollid',
        'machine_name',
        'mobile_no',
        'father_name',
        'father_mobile_no',
        'father_nid',
        'nid_number',
        'factory__factory_name',
        'factory__factory_no',
        'department__department_name',
        'designation',
        'bank_account_no',
        'nominee_name',
        'nominee_phone_no',
    )

    list_filter = (
        'is_active',
        'factory',
        'department',
        'shift_category',
        'gender',
        'blood_group',
    )

    readonly_fields = (
        'created_at',
        'updated_at',
    )

    fieldsets = (
        (
            'Account Information',
            {
                'fields': (
                    'user',
                    'enrollid',
                    'machine_name',
                    'is_active',
                )
            }
        ),
        (
            'Personal Information',
            {
                'fields': (
                    'father_name',
                    'father_mobile_no',
                    'father_nid',
                    'mobile_no',
                    'nid_number',
                    'gender',
                    'blood_group',
                    'birthday',
                    'address',
                )
            }
        ),
        (
            'Factory & Job Information',
            {
                'fields': (
                    'factory',
                    'department',
                    'designation',
                    'shift_category',
                    'joining_date',
                )
            }
        ),
        (
            'Bank & Nominee Information',
            {
                'fields': (
                    'bank_account_no',
                    'nominee_name',
                    'nominee_phone_no',
                )
            }
        ),
        (
            'Emergency Contact',
            {
                'fields': (
                    'emergency_contact_name',
                    'emergency_contact_no',
                )
            }
        ),
        (
            'Documents & Photos',
            {
                'fields': (
                    'profile_pic',
                    'nid_pic',
                )
            }
        ),
        (
            'System Dates',
            {
                'fields': (
                    'created_at',
                    'updated_at',
                )
            }
        ),
    )


@admin.register(Factory)
class FactoryAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'factory_name',
        'factory_no',
        'factory_status',
        'created_at',
        'updated_at',
    )

    search_fields = (
        'factory_name',
        'factory_no',
    )

    list_filter = (
        'factory_status',
        'factory_name',
        'factory_no',
    )

    list_editable = (
        'factory_status',
    )

    readonly_fields = (
        'created_at',
        'updated_at',
    )


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'department_name',
        'department_status',
        'created_at',
        'updated_at',
    )

    search_fields = (
        'department_name',
    )

    list_filter = (
        'department_status',
    )

    list_editable = (
        'department_status',
    )

    readonly_fields = (
        'created_at',
        'updated_at',
    )