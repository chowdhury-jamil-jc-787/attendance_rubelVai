"""Add company-scoped Accounts reference lists for account registration.

A05 adds Unit/Project, Region, Territory, and Route reference records.
Existing Main Head, Sub Head, Account Information, and Transport tables are
not changed, and no existing account data is migrated or deleted.

Generated against the current erp_accounting/models.py model definitions.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("erp_accounting", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="AccountingUnitProject",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_by_username", models.CharField(blank=True, default="", max_length=150)),
                ("updated_by_username", models.CharField(blank=True, default="", max_length=150)),
                ("is_active", models.BooleanField(db_index=True, default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("name", models.CharField(max_length=160)),
                ("code", models.CharField(blank=True, max_length=40, null=True)),
                ("description", models.CharField(blank=True, max_length=255)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="%(app_label)s_%(class)s_records", to="companies.company")),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ("name", "pk")},
        ),
        migrations.CreateModel(
            name="AccountingRegion",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_by_username", models.CharField(blank=True, default="", max_length=150)),
                ("updated_by_username", models.CharField(blank=True, default="", max_length=150)),
                ("is_active", models.BooleanField(db_index=True, default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("name", models.CharField(max_length=160)),
                ("code", models.CharField(blank=True, max_length=40, null=True)),
                ("description", models.CharField(blank=True, max_length=255)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="%(app_label)s_%(class)s_records", to="companies.company")),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ("name", "pk")},
        ),
        migrations.CreateModel(
            name="AccountingTerritory",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_by_username", models.CharField(blank=True, default="", max_length=150)),
                ("updated_by_username", models.CharField(blank=True, default="", max_length=150)),
                ("is_active", models.BooleanField(db_index=True, default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("name", models.CharField(max_length=160)),
                ("code", models.CharField(blank=True, max_length=40, null=True)),
                ("description", models.CharField(blank=True, max_length=255)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="%(app_label)s_%(class)s_records", to="companies.company")),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ("name", "pk")},
        ),
        migrations.CreateModel(
            name="AccountingRoute",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_by_username", models.CharField(blank=True, default="", max_length=150)),
                ("updated_by_username", models.CharField(blank=True, default="", max_length=150)),
                ("is_active", models.BooleanField(db_index=True, default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("name", models.CharField(max_length=160)),
                ("code", models.CharField(blank=True, max_length=40, null=True)),
                ("description", models.CharField(blank=True, max_length=255)),
                ("company", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="%(app_label)s_%(class)s_records", to="companies.company")),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={"ordering": ("name", "pk")},
        ),
        migrations.AddConstraint(
            model_name="accountingunitproject",
            constraint=models.UniqueConstraint(fields=("company", "name"), name="erp_acc_unitproj_name_uniq"),
        ),
        migrations.AddConstraint(
            model_name="accountingunitproject",
            constraint=models.UniqueConstraint(fields=("company", "code"), name="erp_acc_unitproj_code_uniq"),
        ),
        migrations.AddIndex(
            model_name="accountingunitproject",
            index=models.Index(fields=("company", "is_active", "name"), name="erp_acc_unitproj_lookup_idx"),
        ),
        migrations.AddConstraint(
            model_name="accountingregion",
            constraint=models.UniqueConstraint(fields=("company", "name"), name="erp_acc_region_name_uniq"),
        ),
        migrations.AddConstraint(
            model_name="accountingregion",
            constraint=models.UniqueConstraint(fields=("company", "code"), name="erp_acc_region_code_uniq"),
        ),
        migrations.AddIndex(
            model_name="accountingregion",
            index=models.Index(fields=("company", "is_active", "name"), name="erp_acc_region_lookup_idx"),
        ),
        migrations.AddConstraint(
            model_name="accountingterritory",
            constraint=models.UniqueConstraint(fields=("company", "name"), name="erp_acc_territory_name_uniq"),
        ),
        migrations.AddConstraint(
            model_name="accountingterritory",
            constraint=models.UniqueConstraint(fields=("company", "code"), name="erp_acc_territory_code_uniq"),
        ),
        migrations.AddIndex(
            model_name="accountingterritory",
            index=models.Index(fields=("company", "is_active", "name"), name="erp_acc_territory_lookup_idx"),
        ),
        migrations.AddConstraint(
            model_name="accountingroute",
            constraint=models.UniqueConstraint(fields=("company", "name"), name="erp_acc_route_name_uniq"),
        ),
        migrations.AddConstraint(
            model_name="accountingroute",
            constraint=models.UniqueConstraint(fields=("company", "code"), name="erp_acc_route_code_uniq"),
        ),
        migrations.AddIndex(
            model_name="accountingroute",
            index=models.Index(fields=("company", "is_active", "name"), name="erp_acc_route_lookup_idx"),
        ),
    ]
