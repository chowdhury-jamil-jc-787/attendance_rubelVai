"""Explicit activation only; do not auto-enable a finance-adjacent module."""
from django.core.management.base import BaseCommand, CommandError
from companies.models import Company, CompanyModule


class Command(BaseCommand):
    help = "Register/enable T01 Transaction application for one existing company."

    def add_arguments(self, parser):
        parser.add_argument("--company", required=True, help="Exact Company.slug")

    def handle(self, *args, **options):
        company = Company.objects.filter(slug=options["company"]).first()
        if company is None:
            raise CommandError("Unknown company slug; nothing was changed.")
        if not company.is_active:
            raise CommandError("Inactive company; nothing was changed.")
        obj, created = CompanyModule.objects.get_or_create(
            company=company,
            module_key="transaction",
            defaults={
                "module_name": "Transaction",
                "description": "Company cash/transfer transaction drafts (T01). No posting.",
                "icon_name": "arrow-left-right",
                "sort_order": 70,
                "is_active": True,
            },
        )
        if not created and not obj.is_active:
            obj.is_active = True
            obj.save(update_fields=["is_active", "updated_at"])
        self.stdout.write(self.style.SUCCESS(
            f"Transaction application is enabled for {company.name} ({company.slug}). "
            "T01 is draft-only. Configure staff role permissions separately."
        ))
