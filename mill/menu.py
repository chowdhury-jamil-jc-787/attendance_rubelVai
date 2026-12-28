"""The company menu once the Rice Mill is ready: same menu as before, with the
pages the mill does not use taken out and the pages that post to the books put in."""
from django.urls import reverse

from .reports import MENU
from .words import translate_to

HIDDEN = {"companies:master_data_suppliers", "companies:accounting_unit_projects",
          "companies:transaction_posting_plans", "companies:transaction_reconciliation"}
NEW = "companies:mill_"
# Old draft screen -> the screens that really post money and stock.
REPLACE = {
    "companies:transaction_cash": (("Cash Transaction", "mill_cash"),),
    "companies:transaction_purchase_sales": (("Purchase", "mill_purchase"), ("Sales", "mill_sale"),
                                             ("Stock", "mill_stock")),
    "companies:transaction_production_form": (("Production Form", "mill_production"),),
    "companies:transaction_rate_fixing": (("Post Purchase Rate Fixing", "mill_rate_fixing"),),
    "companies:transaction_purchase_mon": (("Purchase (Mon Rate)", "mill_purchase_new"),),
    "companies:transaction_multi_input_production": (("Production Form (Multi Input)", "mill_production_new"),),
    "companies:transaction_godown_transfer": (("Godown Transfer", "mill_godown_transfer"),),
    "companies:transaction_cash_authorization": (("Cash Authorization", "mill_authorization", "cash"),),
    "companies:transaction_inventory_authorization": (("Inventory Authorization", "mill_authorization", "inventory"),),
    "companies:master_data_sales_rates": (("Sales Rate Information", "mill_rates", "sale"),),
    "companies:master_data_purchase_rates": (("Purchase Rate Information", "mill_rates", "purchase"),),
}
def shape(navigation, company, access, lang):
    from .access import MODULE_KEY, mill_is_open
    if not mill_is_open(company, access):
        return navigation

    def link(title, name, *extra):
        return {"type": "link", "title": translate_to(title, lang), "url": reverse("companies:" + name, args=[company.slug, *extra]),
                "url_name": "" if extra else "companies:" + name}   # one view, two pages: match by address

    def walk(items):
        out = []
        for item in items:
            name = item.get("url_name")
            if item.get("type") == "group":
                out.append({**item, "title": translate_to(item["title"], lang), "children": walk(item["children"])})
            elif name in REPLACE:
                out.extend(link(*pair) for pair in REPLACE[name])
            elif name not in HIDDEN:
                out.append({**item, "title": translate_to(item["title"], lang)})
        return out

    def reports_menu():
        return [{"type": "group", "title": translate_to(group, lang), "key": group.split()[0].lower(),
                 "children": [link(title, "mill_report", name) for name, title, _ in items]} for group, items in MENU]

    manage = access.can_module(MODULE_KEY, "delete")
    result, has_transaction = [], False
    for module in navigation:
        key = module.get("module_key")
        if key == MODULE_KEY:
            continue
        if key == "reports":   # only the reports the mill uses; they are for the admin
            if not manage:
                continue
            children = reports_menu()
            module = {**module, "url": reverse("companies:mill_reports", args=[company.slug]), "home_url_name": "companies:mill_reports",
                      "is_implemented": True}
        else:
            children = walk(module.get("sidebar_children") or [])
        if key == "transaction":
            has_transaction = True
        if key == "transaction" and manage:
            children = [*children, link("All entries", "mill_entries")]
        flat = [c for child in children for c in child.get("children", [child])]
        result.append({**module, "module_name": translate_to(module["module_name"], lang),
                       "sidebar_children": children, "children": flat})
    if not has_transaction:
        children = [link(*pair) for pairs in REPLACE.values() for pair in pairs]
        result.insert(0, {"id": "mill", "module_key": "mill-entry", "module_name": translate_to("Transaction", lang),
                          "is_implemented": True, "url": reverse("companies:mill_home", args=[company.slug]),
                          "home_url_name": "companies:mill_home", "children": children, "sidebar_children": children})
    if manage and not any(m.get("module_key") == "reports" for m in result):
        children = reports_menu()
        result.append({"id": "mill-reports", "module_key": "reports", "module_name": translate_to("Reports", lang), "is_implemented": True,
                       "url": reverse("companies:mill_reports", args=[company.slug]), "home_url_name": "companies:mill_reports",
                       "sidebar_children": children, "children": [c for g in children for c in g["children"]]})
    return result


def info(company, access):
    """What the sidebar needs to draw Dashboard and Settings."""
    from .access import MODULE_KEY, mill_is_open
    if not mill_is_open(company, access):
        return None
    return {"manage": access.can_module(MODULE_KEY, "delete"), "setup": access.can("modules.manage")}
