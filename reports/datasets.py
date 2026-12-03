"""Explicit, tenant-scoped report query definitions. No raw SQL or writes."""
from dataclasses import dataclass, field
from datetime import date
from functools import reduce
from operator import or_
from django.apps import apps
from django.db.models import Q, F, Sum, Count
from django.db.models.functions import TruncMonth
from django.utils import timezone

@dataclass(frozen=True)
class Literal:
    value: str

@dataclass(frozen=True)
class Source:
    model: str
    tenant: str
    columns: tuple
    filters: dict = field(default_factory=dict)
    date_field: str = ''
    datetime_field: bool = False
    where: dict = field(default_factory=dict)
    search: tuple = ()
    relations: tuple = ()
    group: tuple = ()
    sums: dict = field(default_factory=dict)
    annotate: dict = field(default_factory=dict)
    condition: Q | None = None
    fixed_filters: dict = field(default_factory=dict)
    having: Q | None = None

    def query(self, company, values):
        qs = apps.get_model(self.model).objects.filter(**{self.tenant: company.pk}, **self.where)
        # Protect against a malformed foreign-company reference even if old rows bypassed model validation.
        for path in self.relations:
            qs = qs.filter(Q(**{path+'__company_id': company.pk}) | Q(**{path+'__isnull': True}))
        if self.condition is not None:
            qs = qs.filter(self.condition)
        if self.date_field:
            path = self.date_field + ('__date' if self.datetime_field else '')
            if values.get('from_date'):
                qs = qs.filter(**{path+'__gte': values['from_date']})
            if values.get('to_date'):
                qs = qs.filter(**{path+'__lte': values['to_date']})
        elif values.get('from_date') or values.get('to_date'):
            return None
        for key, value in values.items():
            if key in ('q', 'from_date', 'to_date') or value in ('', None):
                continue
            if key in self.fixed_filters:
                if value != self.fixed_filters[key]:
                    return None
                continue
            lookup = self.filters.get(key)
            if not lookup:
                return None
            if isinstance(lookup, tuple):
                qs = qs.filter(reduce(or_, (Q(**{x: value}) for x in lookup)))
            else:
                qs = qs.filter(**{lookup: value})
        if values.get('q'):
            if not self.search:
                return None
            qs = qs.filter(reduce(or_, (Q(**{x+'__icontains': values['q']}) for x in self.search)))
        if self.annotate:
            qs = qs.annotate(**self.annotate)
        paths = list(dict.fromkeys(c for c in self.columns if isinstance(c, str)))
        if self.group:
            qs = qs.order_by().values(*self.group).annotate(**{k: Sum(v) for k,v in self.sums.items()}, row_count=Count('pk'))
            if self.having is not None:
                qs = qs.filter(self.having)
            return qs.order_by(*self.group)
        return qs.order_by('-pk').values('pk', *paths)

@dataclass(frozen=True)
class Dataset:
    columns: tuple
    sources: tuple

    @property
    def filter_keys(self):
        keys = {'q'}
        if any(s.date_field for s in self.sources):
            keys.update(('from_date','to_date'))
        for s in self.sources:
            keys.update(s.filters)
            keys.update(s.fixed_filters)
        return keys


def lit(value): return Literal(value)
def source(model, tenant, columns, **kwargs): return Source(model, tenant, tuple(columns), **kwargs)
def ds(columns, *sources): return Dataset(tuple(columns.split('|')), tuple(sources))

A='erp_accounting.'; C='companies.'; T='erp_transactions.'
DRAFT={'status':'DRAFT'}
TRADE_KINDS=('BAG_PURCHASE','SERIAL_SALE','WAREHOUSE')
PROD_KINDS=('PROD_OLD','PROD_FORM','PROD_SERIAL','PROD_IO','PROD_MULTI','PROD_FACTORIZED')

