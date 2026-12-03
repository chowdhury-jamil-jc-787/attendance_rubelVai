"""Report menu and legacy format mapping. No data or financial assumptions."""
from dataclasses import dataclass, field

DRAFT = 'Draft preview — not posted to financial or inventory ledgers.'
FINANCE = 'Unavailable: the supplied ERP has no posted financial journal, approved chart-of-accounts mapping, or reconciliation rules. Reviewed posting plans are not posted entries.'
PROFIT = FINANCE + ' Cost-of-goods-sold and production valuation rules are also required.'
SR = 'Unavailable: the supplied ERP has no sales-representative assignment or target master linking customers and transactions.'
INTEREST = 'Registered principal/rate only. Interest accrual requires approved day-count, compounding, payment allocation and effective-date rules.'
STOCK = 'Live posted quantities from StockBalance; historical snapshots and stock valuation are not inferred. Quantities retain their recorded product units.'
MOVEMENT = 'Posted quantity movements only, using the recorded movement timestamp; not a financial valuation or transaction-draft ledger.'
OPENING = 'Account registration opening amounts only. Payment/Receive is the stored balance type, not an inferred debit/credit classification. No current or historical account balance is available.'

@dataclass(frozen=True)
class Variant:
    label: str
    dataset: str = ''
    note: str = ''

@dataclass(frozen=True)
class Report:
    key: str
    group: str
    title: str
    dataset: str = ''
    note: str = ''
    variants: dict = field(default_factory=dict)

    @property
    def available(self):
        return bool(self.dataset)

    def selected(self, key):
        if key == 'default':
            return Variant(self.title, self.dataset, self.note)
        return self.variants[key]


def v(label, dataset='', note=''):
    return Variant(label, dataset, note)


def r(key, group, title, dataset='', note='', **variants):
    return Report(key, group, title, dataset, note, variants)

