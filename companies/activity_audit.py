
"""Reusable ERP activity logging, called inside the SAME transaction as a write.

Caller must authorize the request and company first. Never trust username,
entity identity or snapshots sent by the browser.
"""
from .models import CompanyActivityEvent


def record_company_activity(
    *, company, actor, module_key, entity_type, record_pk, record_label,
    action, before=None, after=None,
):
    before = dict(before or {})
    after = dict(after or {})
    changed = {
        key: {"before": before.get(key), "after": after.get(key)}
        for key in sorted(before.keys() | after.keys())
        if before.get(key) != after.get(key)
    }
    return CompanyActivityEvent.objects.create(
        company=company,
        actor=actor if actor and actor.is_authenticated else None,
        actor_username=(actor.get_username() if actor and actor.is_authenticated else "system")[:150],
        module_key=module_key,
        entity_type=entity_type,
        record_pk=record_pk,
        record_label=str(record_label)[:200],
        action=action,
        before=before,
        after=after,
        changed_fields=changed,
    )
