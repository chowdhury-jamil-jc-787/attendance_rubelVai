from functools import wraps

from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.utils import timezone, translation

from companies.company_access import get_company_access
from companies.models import CompanyModule

from .models import MillSettings
from .setup import MODULE_KEY, is_ready
from .words import js_words, tr

LANGUAGES = ("en", "bn")
COOKIE = "mill_lang"
# Shown as tabs on top of every report / settings page: (key, page name, extra query, title)
REPORTS = (("daily", "mill_reports", "", "Daily report"), ("stock", "mill_stock_report", "", "Stock report"),
           ("production", "mill_production_report", "", "Production report"), ("dues", "mill_accounts", "", "Dues"),
           ("cash", "mill_cash_book", "", "Cash book"), ("profit", "mill_profit", "", "Profit and loss"),
           ("balance", "mill_balance", "", "Balance sheet"), ("changes", "mill_changes", "", "Changed entries"),
           ("entries", "mill_entries", "", "All entries"))
SETTINGS = (("product", "mill_masters", "?tab=product", "Products"), ("category", "mill_masters", "?tab=category", "Categories"),
            ("party", "mill_masters", "?tab=party", "Customers and suppliers"), ("godown", "mill_masters", "?tab=godown", "Godowns"),
            ("open_balance", "mill_open_balance", "", "Opening balance"), ("open_stock", "mill_open_stock", "", "Opening stock"),
            ("banks", "mill_banks", "", "Banks"), ("rules", "mill_setup", "", "Company and rules"))


def mill_is_open(company, access):
    return access.can_module(MODULE_KEY) and is_ready(company) and CompanyModule.objects.filter(
        company=company, module_key=MODULE_KEY, is_active=True).exists()


def mill_view(action="view", needs_ready=True):
    """Company member + Rice Mill enabled + role allows this action."""
    def wrap(view):
        @wraps(view)
        @login_required
        def inner(request, slug, *args, **kwargs):
            access = get_company_access(request, slug)
            company = access.company
            request.company_access = access
            request.workspace_company = company
            can_setup = access.can("modules.manage")
            enabled = CompanyModule.objects.filter(company=company, module_key=MODULE_KEY, is_active=True).exists()
            if needs_ready and not (enabled and is_ready(company)):
                if can_setup:
                    return redirect("companies:mill_setup", slug)
                raise PermissionDenied
            if needs_ready and not access.can_module(MODULE_KEY, action):
                raise PermissionDenied
            if not needs_ready and not can_setup:
                raise PermissionDenied
            request.mill = MillSettings.objects.filter(company=company).first()
            chosen = request.GET.get("lang")
            if chosen in LANGUAGES and request.method == "GET":   # the language button: remember it, then reopen the page
                query = request.GET.copy()
                query.pop("lang")
                reply = redirect(request.path + ("?" + query.urlencode() if query else ""))
                reply.set_cookie(COOKIE, chosen, max_age=365 * 24 * 3600, samesite="Lax")
                return reply
            request.mill_lang = request.COOKIES.get(COOKIE) if request.COOKIES.get(COOKIE) in LANGUAGES else "en"
            # HR keeps the project time zone; the mill screens use Bangladesh time.
            with timezone.override(ZoneInfo(getattr(settings, "MILL_TIME_ZONE", "Asia/Dhaka"))), translation.override(request.mill_lang):
                return view(request, company, *args, **kwargs)
        return inner
    return wrap


def page(request, company, template, tabs="", tab="", **context):
    can = lambda a: request.company_access.can_module(MODULE_KEY, a)
    can_setup = request.company_access.can("modules.manage")
    bar = {"reports": REPORTS, "settings": SETTINGS}.get(tabs, ()) if can("delete") and tabs != "settings" else ()   # Settings lives in the left menu
    if not can_setup:
        bar = [t for t in bar if t[0] != "rules"]
    context.setdefault("page_heading", tr(context.get("title", "Rice Mill")))
    context.setdefault("page_description", company.name)
    return render(request, template, {
        "company": company, "mill": request.mill, "can_create": can("create"), "can_edit": can("edit"),
        "can_manage": can("delete"), "can_setup": can_setup, "bar": bar, "bar_on": tab, "bar_name": tabs,
        "js_words": js_words(), **context})
