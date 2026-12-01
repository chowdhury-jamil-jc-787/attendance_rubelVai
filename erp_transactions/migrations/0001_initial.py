# Created for T01 ERP Transaction Foundation, Django 6.0 compatible.
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    initial = True
    dependencies = [
        ("companies", "0008_mastercategory_interest_rate_and_more"),
        ("erp_accounting", "0003_account_photo_private_storage"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="TransactionSequence",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                ("year", models.PositiveSmallIntegerField()),
                ("kind", models.CharField(default="CASH", max_length=12)),
                ("last_number", models.PositiveBigIntegerField(default=0)),
                ("company", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="erp_transaction_sequences", to="companies.company",
                )),
            ],
            options={
                "constraints": [models.UniqueConstraint(
                    fields=("company", "year", "kind"),
                    name="erp_tx_seq_company_year_kind_uniq",
                )],
            },
        ),
        migrations.CreateModel(
            name="CashTransaction",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                ("reference", models.CharField(max_length=45)),
                ("transaction_date", models.DateField()),
                ("entry_type", models.CharField(
                    choices=[("CASH", "Cash"), ("TRANSFER", "Transfer")],
                    default="CASH", max_length=10,
                )),
                ("direction", models.CharField(
                    choices=[("PAYMENT", "Payment"), ("RECEIVE", "Receive"), ("TRANSFER", "Transfer")],
                    default="PAYMENT", max_length=10,
                )),
                ("amount", models.DecimalField(max_digits=18, decimal_places=2)),
                ("description", models.TextField(blank=True)),
                ("status", models.CharField(
                    choices=[("DRAFT", "Draft — not posted"), ("VOID", "Voided — not posted")],
                    db_index=True, default="DRAFT", max_length=8,
                )),
                ("version", models.PositiveIntegerField(default=1)),
                ("void_reason", models.CharField(blank=True, max_length=300)),
                ("voided_at", models.DateTimeField(blank=True, null=True)),
                ("created_by_username", models.CharField(max_length=150)),
                ("updated_by_username", models.CharField(max_length=150)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("account", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="cash_transactions_primary", to="erp_accounting.accountinformation",
                )),
                ("transfer_account", models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="cash_transactions_destination", to="erp_accounting.accountinformation",
                )),
                ("company", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="erp_cash_transactions", to="companies.company",
                )),
                ("created_by", models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.SET_NULL,
                    related_name="erp_cash_transactions_created", to=settings.AUTH_USER_MODEL,
                )),
                ("voided_by", models.ForeignKey(
                    blank=True, null=True,
                    on_delete=django.db.models.deletion.SET_NULL,
                    related_name="erp_cash_transactions_voided", to=settings.AUTH_USER_MODEL,
                )),
            ],
            options={
                "ordering": ("-created_at", "-id"),
                "constraints": [models.UniqueConstraint(
                    fields=("company", "reference"),
                    name="erp_tx_cash_company_ref_uniq",
                )],
                "indexes": [
                    models.Index(
                        fields=("company", "status", "-transaction_date"),
                        name="erp_tx_cash_status_date_idx",
                    ),
                    models.Index(
                        fields=("company", "-created_at"),
                        name="erp_tx_cash_created_idx",
                    ),
                ],
            },
        ),
    ]
