"""Regression tests for Product registration, Empty Bag and Unit / Mon.

Run:
    python manage.py test companies.test_master_data_optional_code

These tests use Django's isolated test database. They do not modify production
records. The related controller and model updates must be installed first.
"""
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from .models import Company, CompanyActivityEvent, CompanyModule, CompanyMembership, CompanyRole, MasterCategory, MasterProduct, MasterUnit

class OptionalProductCodeTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_superuser(username='optional-code-admin', email='optional-code@example.test', password='TestSecurePass123!')
        cls.company = Company.objects.create(name='Optional Code Mill', code='OPT-CODE-MILL')
        CompanyModule.objects.create(company=cls.company, module_key='master-data', module_name='Master Data', is_active=True)
        cls.category = MasterCategory.objects.create(company=cls.company, name='Rice')
        cls.other_category = MasterCategory.objects.create(company=cls.company, name='Legacy Byproduct')
        cls.bag_category = MasterCategory.objects.create(company=cls.company, name='Empty Bags', is_bag=True)
        cls.unit = MasterUnit.objects.create(company=cls.company, name='Bag', symbol='bag')

    def setUp(self):
        self.client.force_login(self.user)

    def endpoint(self, name, **kwargs):
        return reverse('companies:' + name, kwargs={'slug': self.company.slug, **kwargs})

    def payload(self, name, **extra):
        return {'name': name, 'category': str(self.category.pk), 'unit': str(self.unit.pk), 'units_per_bag': '25', 'units_per_mon': '40', 'is_active': 'true', **extra}

    def make_product(self, name, *, category=None, company=None, unit=None, code=None, **extra):
        """Create test products directly, honoring model-level validation."""
        return MasterProduct.objects.create(company=company or self.company, name=name, code=code or name.upper().replace(' ', '-')[:60], category=category or self.category, unit=unit or self.unit, **extra)

    def create_foreign_bag(self):
        foreign_company = Company.objects.create(name='Other Rice Mill', code='OTHER-RICE-MILL')
        foreign_category = MasterCategory.objects.create(company=foreign_company, name='Foreign Bag Category', is_bag=True)
        foreign_unit = MasterUnit.objects.create(company=foreign_company, name='Foreign Bag', symbol='fbag')
        return self.make_product('Foreign Jute Bag', company=foreign_company, category=foreign_category, unit=foreign_unit)

    def test_create_form_code_optional_and_additional_category_hidden(self):
        response = self.client.get(self.endpoint('master_data_create', kind='products'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="code"')
        self.assertContains(response, 'Leave blank to generate a unique code')
        self.assertNotContains(response, 'name="additional_category"')
        self.assertNotContains(response, 'id="rmdAdditionalCategory"')
        self.assertNotContains(response, 'name="code" maxlength="60" type="text" required')

    def test_multiple_products_can_omit_short_name(self):
        endpoint = self.endpoint('master_data_save', kind='products')
        for name in ('First Rice', 'Second Rice'):
            response = self.client.post(endpoint, self.payload(name, code=''))
            self.assertEqual(response.status_code, 200, response.content)
            self.assertTrue(response.json()['success'])
        products = list(MasterProduct.objects.filter(company=self.company).order_by('pk'))
        self.assertEqual(len(products), 2)
        self.assertNotEqual(products[0].code, products[1].code)
        for product in products:
            self.assertTrue(product.code.startswith('PRD-'))
            self.assertEqual(product.created_by_username, self.user.get_username())
            self.assertTrue(CompanyActivityEvent.objects.filter(company=self.company, entity_type='products', record_pk=product.pk, action='create', actor_username=self.user.get_username()).exists())

    def test_missing_code_key_also_generates_code(self):
        result = self.client.post(self.endpoint('master_data_save', kind='products'), self.payload('Code Omitted Entirely'))
        self.assertEqual(result.status_code, 200, result.content)
        product = MasterProduct.objects.get(company=self.company, name='Code Omitted Entirely')
        self.assertTrue(product.code.startswith('PRD-'))

    def test_edit_keeps_existing_code_and_unshown_legacy_category(self):
        create = self.client.post(self.endpoint('master_data_save', kind='products'), self.payload('Legacy Rice', code='ORIGINAL', additional_category=str(self.other_category.pk)))
        self.assertEqual(create.status_code, 200, create.content)
        product = MasterProduct.objects.get(company=self.company, code='ORIGINAL')
        self.assertEqual(product.additional_category_id, self.other_category.pk)
        update = self.client.post(self.endpoint('master_data_save', kind='products'), self.payload('Updated Rice', id=str(product.pk), code=''))
        self.assertEqual(update.status_code, 200, update.content)
        product.refresh_from_db()
        self.assertEqual(product.code, 'ORIGINAL')
        self.assertEqual(product.additional_category_id, self.other_category.pk)
        self.assertEqual(product.name, 'Updated Rice')
        self.assertEqual(product.updated_by_username, self.user.get_username())

    def test_explicit_code_still_respected(self):
        result = self.client.post(self.endpoint('master_data_save', kind='products'), self.payload('Manual Code Rice', code='MANUAL-123'))
        self.assertEqual(result.status_code, 200, result.content)
        self.assertTrue(MasterProduct.objects.filter(company=self.company, code='MANUAL-123').exists())

    def test_product_form_uses_unit_per_mon_and_has_bag_picker(self):
        response = self.client.get(self.endpoint('master_data_create', kind='products'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Unit / Mon')
        self.assertNotContains(response, 'KG / Mon')
        self.assertContains(response, 'name="units_per_mon"')
        self.assertContains(response, 'id="rmdEmptyBag"')
        self.assertContains(response, 'id="rmdBrowseBags"')
        self.assertContains(response, 'id="rmdBagPicker"')
        self.assertContains(response, 'id="rmdBagTableRows"')
        self.assertContains(response, 'id="rmdBagMobileCards"')
        self.assertContains(response, 'id="rmdBagSearch"')
        self.assertEqual(response.context['empty_bag_picker_url'], self.endpoint('master_data_list', kind='products'))

    def test_empty_bag_form_options_only_include_active_company_bags(self):
        jute = self.make_product('Jute Bag', category=self.bag_category)
        plastic = self.make_product('Plastic Bag', category=self.bag_category)
        self.make_product('Ordinary Rice')
        self.make_product('Inactive Bag', category=self.bag_category, is_active=False)
        disabled_category = MasterCategory.objects.create(company=self.company, name='Disabled Bag Type', is_bag=True, is_active=False)
        self.make_product('Bag Under Disabled Category', category=disabled_category)
        foreign = self.create_foreign_bag()
        response = self.client.get(self.endpoint('master_data_create', kind='products'))
        self.assertEqual(response.status_code, 200)
        ids = set(response.context['empty_bag_options'].values_list('pk', flat=True))
        self.assertEqual(ids, {jute.pk, plastic.pk})
        self.assertNotIn(foreign.pk, ids)

    def test_empty_bag_empty_state_has_no_false_product_choices(self):
        response = self.client.get(self.endpoint('master_data_create', kind='products'))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context['empty_bag_options'].exists())
        picker = self.client.get(self.endpoint('master_data_list', kind='products'), {'bag_only': '1', 'page': '1'})
        self.assertEqual(picker.status_code, 200)
        self.assertEqual(picker.json()['items'], [])
        self.assertEqual(picker.json()['count'], 0)
        self.assertFalse(picker.json()['has_more'])

    def test_create_product_with_valid_empty_bag_records_relationship(self):
        jute = self.make_product('Jute Bag', category=self.bag_category)
        result = self.client.post(self.endpoint('master_data_save', kind='products'), self.payload('Rice In Jute Bags', code='RICE-IN-JUTE', empty_bag_product=str(jute.pk)))
        self.assertEqual(result.status_code, 200, result.content)
        self.assertTrue(result.json()['success'])
        product = MasterProduct.objects.get(code='RICE-IN-JUTE')
        self.assertEqual(product.empty_bag_product_id, jute.pk)
        self.assertEqual(product.units_per_mon, Decimal('40'))
        self.assertEqual(product.created_by_username, self.user.get_username())
        self.assertTrue(CompanyActivityEvent.objects.filter(company=self.company, entity_type='products', record_pk=product.pk, action='create', actor_username=self.user.get_username()).exists())

    def test_cannot_assign_ineligible_empty_bag_products(self):
        normal = self.make_product('Not A Bag')
        inactive_bag = self.make_product('Inactive Jute Bag', category=self.bag_category, is_active=False)
        inactive_category = MasterCategory.objects.create(company=self.company, name='Inactive Bag Category', is_bag=True, is_active=False)
        inactive_category_bag = self.make_product('Bag With Inactive Category', category=inactive_category)
        endpoint = self.endpoint('master_data_save', kind='products')
        for chosen in (normal, inactive_bag, inactive_category_bag):
            with self.subTest(bag=chosen.name):
                result = self.client.post(endpoint, self.payload('Rejected Rice', code='REJECTED-RICE', empty_bag_product=str(chosen.pk)))
                self.assertEqual(result.status_code, 400, result.content)
                self.assertFalse(result.json()['success'])
                self.assertIn('empty_bag_product', result.json()['errors'])
        self.assertFalse(MasterProduct.objects.filter(code='REJECTED-RICE').exists())
        self.assertFalse(CompanyActivityEvent.objects.filter(company=self.company, record_label='Rejected Rice').exists())

    def test_cannot_assign_bag_from_another_company(self):
        foreign_bag = self.create_foreign_bag()
        result = self.client.post(self.endpoint('master_data_save', kind='products'), self.payload('Cross Company Attempt', code='CROSS-COMPANY', empty_bag_product=str(foreign_bag.pk)))
        self.assertEqual(result.status_code, 400, result.content)
        self.assertIn('empty_bag_product', result.json()['errors'])
        self.assertFalse(MasterProduct.objects.filter(code='CROSS-COMPANY').exists())

    def test_cannot_select_the_product_itself_as_empty_bag(self):
        rice = self.make_product('Self Reference Rice')
        result = self.client.post(self.endpoint('master_data_save', kind='products'), self.payload('Self Reference Rice', id=str(rice.pk), empty_bag_product=str(rice.pk)))
        self.assertEqual(result.status_code, 400, result.content)
        self.assertIn('empty_bag_product', result.json()['errors'])
        rice.refresh_from_db()
        self.assertIsNone(rice.empty_bag_product_id)

    def test_previous_inactive_or_reclassified_bag_still_edits(self):
        bag = self.make_product('Historic Jute Bag', category=self.bag_category)
        rice = self.make_product('Historic Rice', empty_bag_product=bag)
        bag.is_active = False
        bag.save()
        self.bag_category.is_bag = False
        self.bag_category.save()
        form = self.client.get(self.endpoint('master_data_edit', kind='products', item_id=rice.pk))
        self.assertEqual(form.status_code, 200)
        self.assertIn(bag.pk, set(form.context['empty_bag_options'].values_list('pk', flat=True)))
        update = self.client.post(self.endpoint('master_data_save', kind='products'), self.payload('Historic Rice Updated', id=str(rice.pk), code='', empty_bag_product=str(bag.pk)))
        self.assertEqual(update.status_code, 200, update.content)
        rice.refresh_from_db()
        self.assertEqual(rice.name, 'Historic Rice Updated')
        self.assertEqual(rice.empty_bag_product_id, bag.pk)
        other = self.make_product('Another Rice')
        rejected = self.client.post(self.endpoint('master_data_save', kind='products'), self.payload('Another Rice', id=str(other.pk), empty_bag_product=str(bag.pk)))
        self.assertEqual(rejected.status_code, 400, rejected.content)

    def test_existing_empty_bag_link_can_be_cleared(self):
        bag = self.make_product('Clearable Jute Bag', category=self.bag_category)
        rice = self.make_product('Rice With Empty Bag', empty_bag_product=bag)
        result = self.client.post(self.endpoint('master_data_save', kind='products'), self.payload('Rice Without Empty Bag', id=str(rice.pk), empty_bag_product=''))
        self.assertEqual(result.status_code, 200, result.content)
        rice.refresh_from_db()
        self.assertIsNone(rice.empty_bag_product_id)

    def test_bag_picker_has_20_item_pages_without_duplicates(self):
        for index in range(25):
            self.make_product(f'Bulk Jute Bag {index:02d}', category=self.bag_category)
        self.make_product('Not In Bag Picker')
        self.create_foreign_bag()
        url = self.endpoint('master_data_list', kind='products')
        first = self.client.get(url, {'bag_only': '1', 'page': '1'})
        second = self.client.get(url, {'bag_only': '1', 'page': '2'})
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        page_one = first.json()
        page_two = second.json()
        self.assertTrue(page_one['success'])
        self.assertTrue(page_one['bag_only'])
        self.assertEqual(page_one['count'], 25)
        self.assertEqual(len(page_one['items']), 20)
        self.assertTrue(page_one['has_more'])
        self.assertEqual(page_one['next_page'], 2)
        self.assertIsNone(page_one['lookups'])
        self.assertEqual(len(page_two['items']), 5)
        self.assertFalse(page_two['has_more'])
        self.assertIsNone(page_two['next_page'])
        ids = [item['id'] for item in page_one['items'] + page_two['items']]
        self.assertEqual(len(ids), 25)
        self.assertEqual(len(set(ids)), 25)
        self.assertTrue(all((item['category_label'] == 'Empty Bags' for item in page_one['items'] + page_two['items'])))

    def test_bag_picker_search_and_exclude_product(self):
        jute = self.make_product('Jute Bag One', category=self.bag_category)
        plastic = self.make_product('Plastic Bag One', category=self.bag_category)
        self.make_product('Jute Rice Item')
        url = self.endpoint('master_data_list', kind='products')
        search = self.client.get(url, {'bag_only': '1', 'q': 'Jute'})
        self.assertEqual(search.status_code, 200)
        self.assertEqual([item['id'] for item in search.json()['items']], [jute.pk])
        excluded = self.client.get(url, {'bag_only': '1', 'exclude_id': str(jute.pk), 'status': 'inactive'})
        self.assertEqual(excluded.status_code, 200)
        self.assertEqual([item['id'] for item in excluded.json()['items']], [plastic.pk])

    def test_model_validation_cannot_be_bypassed_by_direct_save(self):
        rice = self.make_product('Model Validation Rice')
        not_bag = self.make_product('Model Validation Non Bag')
        foreign = self.create_foreign_bag()
        for invalid in (not_bag, foreign, rice):
            with self.subTest(product=invalid.name):
                rice.empty_bag_product = invalid
                with self.assertRaises(ValidationError) as caught:
                    rice.full_clean()
                self.assertIn('empty_bag_product', caught.exception.message_dict)
        rice.refresh_from_db()
        self.assertIsNone(rice.empty_bag_product_id)

    def test_unit_per_mon_is_stored_independently_of_kg_weight(self):
        result = self.client.post(self.endpoint('master_data_save', kind='products'), self.payload('Custom Mon Rice', code='CUSTOM-MON', units_per_mon='37.5', kg_weight='21.250'))
        self.assertEqual(result.status_code, 200, result.content)
        product = MasterProduct.objects.get(code='CUSTOM-MON')
        self.assertEqual(product.units_per_mon, Decimal('37.500'))
        self.assertEqual(product.kg_weight, Decimal('21.250'))
        listing = self.client.get(self.endpoint('master_data_list', kind='products'), {'q': 'CUSTOM-MON'})
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.json()['items'][0]['units_per_mon'], '37.500')

    def test_default_unit_per_mon_is_40_when_not_submitted(self):
        data = self.payload('Default Mon Rice', code='DEFAULT-MON')
        data.pop('units_per_mon')
        data.pop('units_per_bag')
        result = self.client.post(self.endpoint('master_data_save', kind='products'), data)
        self.assertEqual(result.status_code, 200, result.content)
        product = MasterProduct.objects.get(code='DEFAULT-MON')
        self.assertEqual(product.units_per_mon, Decimal('40'))
        self.assertEqual(product.units_per_bag, Decimal('1'))

    def test_edit_missing_rates_preserves_existing_prices(self):
        create = self.client.post(self.endpoint('master_data_save', kind='products'), self.payload('Price Preservation Rice', code='PRICE-PRESERVE', purchase_rate='5.25', sales_rate='8.75', purchase_rate_bag='1.10', sales_rate_bag='1.80'))
        self.assertEqual(create.status_code, 200, create.content)
        rice = MasterProduct.objects.get(code='PRICE-PRESERVE')
        update = self.client.post(self.endpoint('master_data_save', kind='products'), self.payload('Updated Price Preservation Rice', id=str(rice.pk)))
        self.assertEqual(update.status_code, 200, update.content)
        rice.refresh_from_db()
        self.assertEqual(rice.purchase_rate, Decimal('5.25'))
        self.assertEqual(rice.sales_rate, Decimal('8.75'))
        self.assertEqual(rice.purchase_rate_bag, Decimal('1.10'))
        self.assertEqual(rice.sales_rate_bag, Decimal('1.80'))

    def test_dedicated_sales_rate_page_still_updates_rate(self):
        rice = self.make_product('Dedicated Rate Rice')
        result = self.client.post(self.endpoint('master_data_save', kind='sales-rates'), {'id': str(rice.pk), 'sales_rate': '15.50'})
        self.assertEqual(result.status_code, 200, result.content)
        rice.refresh_from_db()
        self.assertEqual(rice.sales_rate, Decimal('15.50'))
        self.assertTrue(CompanyActivityEvent.objects.filter(company=self.company, record_pk=rice.pk, entity_type='sales-rates', action='update', actor_username=self.user.get_username()).exists())

    def popup_payload(self, name, **extra):
        """Use the deployed Product Save URL's popup-only contract."""
        return {'bag_manage': '1', 'name': name, 'unit': str(self.unit.pk), 'is_active': 'true', **extra}

    def popup_save(self, name, **extra):
        return self.client.post(self.endpoint('master_data_save', kind='products'), self.popup_payload(name, **extra))

    def popup_delete(self, item_id, **extra):
        return self.client.post(self.endpoint('master_data_delete', kind='products', item_id=item_id), {'bag_manage': '1', **extra})

    def make_company_staff(self, name, actions):
        user = get_user_model().objects.create_user(username=name, email=f'{name}@example.test', password='TestSecurePass123!')
        role = CompanyRole.objects.create(company=self.company, name=f'{name} role', code=name, permissions=['workspace.view'], module_permissions={'master-data': list(actions)})
        CompanyMembership.objects.create(company=self.company, user=user, role=role, is_active=True)
        return user

    def test_popup_form_has_create_edit_delete_controls_and_urls(self):
        response = self.client.get(self.endpoint('master_data_create', kind='products'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="rmdBagPicker"')
        self.assertContains(response, 'id="rmdBagAdd"')
        self.assertContains(response, 'id="rmdBagEditorForm"')
        self.assertContains(response, 'id="rmdBagManageName"')
        self.assertContains(response, 'id="rmdBagManageCode"')
        self.assertContains(response, 'id="rmdBagManageUnit"')
        self.assertContains(response, 'id="rmdBagManageActive"')
        self.assertContains(response, 'id="rmdBagEditorSave"')
        self.assertContains(response, 'id="rmdBagDeleteConfirm"')
        self.assertContains(response, 'id="rmdBagFilter"')
        self.assertContains(response, 'id="rmdEmptyBag"')
        self.assertContains(response, 'No category registration is required')
        self.assertEqual(response.context['empty_bag_save_url'], self.endpoint('master_data_save', kind='products'))
        self.assertEqual(response.context['empty_bag_delete_url_template'], self.endpoint('master_data_delete', kind='products', item_id=999999999))

    def test_popup_create_automatically_classifies_bag_and_audits(self):
        result = self.popup_save('50 KG PP Bag', code='PP-50', unit=str(self.unit.pk))
        self.assertEqual(result.status_code, 200, result.content)
        self.assertTrue(result.json()['success'])
        bag = MasterProduct.objects.get(company=self.company, code='PP-50')
        self.assertEqual(bag.name, '50 KG PP Bag')
        self.assertEqual(bag.unit_id, self.unit.pk)
        self.assertTrue(bag.is_active)
        self.assertEqual(bag.category.company_id, self.company.pk)
        self.assertEqual(bag.category.name, '__RMD_INTERNAL_EMPTY_BAGS__')
        self.assertTrue(bag.category.is_bag)
        self.assertTrue(bag.category.is_active)
        self.assertEqual(bag.created_by_username, self.user.get_username())
        self.assertTrue(result.json()['item']['is_managed_empty_bag'])
        self.assertEqual(result.json()['item']['category_label'], '')
        self.assertTrue(CompanyActivityEvent.objects.filter(company=self.company, entity_type='empty-bags', record_pk=bag.pk, action='create', actor_username=self.user.get_username()).exists())

    def test_popup_created_bag_is_selectable_in_normal_product_save(self):
        result = self.popup_save('Reusable Jute Bag', code='JUTE-NEW')
        self.assertEqual(result.status_code, 200, result.content)
        bag_id = result.json()['item']['id']
        self.assertEqual(result.json()['item']['category_label'], '')
        picker = self.client.get(self.endpoint('master_data_list', kind='products'), {'bag_only': '1'})
        self.assertEqual(picker.status_code, 200)
        self.assertIn(bag_id, [x['id'] for x in picker.json()['items']])
        saved = self.client.post(self.endpoint('master_data_save', kind='products'), self.payload('Rice Packaged With New Bag', code='RICE-NEW-PACK', empty_bag_product=str(bag_id)))
        self.assertEqual(saved.status_code, 200, saved.content)
        rice = MasterProduct.objects.get(company=self.company, code='RICE-NEW-PACK')
        self.assertEqual(rice.empty_bag_product_id, bag_id)
        self.assertEqual(rice.category_id, self.category.pk)

    def test_popup_blank_code_uses_stable_generated_code_and_existing_unit(self):
        result = self.popup_save('Unnamed Code Bag', code='', unit='')
        self.assertEqual(result.status_code, 200, result.content)
        bag = MasterProduct.objects.get(company=self.company, name='Unnamed Code Bag')
        self.assertTrue(bag.code.startswith('PRD-'))
        self.assertEqual(bag.unit_id, self.unit.pk)
        self.assertEqual(bag.purchase_rate, Decimal('0'))
        self.assertEqual(bag.sales_rate, Decimal('0'))
        self.assertEqual(bag.units_per_mon, Decimal('40'))

    def test_popup_creates_piece_unit_if_company_has_no_active_unit(self):
        self.unit.is_active = False
        self.unit.save()
        result = self.popup_save('Auto Unit Bag', unit='')
        self.assertEqual(result.status_code, 200, result.content)
        bag = MasterProduct.objects.select_related('unit').get(company=self.company, name='Auto Unit Bag')
        self.assertNotEqual(bag.unit_id, self.unit.pk)
        self.assertTrue(bag.unit.is_active)
        self.assertEqual(bag.unit.symbol, 'pcs')
        self.assertEqual(bag.unit.created_by_username, self.user.get_username())
        self.assertTrue(CompanyActivityEvent.objects.filter(company=self.company, entity_type='units', record_pk=bag.unit_id, action='create').exists())

    def test_popup_validation_rejects_invalid_values_without_writes(self):
        invalid = (('', {}, 'name'), ('Valid Bag', {'code': 'X' * 61}, 'code'), ('Valid Bag', {'is_active': 'maybe'}, 'is_active'), ('Valid Bag', {'unit': 'not-a-number'}, 'unit'), ('Valid Bag', {'unit': '999999999'}, 'unit'))
        for name, extra, field in invalid:
            with self.subTest(field=field, data=extra):
                response = self.popup_save(name, **extra)
                self.assertEqual(response.status_code, 400, response.content)
                self.assertFalse(response.json()['success'])
                self.assertIn(field, response.json()['errors'])
        self.assertFalse(MasterCategory.objects.filter(company=self.company, name='__RMD_INTERNAL_EMPTY_BAGS__').exists())
        self.assertFalse(CompanyActivityEvent.objects.filter(company=self.company, entity_type='empty-bags').exists())

    def test_popup_rejects_duplicate_bag_code(self):
        existing = self.make_product('Existing Bag Code', category=self.bag_category, code='BAG-DUP')
        response = self.popup_save('Duplicated Code Bag', code=existing.code)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertTrue(response.json()['errors'])
        self.assertFalse(MasterProduct.objects.filter(company=self.company, name='Duplicated Code Bag').exists())

    def test_popup_edit_preserves_bag_rates_category_code_and_product_links(self):
        bag = self.make_product('Legacy Reusable Bag', category=self.bag_category, code='LEGACY-BAG', purchase_rate=Decimal('5.50'), sales_rate=Decimal('8.25'), units_per_bag=Decimal('25'))
        rice = self.make_product('Rice Using Legacy Bag', empty_bag_product=bag)
        response = self.popup_save('Renamed Reusable Bag', id=str(bag.pk), code='', unit='')
        self.assertEqual(response.status_code, 200, response.content)
        bag.refresh_from_db()
        rice.refresh_from_db()
        self.assertEqual(bag.name, 'Renamed Reusable Bag')
        self.assertEqual(bag.code, 'LEGACY-BAG')
        self.assertEqual(bag.category_id, self.bag_category.pk)
        self.assertEqual(bag.purchase_rate, Decimal('5.50'))
        self.assertEqual(bag.sales_rate, Decimal('8.25'))
        self.assertEqual(bag.units_per_bag, Decimal('25'))
        self.assertEqual(rice.empty_bag_product_id, bag.pk)
        self.assertTrue(CompanyActivityEvent.objects.filter(company=self.company, entity_type='empty-bags', record_pk=bag.pk, action='update').exists())

    def test_popup_can_disable_bag_but_existing_product_link_remains(self):
        bag = self.make_product('Bag To Disable', category=self.bag_category)
        rice = self.make_product('Rice With Disabled Bag', empty_bag_product=bag)
        response = self.popup_save('Bag To Disable', id=str(bag.pk), is_active='false')
        self.assertEqual(response.status_code, 200, response.content)
        bag.refresh_from_db()
        rice.refresh_from_db()
        self.assertFalse(bag.is_active)
        self.assertEqual(rice.empty_bag_product_id, bag.pk)
        active = self.client.get(self.endpoint('master_data_list', kind='products'), {'bag_only': '1'}).json()
        self.assertNotIn(bag.pk, [row['id'] for row in active['items']])
        inactive = self.client.get(self.endpoint('master_data_list', kind='products'), {'bag_only': '1', 'bag_status': 'inactive'}).json()
        self.assertIn(bag.pk, [row['id'] for row in inactive['items']])

    def test_popup_deletes_unused_bag_and_records_audit(self):
        created = self.popup_save('Disposable Bag', code='DEL-BAG')
        self.assertEqual(created.status_code, 200, created.content)
        bag_id = created.json()['item']['id']
        deleted = self.popup_delete(bag_id)
        self.assertEqual(deleted.status_code, 200, deleted.content)
        self.assertTrue(deleted.json()['success'])
        self.assertFalse(MasterProduct.objects.filter(pk=bag_id).exists())
        self.assertTrue(CompanyActivityEvent.objects.filter(company=self.company, entity_type='empty-bags', record_pk=bag_id, action='delete', actor_username=self.user.get_username()).exists())

    def test_popup_cannot_delete_bag_referenced_by_rice_product(self):
        bag = self.make_product('Protected Jute Bag', category=self.bag_category)
        rice = self.make_product('Rice With Protected Bag', empty_bag_product=bag)
        result = self.popup_delete(bag.pk)
        self.assertEqual(result.status_code, 409, result.content)
        self.assertFalse(result.json()['success'])
        self.assertIn('cannot be deleted', result.json()['message'])
        self.assertTrue(MasterProduct.objects.filter(pk=bag.pk).exists())
        rice.refresh_from_db()
        self.assertEqual(rice.empty_bag_product_id, bag.pk)
        self.assertFalse(CompanyActivityEvent.objects.filter(company=self.company, entity_type='empty-bags', record_pk=bag.pk, action='delete').exists())

    def test_popup_cannot_edit_or_delete_non_bags_or_foreign_bags(self):
        regular = self.make_product('Unrelated Rice')
        foreign = self.create_foreign_bag()
        for product in (regular, foreign):
            with self.subTest(product=product.name):
                result = self.popup_save('Should Not Be Changed', id=str(product.pk))
                self.assertEqual(result.status_code, 404, result.content)
                result = self.popup_delete(product.pk)
                self.assertEqual(result.status_code, 404, result.content)
        regular.refresh_from_db()
        foreign.refresh_from_db()
        self.assertEqual(regular.name, 'Unrelated Rice')
        self.assertEqual(foreign.name, 'Foreign Jute Bag')

    def test_managed_bags_hidden_from_normal_registers_and_suggestions(self):
        created = self.popup_save('Hidden Popup Bag', code='HIDDEN-BAG')
        self.assertEqual(created.status_code, 200, created.content)
        bag_id = created.json()['item']['id']
        for kind in ('products', 'sales-rates', 'purchase-rates'):
            with self.subTest(register=kind):
                data = self.client.get(self.endpoint('master_data_list', kind=kind), {'q': 'Hidden Popup Bag'}).json()
                self.assertNotIn(bag_id, [item['id'] for item in data['items']])
        category_data = self.client.get(self.endpoint('master_data_list', kind='categories'), {'q': '__RMD_INTERNAL_EMPTY_BAGS__'}).json()
        self.assertEqual(category_data['items'], [])
        home = self.client.get(self.endpoint('master_data_categories'))
        self.assertEqual(home.status_code, 200)
        self.assertFalse(home.context['category_options'].filter(name='__RMD_INTERNAL_EMPTY_BAGS__').exists())
        suggestions = self.client.get(self.endpoint('master_data_suggestions', kind='products'), {'q': 'Hidden Popup Bag'}).json()['suggestions']
        self.assertEqual(suggestions, [])
        bag_picker = self.client.get(self.endpoint('master_data_list', kind='products'), {'bag_only': '1', 'q': 'Hidden Popup Bag'}).json()
        self.assertEqual([row['id'] for row in bag_picker['items']], [bag_id])

    def test_normal_product_routes_cannot_modify_managed_empty_bag(self):
        created = self.popup_save('Popup Only Bag', code='POPUP-ONLY')
        self.assertEqual(created.status_code, 200, created.content)
        bag_id = created.json()['item']['id']
        get_edit = self.client.get(self.endpoint('master_data_edit', kind='products', item_id=bag_id))
        self.assertEqual(get_edit.status_code, 404)
        ordinary_save = self.client.post(self.endpoint('master_data_save', kind='products'), self.payload('Attempt To Edit', id=str(bag_id)))
        self.assertEqual(ordinary_save.status_code, 404)
        ordinary_delete = self.client.post(self.endpoint('master_data_delete', kind='products', item_id=bag_id))
        self.assertEqual(ordinary_delete.status_code, 404)
        bag = MasterProduct.objects.get(pk=bag_id)
        self.assertEqual(bag.name, 'Popup Only Bag')

    def test_internal_category_cannot_be_modified_using_category_routes(self):
        created = self.popup_save('Storage Bag')
        self.assertEqual(created.status_code, 200, created.content)
        category = MasterCategory.objects.get(company=self.company, name='__RMD_INTERNAL_EMPTY_BAGS__')
        forbidden_create = self.client.post(self.endpoint('master_data_save', kind='categories'), {'name': '__RMD_INTERNAL_EMPTY_BAGS__'})
        self.assertEqual(forbidden_create.status_code, 400)
        forbidden_edit = self.client.get(self.endpoint('master_data_edit', kind='categories', item_id=category.pk))
        self.assertEqual(forbidden_edit.status_code, 404)
        forbidden_delete = self.client.post(self.endpoint('master_data_delete', kind='categories', item_id=category.pk))
        self.assertEqual(forbidden_delete.status_code, 404)
        self.assertTrue(MasterCategory.objects.filter(pk=category.pk).exists())

    def test_bag_management_pagination_and_status_filter_independent(self):
        for idx in range(23):
            self.make_product(f'Management Bag {idx:02d}', category=self.bag_category, is_active=idx % 2 == 0)
        url = self.endpoint('master_data_list', kind='products')
        all_first = self.client.get(url, {'bag_only': '1', 'bag_status': 'all', 'page': '1'}).json()
        all_second = self.client.get(url, {'bag_only': '1', 'bag_status': 'all', 'page': '2'}).json()
        self.assertEqual(all_first['count'], 23)
        self.assertEqual(len(all_first['items']), 20)
        self.assertEqual(len(all_second['items']), 3)
        self.assertTrue(all_first['has_more'])
        self.assertFalse(all_second['has_more'])
        self.assertEqual(len({item['id'] for item in all_first['items'] + all_second['items']}), 23)
        active = self.client.get(url, {'bag_only': '1', 'bag_status': 'active'}).json()
        inactive = self.client.get(url, {'bag_only': '1', 'bag_status': 'inactive'}).json()
        self.assertEqual(active['count'], 12)
        self.assertEqual(inactive['count'], 11)
        self.assertTrue(all((x['is_active'] for x in active['items'])))
        self.assertTrue(all((not x['is_active'] for x in inactive['items'])))
        self.assertTrue(all_first['can_create_bag'])
        self.assertTrue(all_first['can_edit_bag'])
        self.assertTrue(all_first['can_delete_bag'])

    def test_view_only_company_user_cannot_manage_bags(self):
        bag = self.make_product('View Protected Bag', category=self.bag_category)
        reader = self.make_company_staff('bag-reader', ['view'])
        self.client.force_login(reader)
        form = self.client.get(self.endpoint('master_data_create', kind='products'))
        self.assertEqual(form.status_code, 403)
        picker = self.client.get(self.endpoint('master_data_list', kind='products'), {'bag_only': '1'})
        self.assertEqual(picker.status_code, 200)
        self.assertFalse(picker.json()['can_create_bag'])
        self.assertFalse(picker.json()['can_edit_bag'])
        self.assertFalse(picker.json()['can_delete_bag'])
        self.assertEqual(self.popup_save('Not Allowed').status_code, 403)
        self.assertEqual(self.popup_save('Not Allowed', id=str(bag.pk)).status_code, 403)
        self.assertEqual(self.popup_delete(bag.pk).status_code, 403)
        self.assertTrue(MasterProduct.objects.filter(pk=bag.pk).exists())
        self.assertFalse(MasterProduct.objects.filter(name='Not Allowed').exists())

    def test_create_only_company_user_cannot_edit_or_delete_bags(self):
        bag = self.make_product('Existing Controlled Bag', category=self.bag_category)
        creator = self.make_company_staff('bag-creator', ['view', 'create'])
        self.client.force_login(creator)
        picker = self.client.get(self.endpoint('master_data_list', kind='products'), {'bag_only': '1'})
        self.assertEqual(picker.status_code, 200)
        self.assertTrue(picker.json()['can_create_bag'])
        self.assertFalse(picker.json()['can_edit_bag'])
        self.assertFalse(picker.json()['can_delete_bag'])
        created = self.popup_save('Creator Owned Bag')
        self.assertEqual(created.status_code, 200, created.content)
        self.assertEqual(self.popup_save('Disallowed Rename', id=str(bag.pk)).status_code, 403)
        self.assertEqual(self.popup_delete(bag.pk).status_code, 403)
        bag.refresh_from_db()
        self.assertEqual(bag.name, 'Existing Controlled Bag')

    def test_disabled_master_data_module_blocks_bag_operations(self):
        CompanyModule.objects.filter(company=self.company, module_key='master-data').update(is_active=False)
        self.assertEqual(self.popup_save('Blocked Bag').status_code, 403)
        picker = self.client.get(self.endpoint('master_data_list', kind='products'), {'bag_only': '1'})
        self.assertEqual(picker.status_code, 403)
        self.assertFalse(MasterProduct.objects.filter(name='Blocked Bag').exists())

    def test_empty_bag_management_activity_is_isolated_from_product_activity(self):
        created = self.popup_save('History Bag')
        self.assertEqual(created.status_code, 200, created.content)
        bag_id = created.json()['item']['id']
        bag_history = self.client.get(self.endpoint('master_data_activity'), {'kind': 'empty-bags'}).json()
        regular_history = self.client.get(self.endpoint('master_data_activity'), {'kind': 'products'}).json()
        self.assertIn(bag_id, [row['record_id'] for row in bag_history['items']])
        self.assertNotIn(bag_id, [row['record_id'] for row in regular_history['items']])
        self.assertTrue(all((row['entity_type'] == 'empty-bags' for row in bag_history['items'])))
