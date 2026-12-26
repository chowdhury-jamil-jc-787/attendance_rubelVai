"""Prepare a company for the mill books: standard heads and system accounts."""
from django.db import transaction

from companies.models import Company, CompanyModule, MasterCategory, MasterUnit
from erp_accounting.models import AccountInformation, AccountMainHead, AccountSubHead

from .models import MillSettings, SystemAccount

MODULE_KEY = "rice-mill"
R = SystemAccount.Role

# code, main head, type, [(sub head, short name, Bangla name)]
CHART = [
    ("101", "Bank Deposits", "Asset", [("Current Deposits", "CD", "চলতি আমানত"), ("Savings Deposits", "SD", "সঞ্চয়ী আমানত")]),
    ("103", "Fixed Assets", "Asset", [("Permanent Asset", "PA", "স্থায়ী সম্পদ")]),
    ("104", "Lending / Borrowing", "Asset", [("Lending / Borrowing", "LB", "ধার / হাওলাত")]),
    ("105", "Customer", "Asset", [("Wholesale Customer", "WC", "পাইকারী ক্রেতা"), ("Retail Customer", "RC", "খুচরা ক্রেতা")]),
    ("110", "Cash and Stock", "Asset", [("Cash in Hand", "CSH", "নগদ"), ("Stock in Godown", "STK", "মজুদ পণ্য")]),
    ("201", "Suppliers", "Liability", [("Supplier", "SU", "সাপ্লায়ার")]),
    ("202", "Employees", "Liability", [("Regular Employee", "RE", "নিয়মিত কর্মচারী")]),
    ("203", "Capital", "Liability", [("Capital Account", "CA", "মূলধন হিসাব")]),
    ("205", "Bank Loans", "Liability", [("CC Loan", "CC", "সি সি ঋণ")]),
    ("301", "General Expense", "Expense", [("General Expense", "GE", "সাধারণ ব্যয়")]),
    ("302", "Trading Expense", "Expense", [("Trading Expense", "TX", "")]),
    ("401", "General Income", "Income", [("General Income", "GI", "সাধারণ আয়")]),
    ("402", "Trading Income", "Income", [("Trading Income", "TI", "")]),
]

SYSTEM = [
    (R.CASH, "Cash in Hand", "Cash in hand"),
    (R.STOCK, "Stock in Godown", "Stock in godown"),
    (R.SALES, "Trading Income", "Sales"),
    (R.COGS, "Trading Expense", "Cost of goods sold"),
    (R.TRANSPORT, "Trading Income", "Transport charged to customer"),
    (R.LOADING, "Trading Income", "Load / unload charged to customer"),
    (R.DISCOUNT_GIVEN, "Trading Expense", "Discount given"),
    (R.PRODUCTION_DIFF, "Trading Income", "Production profit"),
    (R.PRODUCTION_COST, "Trading Income", "Production cost added to rice"),
    (R.STOCK_DIFF, "Trading Expense", "Stock difference"),
    (R.OPENING, "Capital Account", "Opening balance"),
]


def is_ready(company):
    return SystemAccount.objects.filter(company=company).count() == len(SYSTEM)


@transaction.atomic
def prepare_company(company, user, start_date=None):
    """Safe to run again: existing heads, accounts and choices are kept."""
    Company.objects.select_for_update().get(pk=company.pk)
    who = {"created_by": user, "created_by_username": user.get_username()}
    subs = {}
    for code, name, kind, children in CHART:
        main = AccountMainHead.objects.filter(company=company, name__iexact=name).first()
        if main is None:
            free = code
            while AccountMainHead.objects.filter(company=company, code=free).exists():
                free = "M" + free
            main = AccountMainHead.objects.create(company=company, code=free, name=name, account_type=kind, **who)
        elif not main.account_type:
            main.account_type = kind
            main.save(update_fields=["account_type"])
        for sub_name, short, bangla in children:
            sub = AccountSubHead.objects.filter(company=company, main_head=main, name__iexact=sub_name).first()
            if sub is None:
                if AccountSubHead.objects.filter(company=company, short_name=short).exists():
                    short += "M"
                sub = AccountSubHead.objects.create(
                    company=company, main_head=main, name=sub_name, short_name=short, name_bn=bangla, **who)
            subs[sub_name] = sub
    for role, sub_name, name in SYSTEM:
        if not SystemAccount.objects.filter(company=company, role=role).exists():
            account = AccountInformation.objects.filter(company=company, subhead=subs[sub_name], name=name).first()
            if account is None:
                account = AccountInformation(company=company, subhead=subs[sub_name], name=name, **who)
                account.save()
            SystemAccount.objects.create(company=company, role=role, account=account)
    for name, symbol in (("Kilogram", "kg"), ("Bag", "bag")):
        MasterUnit.objects.get_or_create(company=company, name=name, defaults={"symbol": symbol})
    for name in ("Paddy", "Rice", "By product"):
        MasterCategory.objects.get_or_create(company=company, name=name)
    MasterCategory.objects.get_or_create(company=company, name="Empty bag", defaults={"is_bag": True})
    defaults = {"updated_by_username": user.get_username()}
    if start_date:
        defaults.update(business_date=start_date, books_start=start_date)
    settings_row, _ = MillSettings.objects.get_or_create(company=company, defaults=defaults)
    CompanyModule.objects.get_or_create(
        company=company, module_key=MODULE_KEY,
        defaults={"module_name": "Rice Mill", "description": "Buy, produce, sell, cash and reports",
                  "icon_name": "fas fa-seedling", "sort_order": 0},
    )
    return settings_row
