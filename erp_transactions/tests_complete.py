"""T05-T28 consolidated transaction integration and regression tests.

Generate the migration first, then run with Django's isolated test database:
    python manage.py test erp_transactions.tests_complete --verbosity 2

These tests exercise draft/proposal behavior, not actual posting or physical
unit conversions. Concurrent multi-connection locking needs a separate test.
"""
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from companies.models import (
    Company, CompanyActivityEvent, CompanyMembership, CompanyModule,
    CompanyRole, MasterCategory, MasterGodown, MasterProduct, MasterUnit,
    StockBalance, StockMovement,
)
from companies.module_registry import module_navigation_entry
from erp_accounting.models import (
    AccountInformation, AccountMainHead, AccountSubHead, TransportInformation,
)
from .models import (
    CashTransaction, PurchaseMonTransaction, PurchaseMonLine,
    TransactionDocument, TransactionLine, TransactionKind, TransactionSequence,
    TransactionAuthorization, TransactionPostingPlan, TransactionPostingEntry,
    TransactionReconciliation, LabourWorkRate, TRANSACTION_SEQUENCE_KEYS,
    TRANSACTION_REFERENCE_PREFIXES, TRANSACTION_LINE_ROLES,
)
from .forms import TRANSACTION_HEADER_FIELDS, transaction_line_fields
from .views import TRANSACTION_REGISTER_SLUGS, TRANSACTION_WORKFLOWS


