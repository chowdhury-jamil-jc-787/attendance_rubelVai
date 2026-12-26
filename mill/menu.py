"""The company menu once the Rice Mill is ready: same menu as before, with the
pages the mill does not use taken out and the pages that post to the books put in."""
from django.urls import reverse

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
# Old report menu item -> the report made from the mill's books.
REPORT_PAGES = {
    "balance_report": "mill_accounts", "account_ledger": "mill_statement", "stock_report": "mill_stock_report",
    "godown_stock": "mill_stock_report", "inventory_master": "mill_entries", "production_summary": "mill_production_report",
    "product_ledger": "mill_stock", "final_account": "mill_final_account", "receive_payment": "mill_final_account",
    "balance_sheet": "mill_balance", "profit_loss": "mill_profit", "product_profit": "mill_product_profit",
    "cash_delete": "mill_changes", "inventory_delete": "mill_changes",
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
            elif name and name.startswith("companies:reports_"):
                key = name.removeprefix("companies:reports_")
                page = next((v for k, v in REPORT_PAGES.items() if key == k or key.startswith(k)), None)
                out.append({**(link(item["title"], page) if page else item), **({"group": item["group"]} if item.get("group") else {})})
            elif name not in HIDDEN:
                out.append({**item, "title": translate_to(item["title"], lang)})
        return out

    result, has_transaction = [], False
    for module in navigation:
        key = module.get("module_key")
        if key == MODULE_KEY:
            continue
        children = walk(module.get("sidebar_children") or [])
        if key == "transaction":
            has_transaction = True
        flat = [c for child in children for c in child.get("children", [child])]
        result.append({**module, "module_name": translate_to(module["module_name"], lang),
                       "sidebar_children": children, "children": flat})
    if not has_transaction:
        children = [link(*pair) for pairs in REPLACE.values() for pair in pairs]
        result.insert(0, {"id": "mill", "module_key": "mill-entry", "module_name": translate_to("Transaction", lang),
                          "is_implemented": True, "url": reverse("companies:mill_home", args=[company.slug]),
                          "home_url_name": "companies:mill_home", "children": children, "sidebar_children": children})
    return result


def info(company, access):
    """What the sidebar needs to draw Dashboard and Settings."""
    from .access import MODULE_KEY, mill_is_open
    if not mill_is_open(company, access):
        return None
    return {"manage": access.can_module(MODULE_KEY, "delete"), "setup": access.can("modules.manage")}
