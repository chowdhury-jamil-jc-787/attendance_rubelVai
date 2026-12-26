from django.db import migrations


def fill(apps, schema_editor):
    """Names typed on earlier cash memos go into the new cash list."""
    Voucher, CashParty = apps.get_model("mill", "Voucher"), apps.get_model("mill", "CashParty")
    seen = set()
    rows = Voucher.objects.filter(mode="cash", party__isnull=True, kind__in=("purchase", "sale")).order_by("-id")
    for r in rows.values("company_id", "party_name", "contact", "address").iterator():
        name = r["party_name"].strip()
        key = (r["company_id"], name.lower(), r["contact"])
        if not name or name.lower() in ("cash", "নগদ") or key in seen:
            continue
        seen.add(key)
        CashParty.objects.create(company_id=r["company_id"], name=name, contact=r["contact"], address=r["address"])


class Migration(migrations.Migration):
    dependencies = [("mill", "0005_cash_party")]
    operations = [migrations.RunPython(fill, migrations.RunPython.noop)]