class CompleteTransactionTests(TestCase):
    DATE = '2026-11-29'

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        for name in ('maker', 'checker', 'editor', 'viewer', 'other', 'outsider'):
            setattr(cls, name, User.objects.create_user(username='txcomplete_' + name))
        cls.a = Company.objects.create(name='Complete Alpha Mill', code='TX-A')
        cls.b = Company.objects.create(name='Complete Beta Mill', code='TX-B')
        for company, mark, members in (
            (cls.a, 'a', [(cls.maker, True), (cls.checker, True), (cls.editor, False), (cls.viewer, None)]),
            (cls.b, 'b', [(cls.other, True)]),
        ):
            CompanyModule.objects.create(company=company, module_key='transaction',
                                         module_name='Transaction', is_active=True)
            for user, checker in members:
                permissions = ['workspace.view'] + (['roles.manage'] if checker else [])
                actions = ['view'] if checker is None else ['view', 'create', 'edit', 'delete']
                role = CompanyRole.objects.create(company=company, name=user.username,
                    code=user.username, permissions=permissions,
                    module_permissions={'transaction': actions})
                CompanyMembership.objects.create(company=company, user=user, role=role)
            head = AccountMainHead.objects.create(company=company, code='105', name='Assets', account_type='Asset')
            sub = AccountSubHead.objects.create(company=company, main_head=head, name='Parties', short_name='PP')
            account = AccountInformation.objects.create(company=company, subhead=sub, name='Party ' + mark,
                                                        opening_balance=Decimal('127.50'))
            account2 = AccountInformation.objects.create(company=company, subhead=sub, name='Other ' + mark)
            unit = MasterUnit.objects.create(company=company, name='Kilogram', symbol='kg')
            category = MasterCategory.objects.create(company=company, name='Paddy')
            masters = dict(account=account, account2=account2,
                godown=MasterGodown.objects.create(company=company, name='Store ' + mark, number='G01'),
                godown2=MasterGodown.objects.create(company=company, name='Other store ' + mark, number='G02'),
                product=MasterProduct.objects.create(company=company, category=category, unit=unit, name='Paddy ' + mark, code='P01'),
                product2=MasterProduct.objects.create(company=company, category=category, unit=unit, name='Rice ' + mark, code='P02'),
                transport=TransportInformation.objects.create(company=company, name='Truck ' + mark))
            for name, obj in masters.items():
                setattr(cls, name + '_' + mark, obj)

    def setUp(self):
        self.client.force_login(self.maker)

    def url(self, register, endpoint='', company=None, **kwargs):
        suffix = '_' + endpoint if endpoint else ''
        return reverse('companies:transaction_' + register.replace('-', '_') + suffix,
                       kwargs={'slug': (company or self.a).slug, **kwargs})

    def ok(self, response, status=200):
        self.assertEqual(response.status_code, status, response.content[:2000])
        result = response.json()
        self.assertTrue(result['success'], result)
        return result

    def reject(self, response, statuses=(400,)):
        self.assertIn(response.status_code, statuses, response.content[:2000])
        if response.status_code in (400, 409):
            self.assertFalse(response.json()['success'])

    def pack(self, header, lines=(), initial=0, prefix='lines'):
        data = dict(header)
        data.update({prefix + '-TOTAL_FORMS': str(len(lines)),
                     prefix + '-INITIAL_FORMS': str(initial),
                     prefix + '-MIN_NUM_FORMS': '0', prefix + '-MAX_NUM_FORMS': '100'})
        for index, line in enumerate(lines):
            for name, value in {'sort_order': index, **line}.items():
                data[f'{prefix}-{index}-{name}'] = '' if value is None else str(value)
        return data

    def product_line(self, mark='a', role='PRODUCT', **overrides):
        return dict(role=role, product=getattr(self, 'product_' + mark).pk,
                    quantity='2.500', rate='12.0000', rate_basis='UNIT') | overrides

    def header(self, mark='a', **overrides):
        return dict(transaction_date=self.DATE, notes='Draft only',
                    account=getattr(self, 'account_' + mark).pk,
                    godown=getattr(self, 'godown_' + mark).pk) | overrides

    def save(self, register, header, lines=(), initial=0, company=None):
        return self.client.post(self.url(register, 'save', company=company), self.pack(header, lines, initial))

    def create(self, register='purchase-bag', header=None, lines=None, company=None):
        mark = 'b' if company == self.b else 'a'
        if header is None:
            header = self.header(mark, payment_mode='CREDIT')
        if lines is None:
            lines = [self.product_line(mark, rate_basis='BAG')]
        result = self.ok(self.save(register, header, lines, company=company), 201)
        return TransactionDocument.objects.get(pk=result['item']['id'])

    def edit_bag(self, row, **overrides):
        line = row.lines.get()
        return self.save('purchase-bag', self.header(id=row.pk, version=row.version, payment_mode='CREDIT'),
                         [self.product_line(id=line.pk, rate_basis='BAG', **overrides)], initial=1)

    def cash(self, mark='a'):
        return CashTransaction.objects.create(company=getattr(self, mark), reference='CT-FIXTURE-' + mark,
            transaction_date=self.DATE, entry_type='CASH', direction='PAYMENT',
            account=getattr(self, 'account_' + mark), amount=Decimal('30.00'),
            created_by=self.maker, created_by_username=self.maker.username, updated_by_username=self.maker.username)

    def mon(self):
        row = PurchaseMonTransaction.objects.create(company=self.a, reference='PM-FIXTURE', purchase_date=self.DATE,
            account=self.account_a, godown=self.godown_a, total_amount=Decimal('30.00'),
            created_by=self.maker, created_by_username=self.maker.username, updated_by_username=self.maker.username)
        line = PurchaseMonLine.objects.create(document=row, product=self.product_a, quantity_mon=Decimal('2.500'), rate_per_mon=Decimal('12.0000'))
        return row, line

    def labour_rate(self):
        result = self.ok(self.client.post(self.url('labour-rates', 'save'),
            {'work_name': 'Loading', 'unit_name': 'Bag', 'rate': '12.0000', 'is_active': 'on'}), 201)
        return LabourWorkRate.objects.get(pk=result['item']['id'])

    def factor(self):
        return self.create('production-factor', self.header(factor_name='Paddy recipe',
            factor_basis_product=self.product_a.pk, factor_basis_quantity='1.000000', factor_basis_unit='KG'),
            [dict(role='FACTOR_INPUT', product=self.product_a.pk, rate_basis='KG', factor_quantity='1.000000'),
             dict(role='FACTOR_OUTPUT', product=self.product2_a.pk, rate_basis='KG', factor_quantity='0.600000')])

    def production(self):
        return [self.product_line(role='INPUT', rate_basis='KG'),
                self.product_line(role='OUTPUT', product=self.product2_a.pk, rate_basis='KG'),
                dict(role='COST', account=self.account_a.pk, quantity='2', rate='5')]

    def auth(self, workflow='cash-authorization', **targets):
        if not targets:
            targets = {'cash_transaction': self.cash().pk}
        result = self.ok(self.client.post(self.url(workflow, 'save'), dict(request_note='Review draft', **targets)), 201)
        return TransactionAuthorization.objects.get(pk=result['item']['id'])

    def plan(self, entries=None, target=None):
        if target is None:
            target = self.create()
        if entries is None:
            entries = [dict(kind='ACCOUNT', account=self.account_a.pk, debit='30', explanation='Debit proposal'),
                       dict(kind='ACCOUNT', account=self.account2_a.pk, credit='30', explanation='Credit proposal'),
                       dict(kind='STOCK', product=self.product_a.pk, godown=self.godown_a.pk,
                            stock_unit='kg', quantity_delta='2.500', explanation='Stock proposal')]
        result = self.ok(self.client.post(self.url('posting-plans', 'save'), self.pack(
            dict(document=target.pk, posting_date=self.DATE, rule_version='TEST-RULE-1'), entries, prefix='entries')), 201)
        return TransactionPostingPlan.objects.get(pk=result['item']['id'])

    def review(self, plan, decision='REVIEWED', version=None):
        return self.client.post(self.url('posting-plans', 'decision', item_id=plan.pk),
            {'decision': decision, 'reason': 'Test review', 'version': plan.version if version is None else version})

    def audit(self, model, row, action):
        return CompanyActivityEvent.objects.get(company_id=self.a.pk, module_key='transaction',
            entity_type=model, record_pk=row.pk, action=action)

    def test_route_registry_and_navigation(self):
        self.assertEqual(set(TRANSACTION_REGISTER_SLUGS.values()), set(TransactionKind.values))
        self.assertEqual(set(TRANSACTION_HEADER_FIELDS), set(TransactionKind.values))
        self.assertEqual(len(set(TRANSACTION_SEQUENCE_KEYS.values())), 25)
        self.assertEqual(len(set(TRANSACTION_REFERENCE_PREFIXES.values())), 25)
        self.assertTrue(all(len(key) <= 12 for key in TRANSACTION_SEQUENCE_KEYS.values()))
        module = CompanyModule.objects.get(company=self.a, module_key='transaction')
        children = module_navigation_entry(self.a, module)['children']
        names = {child['url_name'] for child in children}
        self.assertEqual(len(names), 34)
        for register in (*TRANSACTION_REGISTER_SLUGS, *TRANSACTION_WORKFLOWS):
            self.assertIn('companies:transaction_' + register.replace('-', '_'), names)

    def test_all_register_pages_schemas_and_empty_lists(self):
        for register, kind in TRANSACTION_REGISTER_SLUGS.items():
            with self.subTest(register=register):
                page = self.client.get(self.url(register))
                self.assertEqual(page.status_code, 200)
                self.assertTemplateUsed(page, 'erp_transactions/transaction_register.html')
                schema = self.ok(self.client.get(self.url(register, 'schema')))
                self.assertEqual(schema['kind'], kind)
                self.assertEqual({f['name'] for f in schema['header_fields']}, set(TRANSACTION_HEADER_FIELDS[kind]))
                self.assertEqual({r['value'] for r in schema['line_roles']}, set(TRANSACTION_LINE_ROLES[kind]))
                for role in schema['line_roles']:
                    self.assertEqual({f['name'] for f in role['fields']}, set(transaction_line_fields(kind, role['value'])))
                self.assertEqual(self.ok(self.client.get(self.url(register, 'data')))['items'], [])

    def test_all_workflow_pages_schemas_and_empty_lists(self):
        for workflow in TRANSACTION_WORKFLOWS:
            with self.subTest(workflow=workflow):
                page = self.client.get(self.url(workflow))
                self.assertEqual(page.status_code, 200)
                self.assertTemplateUsed(page, 'erp_transactions/transaction_workflow.html')
                self.assertEqual(self.ok(self.client.get(self.url(workflow, 'schema')))['workflow'], workflow)
                self.assertEqual(self.ok(self.client.get(self.url(workflow, 'data')))['items'], [])

    def test_create_every_register_and_verify_totals(self):
        stock_before = list(StockBalance.objects.order_by('pk').values())
        movements_before = StockMovement.objects.count()
        account_before = self.account_a.opening_balance
        mon, mon_line = self.mon()
        labour = self.labour_rate()
        factor = self.factor()
        sale = self.create('sales-order', self.header(), [self.product_line()])
        delivery = self.create('delivery-order', self.header(source_document=sale.pk), [self.product_line()])
        self.assertEqual(sale.total_amount, Decimal('30'))
        self.assertEqual(delivery.total_amount, Decimal('30'))
        cases = {
            'rate-fixing': (self.header(source_purchase_mon=mon.pk), [dict(role='RATE_FIX', source_mon_line=mon_line.pk, rate='10')], '-5'),
            'labour': (self.header(), [dict(role='LABOUR', labour_work=labour.pk, quantity='3', rate='12')], '36'),
            'purchase-bag': (self.header(payment_mode='CREDIT'), [self.product_line(rate_basis='BAG', bag_quantity='2.500')], '30'),
            'serial-sales': (self.header(payment_mode='CASH', serial_number='SER-1'), [self.product_line(rate_basis='MON', mon_quantity='2.500', serial_number='SER-1')], '30'),
            'warehouse': (self.header(direction='PURCHASE', payment_mode='CREDIT'), [self.product_line()], '30'),
            'godown-transfer': (self.header(destination_godown=self.godown2_a.pk), [self.product_line()], '30'),
            'transport-oil': (self.header(transport=self.transport_a.pk), [self.product_line()], '30'),
            'gate-receive': (self.header(vehicle_number='TR-1'), [], '0'),
            'gate-pass': (self.header(vehicle_number='TR-1'), [], '0'),
            'scale': (self.header(vehicle_number='TR-1', scale_ticket='SC-1', gross_weight_kg='100', tare_weight_kg='25'), [], '0'),
            'delivery-register': (self.header(vehicle_number='TR-1', source_document=delivery.pk), [self.product_line()], '30'),
            'profit-distribution': (self.header(period_from='2026-01-01', period_to=self.DATE, available_profit='100'), [dict(role='ALLOCATION', account=self.account_a.pk, allocation_amount='50')], '50'),
            'payment-schedule': (self.header(direction='ISSUE', scheduled_date=self.DATE, scheduled_amount='50'), [], '50'),
            'advanced-cheque': (self.header(direction='RECEIVE', scheduled_amount='60', cheque_number='C1', cheque_date=self.DATE, bank_name='Test Bank', cheque_type='CROSSED'), [], '60'),
            'product-rate-update': (self.header(period_from='2026-01-01', period_to=self.DATE), [dict(role='RATE_UPDATE', product=self.product_a.pk, rate_basis='UNIT', previous_rate='12', proposed_rate='15')], '0'),
            'customer-commission': (self.header(target_year='2026'), [dict(role='COMMISSION', account=self.account_a.pk, sales_amount='1000', sales_return_amount='200', commission_percent='5')], '40'),
        }
        for register in ('old-production', 'production-form', 'serial-production', 'input-output', 'multi-input-production', 'factorized-production'):
            cases[register] = (self.header(direction='BOTH', serial_number='PROD-1', milling_cost='5', production_factor=factor.pk), self.production(), '15')
        self.assertEqual(set(cases) | {'production-factor', 'sales-order', 'delivery-order'}, set(TRANSACTION_REGISTER_SLUGS))
        for register, (header, lines, total) in cases.items():
            with self.subTest(register=register):
                row = self.create(register, header, lines)
                self.assertEqual(row.total_amount, Decimal(total))
                self.assertEqual(row.kind, TRANSACTION_REGISTER_SLUGS[register])
                self.assertEqual(row.status, 'DRAFT')
                self.assertEqual(row.lines.count(), len(lines))
                self.assertEqual(row.version, 1)
                self.assertEqual(self.ok(self.client.get(self.url(register, 'detail', item_id=row.pk)))['item']['id'], row.pk)
                self.audit('transaction_document', row, 'create')
        self.assertEqual(list(StockBalance.objects.order_by('pk').values()), stock_before)
        self.assertEqual(StockMovement.objects.count(), movements_before)
        self.account_a.refresh_from_db()
        self.assertEqual(self.account_a.opening_balance, account_before)
        mon_line.refresh_from_db()
        self.assertEqual(mon_line.rate_per_mon, Decimal('12'))

    def test_bag_rounding_and_browser_values_ignored(self):
        row = self.create(header=self.header(payment_mode='CREDIT', total_amount='999', status='VOID', company=self.b.pk),
            lines=[self.product_line(rate_basis='BAG', quantity='0.005', rate='1', line_total='999', product_name='Spoofed') for _ in range(2)])
        self.assertEqual(row.total_amount, Decimal('0.02'))
        self.assertEqual(row.company_id, self.a.pk)
        self.assertEqual(row.status, 'DRAFT')
        self.assertEqual(list(row.lines.values_list('line_total', flat=True)), [Decimal('0.01')] * 2)
        self.assertTrue(all(line.product_name == self.product_a.name for line in row.lines.all()))

    def test_edit_void_and_audit(self):
        row = self.create()
        self.ok(self.edit_bag(row, quantity='4'))
        row.refresh_from_db()
        self.assertEqual((row.total_amount, row.version), (Decimal('48'), 2))
        audit = self.audit('transaction_document', row, 'update')
        self.assertEqual(Decimal(audit.before['total_amount']), Decimal('30'))
        self.assertEqual(Decimal(audit.after['total_amount']), Decimal('48'))
        self.ok(self.client.post(self.url('purchase-bag', 'void', item_id=row.pk), {'version': row.version, 'reason': 'Duplicate draft'}))
        row.refresh_from_db()
        self.assertEqual(row.status, 'VOID')
        self.assertEqual(row.lines.count(), 1)
        self.assertEqual(row.total_amount, Decimal('48'))
        self.audit('transaction_document', row, 'void')
        self.reject(self.edit_bag(row), (409,))
        self.assertEqual(Decimal(self.ok(self.client.get(self.url('purchase-bag', 'data')))['summary']['total_amount']), 0)

    def test_stale_version_and_issued_year(self):
        row = self.create()
        self.ok(self.edit_bag(row, quantity='4'))
        self.reject(self.edit_bag(row, quantity='5'), (409,))
        row.refresh_from_db()
        self.reject(self.save('purchase-bag', self.header(id=row.pk, version=row.version, transaction_date='2027-01-01', payment_mode='CREDIT'), [self.product_line(id=row.lines.get().pk, rate_basis='BAG')], initial=1))
        row.refresh_from_db()
        self.assertEqual(row.total_amount, Decimal('48'))

    def test_foreign_master_and_inactive_product(self):
        header = self.header(payment_mode='CREDIT')
        self.reject(self.save('purchase-bag', header | {'account': self.account_b.pk}, [self.product_line(rate_basis='BAG')]))
        self.reject(self.save('purchase-bag', header, [self.product_line('b', rate_basis='BAG')]))
        self.product_a.is_active = False
        self.product_a.save()
        self.reject(self.save('purchase-bag', header, [self.product_line(rate_basis='BAG')]))
        self.assertFalse(TransactionDocument.objects.exists())

    def test_cross_company_and_cross_register_detail(self):
        row = self.create()
        self.reject(self.client.get(self.url('warehouse', 'detail', item_id=row.pk)), (404,))
        self.client.force_login(self.other)
        self.reject(self.client.get(self.url('purchase-bag', 'detail', company=self.b, item_id=row.pk)), (404,))
        self.assertEqual(self.ok(self.client.get(self.url('purchase-bag', 'data', company=self.b)))['total'], 0)
        other = self.create(company=self.b)
        self.assertTrue(other.reference.endswith('-000001'))
        self.assertTrue(row.reference.endswith('-000001'))

    def test_view_only_and_module_disabled(self):
        self.client.force_login(self.viewer)
        self.ok(self.client.get(self.url('purchase-bag', 'data')))
        self.reject(self.save('purchase-bag', self.header(payment_mode='CREDIT'), [self.product_line(rate_basis='BAG')]), (403,))
        self.client.force_login(self.outsider)
        self.reject(self.client.get(self.url('purchase-bag', 'data')), (403, 404))
        self.client.force_login(self.maker)
        CompanyModule.objects.filter(company=self.a, module_key='transaction').update(is_active=False)
        self.reject(self.client.get(self.url('purchase-bag', 'data')), (403, 404))

    def test_invalid_quantities_discount_and_line_roles(self):
        header = self.header(payment_mode='CREDIT')
        for changes in ({'quantity':'0'}, {'quantity':'NaN'}, {'rate':'-1'}, {'discount_amount':'31'}, {'rate_basis':'MON'}, {'role':'ALLOCATION'}, {'quantity':'2', 'bag_quantity':'3'}):
            with self.subTest(changes=changes):
                self.reject(self.save('purchase-bag', header, [self.product_line(rate_basis='BAG') | changes]))
        self.reject(self.save('purchase-bag', header, []))
        self.assertFalse(TransactionDocument.objects.exists())

    def test_invalid_formset_ids_and_management(self):
        row = self.create()
        header = self.header(id=row.pk, version=row.version, payment_mode='CREDIT')
        line = self.product_line(id=row.lines.get().pk, rate_basis='BAG')
        for lines, initial in (([line,line],2), ([line],0), ([],0), ([line | {'id':'999999'}],1), ([line | {'DELETE':'on'}],1)):
            with self.subTest(lines=lines, initial=initial):
                self.reject(self.save('purchase-bag', header, lines, initial), (400,409))
        self.reject(self.client.post(self.url('purchase-bag','save'),header))
        row.refresh_from_db()
        self.assertEqual(row.version,1)
        self.assertEqual(row.lines.count(),1)

    def test_line_limit(self):
        self.reject(self.save('purchase-bag', self.header(payment_mode='CREDIT'), [self.product_line(rate_basis='BAG')]*101))
        self.assertFalse(TransactionDocument.objects.exists())

    def test_search_summary_not_duplicated(self):
        self.create(lines=[self.product_line(rate_basis='BAG')]*2)
        result = self.ok(self.client.get(self.url('purchase-bag','data'), {'q':self.product_a.name}))
        self.assertEqual(result['total'],1)
        self.assertEqual(Decimal(result['summary']['total_amount']),Decimal('60'))
        for filters in ({'sort':'unknown'},{'status':'UNKNOWN'},{'from':'not-date'},{'from':'2026-12-01','to':self.DATE},{'godown':'bad'}):
            self.reject(self.client.get(self.url('purchase-bag','data'),filters))

    def test_infinite_scroll_pages(self):
        # Seed directly for list-only test; transaction save is exercised elsewhere.
        for i in range(21):
            TransactionDocument.objects.create(company=self.a, kind=TransactionKind.PAYMENT, reference=f'LIST-{i}', transaction_date=self.DATE,
                account=self.account_a,direction='ISSUE',scheduled_date=self.DATE,scheduled_amount=Decimal('1'),total_amount=Decimal('1'),
                created_by_username=self.maker.username,updated_by_username=self.maker.username)
        first = self.ok(self.client.get(self.url('payment-schedule','data'),{'page':1}))
        second = self.ok(self.client.get(self.url('payment-schedule','data'),{'page':2}))
        self.assertTrue(first['has_more']); self.assertFalse(second['has_more'])
        self.assertEqual(len(first['items'])+len(second['items']),21)
        self.assertFalse({r['id'] for r in first['items']} & {r['id'] for r in second['items']})

    def test_scoped_lookup(self):
        result = self.ok(self.client.get(self.url('purchase-bag','lookup'), {'section':'line','role':'PRODUCT','field':'product'}))
        self.assertIn(self.product_a.pk,{r['id'] for r in result['items']})
        self.assertNotIn(self.product_b.pk,{r['id'] for r in result['items']})
        self.reject(self.client.get(self.url('purchase-bag','lookup'),{'field':'created_by'}))

    def test_atomic_rollback_on_audit_failure(self):
        with patch('erp_transactions.services.record_company_activity', side_effect=RuntimeError('audit unavailable')):
            with self.assertRaises(RuntimeError):
                self.save('purchase-bag', self.header(payment_mode='CREDIT'), [self.product_line(rate_basis='BAG')])
        self.assertFalse(TransactionDocument.objects.exists())
        self.assertFalse(TransactionLine.objects.exists())
        self.assertFalse(TransactionSequence.objects.filter(kind='BAG_PURCHASE').exists())

    def test_rate_fixing_snapshots_duplicates_and_staleness(self):
        source,line = self.mon()
        header = self.header(source_purchase_mon=source.pk)
        data = dict(role='RATE_FIX',source_mon_line=line.pk,rate='10')
        self.reject(self.save('rate-fixing',header,[data,data]))
        row = self.create('rate-fixing',header,[data])
        self.assertEqual((row.original_amount,row.revised_amount,row.difference_amount),(Decimal('30'),Decimal('25'),Decimal('-5')))
        self.assertEqual(row.source_version,source.version)
        self.assertEqual(row.lines.get().original_rate,Decimal('12'))
        source.version += 1
        source.save()
        self.reject(self.save('rate-fixing',header | {'id':row.pk,'version':row.version},[data | {'id':row.lines.get().pk,'rate':'11'}],initial=1),(400,409))
        row.refresh_from_db()
        self.assertEqual(row.difference_amount,Decimal('-5'))

    def test_production_requires_both_roles_and_explicit_costs(self):
        header=self.header(direction='BOTH',milling_cost='5')
        self.reject(self.save('production-form',header,[self.production()[0]]))
        row=self.create('production-form',header,self.production())
        self.assertEqual(row.total_amount,Decimal('15'))
        self.assertEqual(row.subtotal,Decimal('10'))

    def test_scale_net_and_invalid_tare(self):
        header=self.header(vehicle_number='TR-1',scale_ticket='S1',gross_weight_kg='100',tare_weight_kg='25',net_weight_kg='999')
        row=self.create('scale',header,[])
        self.assertEqual(row.net_weight_kg,Decimal('75'))
        self.reject(self.save('scale',header | {'tare_weight_kg':'101'}))
        self.reject(self.save('scale',header | {'tare_weight_kg':''}))

    def test_transfer_profit_and_commission_validation(self):
        self.reject(self.save('godown-transfer',self.header(destination_godown=self.godown_a.pk),[self.product_line()]))
        self.reject(self.save('profit-distribution',self.header(period_from='2026-01-01',period_to=self.DATE,available_profit='10'),[dict(role='ALLOCATION',account=self.account_a.pk,allocation_amount='11')]))
        self.reject(self.save('customer-commission',self.header(target_year='2026'),[dict(role='COMMISSION',account=self.account_a.pk,sales_amount='100',sales_return_amount='0',commission_percent='101')]))
        self.reject(self.save('payment-schedule',self.header(direction='ISSUE',scheduled_date=self.DATE,scheduled_amount='10'),[self.product_line()]))

    def test_labour_rate_edit_deactivate_and_duplicate(self):
        row=self.labour_rate()
        header={'work_name':row.work_name,'unit_name':row.unit_name,'rate':'15','is_active':'on'}
        self.reject(self.client.post(self.url('labour-rates','save'),header))
        stale=row.updated_at.isoformat()
        self.ok(self.client.post(self.url('labour-rates','save'),header | {'id':row.pk,'updated_at':stale}))
        row.refresh_from_db()
        self.assertEqual(row.rate,Decimal('15'))
        self.reject(self.client.post(self.url('labour-rates','deactivate',item_id=row.pk),{'updated_at':stale}),(409,))
        self.ok(self.client.post(self.url('labour-rates','deactivate',item_id=row.pk),{'updated_at':row.updated_at.isoformat()}))
        row.refresh_from_db(); self.assertFalse(row.is_active)

    def test_cash_authorization_maker_checker_and_duplicate(self):
        cash=self.cash()
        row=self.auth(cash_transaction=cash.pk)
        self.assertEqual(row.status,'PENDING')
        self.reject(self.client.post(self.url('cash-authorization','save'),{'cash_transaction':cash.pk}),(400,409))
        decision=self.url('cash-authorization','decision',item_id=row.pk)
        self.reject(self.client.post(decision,{'decision':'APPROVED'}),(403,))
        self.client.force_login(self.editor)
        self.reject(self.client.post(decision,{'decision':'APPROVED'}),(403,))
        self.client.force_login(self.checker)
        self.ok(self.client.post(decision,{'decision':'APPROVED'}))
        row.refresh_from_db(); cash.refresh_from_db()
        self.assertEqual(row.status,'APPROVED'); self.assertEqual(cash.status,'DRAFT')
        self.assertEqual(row.decided_by_id,self.checker.pk)
        self.audit('transaction_authorization',row,'approved')
        self.reject(self.client.post(decision,{'decision':'APPROVED'}),(409,))

    def test_inventory_authorization_stale_and_cancel(self):
        target=self.create()
        row=self.auth('inventory-authorization',document=target.pk)
        self.ok(self.edit_bag(target,quantity='4'))
        self.client.force_login(self.checker)
        decision=self.url('inventory-authorization','decision',item_id=row.pk)
        self.reject(self.client.post(decision,{'decision':'APPROVED'}),(409,))
        self.client.force_login(self.maker)
        self.ok(self.client.post(decision,{'decision':'CANCELLED','reason':'Source changed'}))
        row.refresh_from_db(); self.assertEqual(row.status,'CANCELLED')

    def test_authorization_wrong_kind_foreign_target_and_multiple_targets(self):
        cash=self.cash('b'); target=self.create()
        for workflow,data in [('cash-authorization',{'cash_transaction':cash.pk}),('cash-authorization',{'document':target.pk}),('inventory-authorization',{'cash_transaction':self.cash().pk}),('inventory-authorization',{'document':target.pk,'cash_transaction':cash.pk})]:
            self.reject(self.client.post(self.url(workflow,'save'),data))
        self.assertFalse(TransactionAuthorization.objects.exists())

    def test_posting_plan_review_and_no_posting(self):
        stock_before=list(StockBalance.objects.order_by('pk').values()); count=StockMovement.objects.count()
        plan=self.plan()
        self.reject(self.review(plan),(403,))
        self.client.force_login(self.checker)
        self.reject(self.review(plan,version=99),(409,))
        self.ok(self.review(plan)); plan.refresh_from_db()
        self.assertEqual((plan.status,plan.version),('REVIEWED',2))
        self.assertEqual(plan.entries.count(),3)
        self.audit('transaction_posting_plan',plan,'review')
        self.reject(self.review(plan),(409,))
        self.assertEqual(list(StockBalance.objects.order_by('pk').values()),stock_before)
        self.assertEqual(StockMovement.objects.count(),count)
        self.account_a.refresh_from_db(); self.assertEqual(self.account_a.opening_balance,Decimal('127.50'))

    def test_unbalanced_plan_and_invalid_entry(self):
        target=self.create()
        invalid=[dict(kind='ACCOUNT',account=self.account_a.pk,debit='2',credit='2',explanation='Invalid')]
        self.reject(self.client.post(self.url('posting-plans','save'),self.pack(dict(document=target.pk,posting_date=self.DATE,rule_version='TEST'),invalid,prefix='entries')))
        plan=self.plan([dict(kind='ACCOUNT',account=self.account_a.pk,debit='30',explanation='Unbalanced')],target)
        self.client.force_login(self.checker)
        self.reject(self.review(plan)); plan.refresh_from_db(); self.assertEqual(plan.status,'DRAFT')

    def test_reconciliation_derived_amounts_and_immutable_history(self):
        plan=self.plan(); entry=plan.entries.get(kind='STOCK')
        data={'plan':plan.pk,'entry':entry.pk,'basis':'QUANTITY','comparison_unit':'kg','observed_value':'2.000','evidence_reference':'WEIGH-1','expected_value':'999','difference':'999'}
        self.reject(self.client.post(self.url('reconciliation','save'),data))
        self.client.force_login(self.checker); self.ok(self.review(plan))
        result=self.ok(self.client.post(self.url('reconciliation','save'),data),201)
        row=TransactionReconciliation.objects.get(pk=result['item']['id'])
        self.assertEqual((row.expected_value,row.difference),(Decimal('2.500'),Decimal('-0.500')))
        self.reject(self.client.post(self.url('reconciliation','save'),data | {'comparison_unit':'Bag'}))
        self.reject(self.client.post(self.url('reconciliation','save'),data | {'id':row.pk}),(409,))
        row.notes='Changed evidence'
        with self.assertRaises(ValidationError): row.save()
        self.audit('transaction_reconciliation',row,'create')

    def test_http_methods_and_unknown_ids(self):
        self.assertEqual(self.client.get(self.url('purchase-bag','save')).status_code,405)
        self.assertEqual(self.client.post(self.url('purchase-bag','data')).status_code,405)
        self.reject(self.client.get(self.url('purchase-bag','detail',item_id=999999)),(404,))
        self.reject(self.client.post(self.url('purchase-bag','save'),{'id':'invalid'}))

    def test_protected_mon_source_line_is_not_deleted(self):
        source, protected = self.mon()
        retained = PurchaseMonLine.objects.create(document=source, product=self.product2_a,
            quantity_mon=Decimal('1'), rate_per_mon=Decimal('5'))
        source.total_amount = Decimal('35')
        source.save()
        self.create('rate-fixing', self.header(source_purchase_mon=source.pk),
                    [dict(role='RATE_FIX', source_mon_line=protected.pk, rate='10')])
        header = dict(id=source.pk, version=source.version, purchase_date=self.DATE,
                      account=self.account_a.pk, godown=self.godown_a.pk)
        lines = [dict(id=line.pk, product=line.product_id, quantity_mon=line.quantity_mon,
                      rate_per_mon=line.rate_per_mon) for line in (protected, retained)]
        lines[0]['DELETE'] = 'on'
        response = self.client.post(self.url('purchase-mon', 'save'), self.pack(header, lines, initial=2))
        self.reject(response, (409,))
        source.refresh_from_db()
        self.assertEqual(source.lines.count(), 2)
        self.assertEqual(source.total_amount, Decimal('35'))

    def test_production_direction_edit(self):
        row = self.create('production-form', self.header(direction='INPUT'), [self.production()[0]])
        line = row.lines.get()
        lines = [self.production()[0] | {'id': line.pk}, self.production()[1]]
        self.ok(self.save('production-form', self.header(direction='BOTH', id=row.pk, version=row.version), lines, initial=1))
        row.refresh_from_db()
        self.assertEqual(row.direction, 'BOTH')
        self.assertEqual(set(row.lines.values_list('role', flat=True)), {'INPUT', 'OUTPUT'})
        self.assertEqual(row.version, 2)

    def test_posting_plan_edit_and_stale_target(self):
        target = self.create()
        plan = self.plan(target=target)
        entries = [dict(id=entry.pk, kind=entry.kind, account=entry.account_id,
                        product=entry.product_id, godown=entry.godown_id,
                        stock_unit=entry.stock_unit, quantity_delta=entry.quantity_delta,
                        debit=entry.debit, credit=entry.credit, explanation=entry.explanation)
                   for entry in plan.entries.all()]
        payload = self.pack(dict(id=plan.pk, version=plan.version, document=target.pk,
                     posting_date=self.DATE, rule_version='TEST-RULE-2'), entries,
                     initial=len(entries), prefix='entries')
        self.ok(self.client.post(self.url('posting-plans', 'save'), payload))
        plan.refresh_from_db()
        self.assertEqual(plan.version, 2)
        self.assertEqual(plan.rule_version, 'TEST-RULE-2')
        self.ok(self.edit_bag(target, quantity='4'))
        self.client.force_login(self.checker)
        self.reject(self.review(plan), (400, 409))
        plan.refresh_from_db()
        self.assertEqual(plan.status, 'DRAFT')

    def test_reconciliation_cannot_use_entry_from_another_plan(self):
        one = self.plan()
        two = self.plan()
        self.client.force_login(self.checker)
        self.ok(self.review(one))
        self.ok(self.review(two))
        entry = two.entries.get(kind='STOCK')
        self.reject(self.client.post(self.url('reconciliation', 'save'),
                     dict(plan=one.pk, entry=entry.pk, basis='QUANTITY', comparison_unit='kg',
                          observed_value='2.500', evidence_reference='WRONG-PLAN')))
        self.assertFalse(TransactionReconciliation.objects.exists())
