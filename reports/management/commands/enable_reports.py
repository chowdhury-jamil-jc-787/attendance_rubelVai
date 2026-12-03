from django.core.management.base import BaseCommand, CommandError
from companies.models import Company, CompanyModule


class Command(BaseCommand):
    help = 'Create the Reports module registration for one explicit company. Existing settings are preserved.'

    def add_arguments(self, parser):
        parser.add_argument('slug', help='Exact company slug')

    def handle(self, *args, **options):
        company = Company.objects.filter(slug=options['slug'], is_active=True).first()
        if not company:
            raise CommandError('Active company not found.')
        module, created = CompanyModule.objects.get_or_create(company=company, module_key='reports', defaults={
            'module_name': 'Reports', 'description': 'Read-only ERP reports', 'icon_name': 'chart-bar', 'sort_order': 90, 'is_active': True,
        })
        if not module.is_active:
            self.stdout.write(self.style.WARNING('Reports already exists but is disabled. Enable it through the company module management screen.'))
        else:
            self.stdout.write(self.style.SUCCESS('Reports module available. Assign reports:view through existing company role management.'))
