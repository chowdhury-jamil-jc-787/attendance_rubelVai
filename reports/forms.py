from django import forms

FILTERS = {
    'from_date': ('From date', forms.DateField, {}),
    'to_date': ('To date', forms.DateField, {}),
    'account': ('Account', forms.IntegerField, {'min_value':1}),
    'subhead': ('Account type / subhead', forms.IntegerField, {'min_value':1}),
    'category': ('Category', forms.IntegerField, {'min_value':1}),
    'product': ('Product', forms.IntegerField, {'min_value':1}),
    'godown': ('Godown', forms.IntegerField, {'min_value':1}),
    'supplier': ('Supplier', forms.IntegerField, {'min_value':1}),
    'transport': ('Transport', forms.IntegerField, {'min_value':1}),
    'region': ('Region', forms.CharField, {'max_length':120}),
    'territory': ('Territory', forms.CharField, {'max_length':80}),
    'route': ('Route', forms.CharField, {'max_length':80}),
    'unit_project': ('Unit / project', forms.CharField, {'max_length':160}),
    'direction': ('Inventory type', forms.ChoiceField, {'choices':[('', 'All'),('PURCHASE','Purchase'),('SALE','Sales')]}),
    'mode': ('Inventory mode', forms.ChoiceField, {'choices':[('', 'All'),('CASH','Cash'),('CREDIT','Credit')]}),
    'cash_type': ('Transaction type', forms.ChoiceField, {'choices':[('', 'All'),('CASH','Cash'),('TRANSFER','Transfer')]}),
    'cash_direction': ('Direction', forms.ChoiceField, {'choices':[('', 'All'),('RECEIVE','Receive'),('PAYMENT','Payment'),('TRANSFER','Transfer')]}),
    'q': ('Search records', forms.CharField, {'max_length':120}),
}
LOOKUPS = {
    'account': ('erp_accounting.AccountInformation', 'name', 'account_number'),
    'subhead': ('erp_accounting.AccountSubHead', 'name', 'code'),
    'category': ('companies.MasterCategory','name',None),
    'product': ('companies.MasterProduct','name','code'),
    'godown': ('companies.MasterGodown','name','number'),
    'supplier': ('companies.MasterSupplier','name',None),
    'transport': ('erp_accounting.TransportInformation','name','license_number'),
}

class ReportFilters(forms.Form):
    def __init__(self, dataset, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for key, (label, cls, config) in FILTERS.items():
            if key in dataset.filter_keys:
                self.fields[key] = cls(label=label, required=False, **config)
        self.allowed_keys = set(self.fields)

    def clean(self):
        cleaned=super().clean()
        if cleaned.get('from_date') and cleaned.get('to_date') and cleaned['from_date']>cleaned['to_date']:
            self.add_error('to_date','To date must be on or after from date.')
        return cleaned


def filter_schema(dataset):
    form=ReportFilters(dataset)
    fields=[]
    for key, item in form.fields.items():
        kind='lookup' if key in LOOKUPS else 'date' if isinstance(item,forms.DateField) else 'select' if isinstance(item,forms.ChoiceField) else 'text'
        fields.append({'name':key,'label':item.label,'kind':kind,'choices':list(item.choices) if kind=='select' else []})
    return fields
