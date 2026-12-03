# ERP Reports — standalone Django app

This folder is designed for the ERP project in `Archive.zip` (Django 6.0.4, MySQL), with the 27 legacy report screens from `Reports(1).zip`. It does not contain a separate Django project or database. Existing project files are not modified. The app imports and queries your existing `companies`, `erp_accounting`, and `erp_transactions` models. The empty initial migration records app installation without creating duplicate tables. All report endpoints are GET-only and enforce company membership, active company, enabled Reports module, and `reports:view` permissions. Reports permission grants access to the available company-wide reporting datasets, so grant it only to appropriate roles.

## Integration (next step; not applied by this archive)

1. Extract the `reports/` directory next to `companies/` and `erp_transactions/`.
2. Add `'reports.apps.ReportsConfig'` to `config/settings.py` `INSTALLED_APPS`.
3. Add `path('<slug:slug>/reports/', include('reports.urls')),` inside `companies/urls.py` `urlpatterns`. Keep the `companies` namespace; do not add `app_name` to `reports/urls.py`. The project already includes `companies.urls` and `include`.
4. Add the following entry to the existing `MODULE_ROUTE_REGISTRY` mapping in `companies/module_registry.py` so the company navigation recognizes the module:

   ```python
   "reports": ModuleRoute(home_url_name="companies:reports"),
   ```

   Do not replace the mapping or other modules. The report library contains all three legacy report groups and their links. The app follows the same direct module guard as `erp_transactions.views._access`.
5. Run `python manage.py check`, then `python manage.py migrate`, then `python manage.py enable_reports YOUR_COMPANY_SLUG` (or create an enabled Reports application with key `reports` in the existing module manager). Explicitly assign `reports: view` in the existing company role management UI. Company admins with a wildcard grant can already view an enabled module; do not grant report permissions to every employee automatically.
6. Run `python manage.py test reports` against an isolated test database. Use `python manage.py collectstatic --noinput` for production. Open `/companies/YOUR_COMPANY_SLUG/reports/` (assuming the existing companies URL prefix is unchanged).

No migrations or database writes were run against your system. No server credentials are included. The included test suite is meant to validate actual ORM queries after integration; the build environment did not have Django installed and the package could not be fetched. Python/JS syntax and source field mappings are checked separately. Test against a copy of your real data before production.

## Data basis and intentionally blocked calculations

* **Existing stock balances and movements** are authoritative for posted quantities. Current stock uses `StockBalance`; movement registers use `StockMovement`. No historical opening/closing stock valuation, batch-level posted stock, supplier-level stock allocation, or average-cost value is fabricated. Batch report shows draft batch registrations. The stock-alert report aggregates existing balance rows by product and compares `alert_quantity`; a product without balance records is not assumed to be zero. Stock items retain recorded product units.
* **Existing account registration** is not a live accounting ledger. Balance Report default displays account opening registration values, not a running balance. Interest views display registered principal/rate and do not compute accrued interest. Payment/Receive is the stored opening type, not an inferred debit/credit convention.
* **Cash, purchase/sales, extended transaction registers, Mon purchases, production, orders, and bag documents** are drafts. The report views display stored draft values and explicitly exclude void rows except on delete-report screens (which show retained voids, not hard-deleted records). Transfer transactions are excluded from receipt/payment totals. Summaries calculate from all filtered database rows, separately by register; duplicate names are not used as identifiers for grouped accounts/products. Trade views include PurchaseSale, PurchaseMon, and BAG_PURCHASE/SERIAL_SALE/WAREHOUSE extended registers. The sources are separate; no attempt is made to reconcile duplicate business events across those registers. No inferred conversion between Bag/Mon/Kg or rates, no combining of quantities with different recorded bases. A mode filter excludes sources where payment mode is not recorded. Account/transport/supplier/etc. filters are applied only to sources that have that relationship. Region and territory come from current master records, not historical snapshots. Wholesale uses the exact legacy account subhead name `Wholesale Customer` (case-insensitive). Orders show sales and delivery drafts; report does not execute `Save & Sales` or write records.
* **Unavailable**: posted Balance Report variants, traditional account balances, Final Account, Balance Sheet, Profit Loss, Trading Account, Trial Balance, Cash Flow, Product Profit, production profit, SR reports (no SR assignment/target model), item interest and accrued loan interest. All are represented in the menu with reasons. T28 posting plans are proposals only, not a financial ledger. Actual financial reports require implemented/approved posting, balance conventions, effective-date rules, costing and reconciliation against historical outputs. SMS is not implemented because no source integration or consent workflow was supplied.
* Legacy HTML menus and screenshot layout were used to reconstruct screen names, filter concepts, and available variants. These are modern shared data views and generic Excel/PDF exports, not pixel-identical Oracle APEX pages or reproductions of each historical PDF template. Several legacy buttons intentionally lead to a prerequisite notice rather than invented numbers. Old sample records are not copied into the new database. Current stock reports intentionally do not expose a historical stock date selector; movement date filters are available. Date inputs on reports use inclusive bounds; datetime filters use the project's configured timezone. Multiple sources and summary registers are shown separately rather than presented as a combined reconciled total.

## Features

- Same backend master layout/theme as the current project.
- Three report categories, search, legacy format selector, and supported filter options.
- Async tenant-scoped account/product/godown/etc. search; responsive bordered, centered tables that switch to cards; loading skeleton, retry, empty and end states; subtle motion, reduced-motion support.
- 40-row pages with signed filter-bound cursors, client-side duplicate protection, automatic infinite scroll and manual fallback. Grouped summaries use deterministic group ordering with offset pagination; live edits during scrolling can affect group results, so rerun the report before exporting. Registers are ordered by primary key, not by date across registers.
- Excel and PDF export uses the whole applied filter result, not just visible rows, and is bounded to 10,000 Excel rows and 2,500 PDF rows. Browser print is available after all displayed rows are loaded. The same access and data validation apply to API and export routes. Formula-like text in Excel is written as literal text.
- Existing dependencies: `openpyxl` and `reportlab` are already present in the project's requirements. For non-Latin PDF content configure `REPORTS_PDF_FONT` with a suitable local TTF; complex-script shaping depends on the font/ReportLab configuration, so verify Bangla rendering or use Excel/browser print. No font files included.

## Routes (inside the existing companies namespace)

- `reports`: `/companies/<slug>/reports/`
- `reports_detail`: `/companies/<slug>/reports/<key>/?variant=default`
- `reports_data`: `/companies/<slug>/reports/<key>/data/?variant=default&cursor=...`
- `reports_lookup`: `/companies/<slug>/reports/lookup/<field>/?q=...`
- `reports_export`: `/companies/<slug>/reports/<key>/export/xlsx/` or `/pdf/`

The catalog (`catalog.py`) is the legacy report/variant registry. `datasets.py` is the explicit read-only field mapping, `services.py` handles pagination and exports, `views.py` handles access and endpoint validation. The source field mappings can be extended once financial posting and the missing legacy business rules are confirmed.