def trade_sources(line=False, direction='', void=False, transport=False, region=False, wholesale=False):
    """Combine disjoint transaction registers, not source purchase orders or rate proposals."""
    result=[]
    for model, p, date_field, kind, mode, amount, qty, rate, unit, fixed, extra in (
        ('PurchaseSaleLine' if line else 'PurchaseSaleTransaction', 'document__' if line else '', 'transaction_date','document_type','payment_mode','line_total' if line else 'total','quantity','rate','quantity_unit',None,{}),
        ('PurchaseMonLine' if line else 'PurchaseMonTransaction','document__' if line else '', 'purchase_date',None,None,'line_total' if line else 'total_amount','quantity_mon','rate_per_mon',None,'PURCHASE',{}),
        ('TransactionLine' if line else 'TransactionDocument','document__' if line else '', 'transaction_date','direction','payment_mode','line_total' if line else 'total_amount','quantity','rate','rate_basis',None,{'kind__in':TRADE_KINDS}),
    ):
        if fixed and direction and fixed != direction: continue
        where={p+'status':'VOID' if void else 'DRAFT', **{p+k:v for k,v in extra.items()}}
        if direction and kind: where[p+kind]=direction
        if transport: where[p+'transport__isnull']=False
        if wholesale: where[p+'account__subhead__name__iexact']='Wholesale Customer'
        if model.startswith('Transaction') and line: where['role']='PRODUCT'
        f={'account':p+'account_id','subhead':p+'account__subhead_id','godown':p+'godown_id','supplier':p+'supplier_id','transport':p+'transport_id','region':p+'account__region_name__icontains','territory':p+'account__territory_reference__icontains','route':p+'account__route_reference__icontains'}
        if kind: f['direction']=p+kind

        if mode: f['mode']=p+mode
        relations=[p+x for x in ('account','account__subhead','godown','supplier','transport')]
        search=[p+'reference',p+'account__name',p+'supplier__name',p+'godown__name',p+'transport__name']
        typ=p+kind if kind else lit(fixed)
        md=p+mode if mode else lit('Not recorded')
        datepath=p+date_field
        cols=[datepath,p+'reference',typ,md,p+'account__name',p+'godown__name',p+'transport__name']
        if line:
            f.update(product='product_id',category='product__category_id')
            relations+=['product','product__category']; search+=['product_name','product_code']
            cols+=['product_code','product_name',qty,unit or lit('MON'),rate,amount]
        else: cols += [amount,p+'status']
        if void: cols += [p+'voided_at',p+'void_reason']
        if region: cols=[datepath,p+'reference',p+'account__name',p+'account__region_name',p+'account__territory_reference',amount]
        # A Mon register has a fixed purchase direction; use exact constant filtering in wrapper below.
        src=source(T+model,p+'company_id',cols,filters=f,date_field=datepath,where=where,search=tuple(search),relations=tuple(relations),fixed_filters={'direction':fixed} if fixed else {})
        result.append(src)
    return tuple(result)

HEAD='Date|Reference|Type|Mode|Account|Godown|Transport|Amount|Status'
LINE='Date|Reference|Type|Mode|Account|Godown|Transport|Product code|Product|Quantity|Recorded unit|Rate|Line amount'
CASH_COL='Date|Reference|Entry type|Direction|Account|Transfer account|Amount|Description|Status'
CASH_FILTER={'account':('account_id','transfer_account_id'),'subhead':'account__subhead_id','cash_type':'entry_type','cash_direction':'direction'}
CASH_REL=('account','account__subhead','transfer_account')
CASH_SEARCH=('reference','account__name','transfer_account__name','description')
CASH_FIELDS=('transaction_date','reference','entry_type','direction','account__name','transfer_account__name','amount','description','status')
def cash_source(void=False):
    return source(T+'CashTransaction','company_id',CASH_FIELDS+ (('voided_at','void_reason') if void else ()), filters=CASH_FILTER,date_field='transaction_date',where={'status':'VOID' if void else 'DRAFT'},search=CASH_SEARCH,relations=CASH_REL)

def cash_summary(field, label):
    identity = {'account__name':'account_id','account__subhead__name':'account__subhead_id'}.get(field)
    group = ((identity,) if identity else ()) + (field,'direction')
    return ds(label+'|Direction|Draft amount|Records',source(T+'CashTransaction','company_id',(field,'direction','total','row_count'),filters=CASH_FILTER,date_field='transaction_date',where={'status':'DRAFT','direction__in':('RECEIVE','PAYMENT')},search=CASH_SEARCH,relations=CASH_REL,group=group,sums={'total':'amount'}))

STOCK_REL=('product','product__category','product__unit','godown')
STOCK_FILTER={'product':'product_id','category':'product__category_id','godown':'godown_id','unit_project':'product__unit_project_name__icontains'}
STOCK_SEARCH=('product__name','product__code','godown__name','godown__number')
STOCK_FIELDS=('godown__name','product__code','product__name','product__category__name','product__unit__name','quantity','updated_at')
STOCK_COL='Godown|Product code|Product|Category|Unit|Posted quantity|Updated'

