"""Pagination, validation and formatting. All queries use the resolved company."""
import hashlib
import json
from datetime import datetime, date
from decimal import Decimal
from django.core import signing
from django.core.exceptions import ValidationError
from django.utils import timezone
from .datasets import Literal

PAGE_SIZE=40
MAX_EXPORT=10000
CURSOR_SALT='reports.cursor.v1'


def display(value):
    if value is None: return ''
    if isinstance(value,bool): return 'Yes' if value else 'No'
    if isinstance(value,datetime):
        if timezone.is_aware(value): value=timezone.localtime(value)
        return value.strftime('%Y-%m-%d %H:%M:%S')
    if isinstance(value,date): return value.isoformat()
    if isinstance(value,Decimal): return format(value,'f')
    return str(value)


def source_name(source):
    return {'PurchaseSaleTransaction':'Purchase / sales','PurchaseSaleLine':'Purchase / sales','PurchaseMonTransaction':'Purchase (Mon)','PurchaseMonLine':'Purchase (Mon)','TransactionDocument':'Extended transaction','TransactionLine':'Extended transaction','CashTransaction':'Cash'}.get(source.model.split('.')[-1],source.model.split('.')[-1])


def columns(dataset):
    return (['Register'] if len(dataset.sources)>1 else [])+list(dataset.columns)


def make_row(dataset, source, row):
    cells=[x.value if isinstance(x,Literal) else row.get(x) for x in source.columns]
    return ([source_name(source)] if len(dataset.sources)>1 else [])+cells


def filter_fingerprint(company, report, variant, values):
    payload=json.dumps([company.pk,report,variant,values],sort_keys=True,default=str,separators=(',',':'))
    return hashlib.sha256(payload.encode()).hexdigest()


def page(dataset, company, values, report, variant, token=''):
    fingerprint=filter_fingerprint(company,report,variant,values)
    start, position=0,0
    if token:
        try:
            state=signing.loads(token,salt=CURSOR_SALT,max_age=3600)
            if state['fingerprint']!=fingerprint: raise ValueError
            start,position=int(state['source']),int(state['position'])
            if not 0<=start<len(dataset.sources) or position<0: raise ValueError
        except (signing.BadSignature,KeyError,ValueError,TypeError):
            raise ValidationError('Report cursor expired or filters changed. Reload the report.')
    result=[]; next_state=None
    # Raw records use a descending primary-key cursor; grouped records use a
    # deterministic group ordering and offset (live data can change between pages).
    for index in range(start,len(dataset.sources)):
        src=dataset.sources[index]; qs=src.query(company,values)
        if qs is None:
            position=0; continue
        remaining=PAGE_SIZE-len(result)
        if src.group:
            batch=list(qs[position:position+remaining+1])
        else:
            if position: qs=qs.filter(pk__lt=position)
            batch=list(qs[:remaining+1])
        if remaining==0:
            if batch: next_state=(index,position); break
            position=0; continue
        selected=batch[:remaining]
        for offset,row in enumerate(selected):
            key=(f'{index}:group:'+json.dumps([row.get(x) for x in src.group],default=str,ensure_ascii=False)) if src.group else f'{index}:{row["pk"]}'
            result.append({'id':key,'cells':[display(x) for x in make_row(dataset,src,row)]})
        if len(batch)>remaining:
            next_state=(index, position+len(selected) if src.group else selected[-1]['pk']); break
        position=0
    cursor=signing.dumps({'fingerprint':fingerprint,'source':next_state[0],'position':next_state[1]},salt=CURSOR_SALT,compress=True) if next_state else None
    return {'columns':columns(dataset),'rows':result,'next_cursor':cursor,'has_more':bool(cursor)}


def export_rows(dataset, company, values):
    # All matching records, not just the loaded browser page; explicit safety limit.
    rows=[]
    for source in dataset.sources:
        qs=source.query(company,values)
        if qs is None: continue
        remaining=MAX_EXPORT-len(rows)
        batch=list(qs[:remaining+1])
        if len(batch)>remaining:
            raise ValidationError(f'Export exceeds {MAX_EXPORT:,} rows. Narrow your filters and try again.')
        rows.extend(make_row(dataset,source,row) for row in batch)
    return rows
