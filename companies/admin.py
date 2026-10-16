from django.contrib import admin

from .models import (
    Company,
    CompanyModule,
)


class CompanyModuleInline(
    admin.TabularInline
):
    model = CompanyModule

    extra = 0

    fields = (
        "module_name",
        "module_key",
        "description",
        "icon_name",
        "sort_order",
        "is_active",
    )

    ordering = (
        "sort_order",
        "module_name",
    )


@admin.register(Company)
class CompanyAdmin(
    admin.ModelAdmin
):
    list_display = (
        "name",
        "code",
        "is_active",
        "created_by",
        "created_at",
        "updated_at",
    )

    list_filter = (
        "is_active",
        "created_at",
    )

    search_fields = (
        "name",
        "code",
        "email",
        "phone",
    )

    readonly_fields = (
        "slug",
        "created_at",
        "updated_at",
    )

    ordering = (
        "name",
    )

    inlines = [
        CompanyModuleInline,
    ]


@admin.register(CompanyModule)
class CompanyModuleAdmin(
    admin.ModelAdmin
):
    list_display = (
        "module_name",
        "module_key",
        "company",
        "sort_order",
        "is_active",
    )

    list_filter = (
        "is_active",
        "company",
    )

    search_fields = (
        "module_name",
        "module_key",
        "company__name",
        "company__code",
    )

    ordering = (
        "company",
        "sort_order",
        "module_name",
    )