def stock_group(alert=False):
    # Aggregate over all warehouses, including zero-stock registered products for alerts.
    # Stock balances only; a product without a balance is not assumed to have zero stock.
    return ds('Product code|Product|Unit|Alert quantity|Posted quantity|Godown records',source(C+'StockBalance','company_id',('product__code','product__name','product__unit__name','product__alert_quantity','total','row_count'),filters={k:v for k,v in STOCK_FILTER.items() if k!='godown'},search=('product__name','product__code'),relations=STOCK_REL,group=('product_id','product__code','product__name','product__unit__name','product__alert_quantity'),sums={'total':'quantity'},condition=Q(product__alert_quantity__isnull=False) if alert else None,having=Q(total__lte=F('product__alert_quantity')) if alert else None))

ACCOUNT_REL=('subhead','subhead__main_head')
ACCOUNT_FILTER={'account':'pk','subhead':'subhead_id','region':'region_name__icontains','territory':'territory_reference__icontains','route':'route_reference__icontains','unit_project':'unit_project_name__icontains'}
ACCOUNT_SEARCH=('account_number','name','subhead__name','region_name','route_reference')
ACCOUNT_FIELDS=('account_number','name','subhead__name','balance_type','opening_balance','region_name','territory_reference','route_reference','is_active')

DATASETS={
 'opening':ds('Account no.|Account|Subhead|Opening type|Opening amount|Region|Territory|Route|Active',source(A+'AccountInformation','company_id',ACCOUNT_FIELDS,filters=ACCOUNT_FILTER,search=ACCOUNT_SEARCH,relations=ACCOUNT_REL)),
 'loans':ds('Account no.|Account|Subhead|Registered principal|Registered rate (%)|Opening type|Active',source(A+'AccountInformation','company_id',('account_number','name','subhead__name','loan_principal','interest_rate','balance_type','is_active'),filters=ACCOUNT_FILTER,search=ACCOUNT_SEARCH,relations=ACCOUNT_REL,condition=Q(loan_principal__isnull=False)|Q(interest_rate__isnull=False))),
 'cash':ds(CASH_COL,cash_source()),
 'void_cash':ds(CASH_COL+'|Voided at|Void reason',cash_source(True)),
 'cash_by_account':cash_summary('account__name','Account'),
 'cash_by_head':cash_summary('account__subhead__name','Subhead'),
 'cash_by_date':cash_summary('transaction_date','Date'),
 'trade_headers':ds(HEAD,*trade_sources()),
 'trade_lines':ds(LINE,*trade_sources(line=True)),
 'sale_headers':ds(HEAD,*trade_sources(direction='SALE')),
 'sale_lines':ds(LINE,*trade_sources(line=True,direction='SALE')),
 'purchase_headers':ds(HEAD,*trade_sources(direction='PURCHASE')),
 'purchase_lines':ds(LINE,*trade_sources(line=True,direction='PURCHASE')),
 'void_trade':ds(HEAD+'|Voided at|Void reason',*trade_sources(void=True)),
 'transport':ds(HEAD,*trade_sources(transport=True)),
 'region_sales':ds('Date|Reference|Account|Region|Territory|Draft sales amount',*trade_sources(direction='SALE',region=True)),
 'stock':ds(STOCK_COL,source(C+'StockBalance','company_id',STOCK_FIELDS,filters=STOCK_FILTER,search=STOCK_SEARCH,relations=STOCK_REL)),
 'stock_item':stock_group(),
 'stock_alert':stock_group(True),
 'movements':ds('Date|Reference|Movement type|Godown|Product code|Product|Unit|Quantity change|Recorded by',source(C+'StockMovement','company_id',('created_at','reference','kind','godown__name','product__code','product__name','product__unit__name','quantity_delta','created_by_username'),filters=STOCK_FILTER,date_field='created_at',datetime_field=True,search=STOCK_SEARCH+('reference','notes'),relations=STOCK_REL)),
 'batch':ds('Date|Reference|Batch|Godown|Product code|Product|Unit|Draft quantity|Status',source(T+'BatchLine','batch__company_id',('batch__batch_date','batch__reference','batch__batch_label','batch__godown__name','product_code','product_name','unit_name','quantity','batch__status'),filters={'product':'product_id','category':'product__category_id','godown':'batch__godown_id'},date_field='batch__batch_date',where={'batch__status':'DRAFT'},search=('batch__reference','batch__batch_label','product_name','product_code'),relations=('product','product__category','batch__godown'))),
 'production':ds('Date|Reference|Production type|Serial|Role|Unit / project|Godown|Product|Unit|Quantity|Line amount',source(T+'TransactionLine','document__company_id',('document__transaction_date','document__reference','document__kind','document__serial_number','role','document__unit_project__name','godown__name','product_name','unit_name','quantity','line_total'),filters={'product':'product_id','category':'product__category_id','godown':'godown_id','unit_project':'document__unit_project__name__icontains'},date_field='document__transaction_date',where={'document__kind__in':PROD_KINDS,'document__status':'DRAFT'},search=('document__reference','document__serial_number','product_name','product_code','description'),relations=('product','product__category','godown','document__unit_project'))),
 'orders':ds('Date|Order reference|Type|Account / supplier|Scheduled date|Godown|Amount|Status',source(T+'TransactionDocument','company_id',('transaction_date','reference','kind','account__name','scheduled_date','godown__name','total_amount','status'),filters={'account':'account_id','godown':'godown_id'},date_field='transaction_date',where={'kind__in':('SALES_ORDER','DELIVERY_ORDER'),'status':'DRAFT'},search=('reference','account__name','external_reference'),relations=('account','godown'))),
 'bags':ds('Date|Reference|Account|Product|Empty bag product|Counted bags|Previous empty bags|Returned empty bags|Due empty bags|Empty bag rate',source(T+'TransactionLine','document__company_id',('document__transaction_date','document__reference','document__account__name','product_name','empty_bag_product__name','counted_bags','previous_empty_bags','returned_empty_bags','due_empty_bags','empty_bag_rate'),filters={'account':'document__account_id','product':'product_id','category':'empty_bag_product__category_id'},date_field='document__transaction_date',where={'document__kind':'BAG_PURCHASE','document__status':'DRAFT','role':'PRODUCT'},search=('document__reference','document__account__name','product_name','empty_bag_product__name'),relations=('document__account','product','empty_bag_product','empty_bag_product__category'))),
}