T, I, M = 'Transaction Reports', 'Inventory Reports', 'Management Reports'
REPORTS = (
    r('balance-report', T, 'Balance Report', 'opening', OPENING,
      details=v('Balance Report Details', note=FINANCE), short=v('Balance Report Short', note=FINANCE), monthly=v('Monthly Balance', note=FINANCE), periodic=v('Balance Report Periodic', note=FINANCE), bag=v('Bag Balance', note='Account-level posted bag balances are not available.'), zero=v('Balance Report With Zero', note=FINANCE), debit_credit=v('Debit Credit', note=FINANCE), sms=v('Send SMS', note='No SMS integration or consent/recipient workflow was supplied. No messages are sent.')),
    r('account-ledger', T, 'Account Ledger', 'account_activity', DRAFT+' Cash and trade register activity; not a running account balance.',
      summary=v('Summary Ledger', 'cash_by_account', DRAFT+' Cash receipt/payment totals by primary account; transfers excluded.'), details=v('Details Ledger', 'account_activity', DRAFT), traditional=v('Traditional Ledger', note=FINANCE), customer_bill=v('Customer Bill', 'sale_headers', DRAFT+' Sales documents, not issued invoices.'), customer_details=v('Customer Bill Details', 'sale_lines', DRAFT), supplier=v('Supplier Ledger', 'purchase_headers', DRAFT+' Purchase documents, not a payable balance.')),
    r('sr-report', T, 'S R Report', note=SR, quick=v('Quick Print', note=SR), market=v('Market Report', note=SR), sales=v('Sales Summary', note=SR)),
    r('region-report', T, 'Region Report', 'region_sales', DRAFT+' Region and territory are current account master references. Registers are shown separately.', details=v('Region Details', 'region_sales', DRAFT), summary=v('Region Summary', 'region_summary', DRAFT+' Sales totals by registered region and territory, separately per register.')),
    r('sr-monthly-due', T, 'SR Monthly Due', note=SR+' Posted receivable balances are also missing.', details=v('Details', note=SR), summary=v('Summary', note=SR)),
    r('sr-performance', T, 'SR Performance Report', note=SR, targets=v('SR Target & Sales', note=SR), dues=v('SR Sales & Due', note=SR)),
    r('transport-report', T, 'Transport Report', 'transport', DRAFT+' Trade documents with registered transport. Transport costs are not inferred.'),
    r('stock-report', I, 'Stock Report', 'stock', STOCK, details=v('Stock Report Details', 'movements', MOVEMENT), item=v('Stock Report (Item)', 'stock_item', STOCK), batch=v('Batch Wise Stock', 'batch', DRAFT+' Batch registration quantities, not posted batch balances.'), alert=v('Stock Alert', 'stock_alert', STOCK+' Threshold applied per product across recorded godown balances; products without any balance row are not assumed to have zero stock.')),
    r('godown-stock', I, 'Godown wise Stock', 'stock', STOCK),
    r('stock-crasher', I, 'Stock Report Crasher', 'stock', STOCK+' Supplier-specific quantity and cost attribution are unavailable.'),
    r('inventory-master', I, 'Inventory Master', 'trade_headers', DRAFT),
    r('inventory-details', I, 'Inventory Details', 'trade_lines', DRAFT, details=v('Print Details', 'trade_lines', DRAFT), summary=v('Print Summary', 'trade_summary', DRAFT+' Quantities grouped by product, type and recorded unit.'), ledger1=v('Inventory Ledger 1', 'movements', MOVEMENT), ledger2=v('Inventory Ledger 2', 'movements', MOVEMENT), purchase=v('Purchase Ledger', 'purchase_lines', DRAFT), interest=v('Item Interest', note='Item interest calculation rules and effective dates are not supplied.')),
    r('production-summary', I, 'Production Summary', 'production', DRAFT+' Recorded input/output/cost lines; no production posting.', profit=v('Production Profit (Serial Wise)', note=PROFIT)),
    r('order-details', I, 'Order Details', 'orders', 'Sales and delivery order drafts; this report does not perform Save & Sales.'),
    r('product-ledger', I, 'Product Ledger', 'movements', MOVEMENT),
    r('monthly-wholesale', I, 'Monthly Wholesale Report', 'wholesale', DRAFT+' Sales for the registered Wholesale Customer subhead; grouped by month, product and unit, separately per register.'),
    r('bag-ledger', I, 'Bag Ledger', 'bags', DRAFT+' Recorded bag purchase line counts, returned and due values; no calculated running balance.'),
    r('final-account', M, 'Final Account Reporting', note=FINANCE, middle=v('Accounts in Middle', note=FINANCE), left=v('Accounts in Left', note=FINANCE), cash_details=v('Accounts Cash Details', 'cash', DRAFT), receive_item=v('Receive Payment Item', note=FINANCE), summary=v('Final Accounting Summary', note=FINANCE), summary_cash=v('Final Accounting Summary Cash', note=FINANCE), summary_user=v('Final Accounting Summary User', note=FINANCE), summary_user_cash=v('Final Accounting Summary User Cash', note=FINANCE), all_user=v('Summary All User', note=FINANCE)),
    r('receive-payment', M, 'Receive Payment All', 'cash', DRAFT, journal=v('Details Journal', 'cash', DRAFT), head=v('Head wise Journal', 'cash_by_head', DRAFT+' Receipt/payment totals by account subhead; transfers excluded.'), book=v('Cash Book', 'cash', DRAFT+' Not a posted cash book.'), top=v('Date Wise Top Sheet', 'cash_by_date', DRAFT+' Receipts and payments by date; transfers excluded.'), summary=v('Summary', 'cash_by_account', DRAFT+' Transfers excluded.')),
    r('balance-sheet', M, 'Balance Sheet', note=FINANCE, summary=v('Balance Sheet Summary Report', note=FINANCE), details=v('Balance Sheet Details Report', note=FINANCE), asset=v('Asset Details Report', note=FINANCE), liability=v('Liability Details Report', note=FINANCE), customer=v('Customer Supplier', note=FINANCE)),
    r('profit-loss', M, 'Profit Loss', note=PROFIT, local=v('PL Local', note=PROFIT)),
    r('financial-statement', M, 'Financial Statement', note=FINANCE, trading=v('Trading Account', note=PROFIT), income=v('Income Statement', note=FINANCE), expense=v('Expense Statement', note=FINANCE), profit=v('Profit Loss', note=PROFIT), monthly=v('Profit Loss Monthly', note=PROFIT), balance=v('Balance Sheet', note=FINANCE), trial=v('Trial Balance', note=FINANCE), trial_details=v('Trial Balance Details', note=FINANCE), flow=v('Cash Flow', note=FINANCE)),
    r('product-profit', M, 'Product Profit', note=PROFIT),
    r('loan-interest', M, 'Loan Interest', 'loans', INTEREST),
    r('interest-calculation', M, 'Interest Calculation', 'loans', INTEREST, calculate=v('Calculate', note=INTEREST)),
    r('cash-delete', M, 'Cash Transaction Delete Report', 'void_cash', 'Voided cash transactions retained in the ERP; the original transaction and void timestamps are shown. No records are deleted.'),
    r('inventory-delete', M, 'Inventory Master Delete Report', 'void_trade', 'Voided trade documents retained in the ERP. No records are deleted.'),
)
BY_KEY = {report.key: report for report in REPORTS}
GROUPS = (T, I, M)