# One common account activity schema across disjoint registers.
activity=[source(T+'CashTransaction','company_id',('transaction_date','reference','direction','account__name','transfer_account__name','amount','status'),filters=CASH_FILTER,date_field='transaction_date',where=DRAFT,search=CASH_SEARCH,relations=CASH_REL)]
for s in trade_sources():
    c=s.columns
    from dataclasses import replace
    activity.append(replace(s,columns=(c[0],c[1],c[2],c[4],lit(''),c[7],c[8])))
DATASETS['account_activity']=ds('Date|Reference|Type / direction|Account|Transfer account|Draft amount|Status',*activity)

# SQL aggregation is performed before pagination, never on only the visible page.
from dataclasses import replace
for key, base, labels, variant in (
    ('trade_summary',trade_sources(line=True),'Type|Product code|Product|Recorded unit|Draft quantity|Draft line amount|Lines','trade'),
    ('wholesale',trade_sources(line=True,direction='SALE',wholesale=True),'Month|Product code|Product|Recorded unit|Draft quantity|Draft line amount|Lines','monthly'),
    ('region_summary',trade_sources(direction='SALE',region=True),'Region|Territory|Draft sales amount|Documents','region'),
):
    sources=[]
    for s in base:
        c=s.columns
        if variant=='region':
            group=(c[3],c[4]); cols=group+('total','row_count'); sums={'total':c[5]}; annotations={}
        else:
            typ=c[2]; unit=c[10]; group=('product_id',)+tuple(x for x in (typ,c[7],c[8],unit) if isinstance(x,str)); annotations={}
            if variant=='monthly':
                annotations={'report_month':TruncMonth(c[0])}; group=('report_month','product_id')+tuple(x for x in (c[7],c[8],unit) if isinstance(x,str)); cols=('report_month',c[7],c[8],unit,'qty','total','row_count')
            else: cols=(typ,c[7],c[8],unit,'qty','total','row_count')
            sums={'qty':c[9],'total':c[12]}
        sources.append(replace(s,columns=cols,group=group,sums=sums,annotate=annotations))
    DATASETS[key]=ds(labels,*sources)
