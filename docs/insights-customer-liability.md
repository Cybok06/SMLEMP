# Insights: customer money held

`/reports/insights` defines **Total Liability** as the money still held for
currently ongoing/uncompleted customer accounts. This definition applies only
to Insights; the separate customer-liability report has its own purpose.

For each eligible customer:

`max(product receipts − product refunds, 0) + max(SUSU deposits − SUSU cash withdrawals − SUSU profit/deductions, 0)`

The total, inline figure, agent focus, branch/agent tables and liability charts
use this same result. Customer Money Held shows the underlying product/SUSU
breakdown. Zero-balance accounts do not increase the customer count. Negative
balances on one account do not offset another customer's funds or another wallet.

- Product selling prices, assigned product totals, unpaid receivables and manager
  expenses are never added to liability. Manager-expense copies of SUSU cash
  withdrawals are not deducted a second time.
- Customer statuses completed, approved, packaging, delivering, delivered,
  closed, cancelled/canceled and archived are excluded, as are deleted profiles.
  Missing statuses default to ongoing. Existing customer status is authoritative;
  this report does not update statuses or financial records.
- Within an eligible account, receipts/refunds for completed, closed, packaged,
  delivered or cancelled products are excluded together. Legacy unallocated
  receipts remain customer funds. A missing product index maps to the single
  purchase when there is exactly one purchase.
- SUSU and legacy SUS deposits are supported, as are SUSU withdrawals identified
  by the current and legacy method/note conventions used by the SUSU pages.
  Company profit/deduction rows reduce available SUSU money along with payouts.
- Actual payment records are the source of truth. Invalid/nonpositive amounts,
  voided/deleted/draft/pending/failed records and future-dated rows are excluded.
  Monetary arithmetic uses Decimal and supports BSON Decimal128.
- All lifetime transactions follow the customer's current owner. Filtering by a
  manager/agent/branch does not discard deposits made before a customer transfer.
  String and ObjectId references are normalized. Managers cannot override their
  authenticated scope, and incompatible/empty filters return no money.

**Dates:** Total Liability is a current balance across all payment history.
The date range filters profit, top-paying receipts and daily net movements, not
the customer's opening savings balance. The movement chart explicitly labels
inflows less refunds/deductions; its period sum is not the current balance.
Top Owing Customers remains a separate unpaid-product measure. Custom date ends
include the whole day. Invalid date ranges return an error, not a substitute range.

Verification uses isolated MongoDB fixtures and real Chart.js/Tailwind browser
checks, including manager scope, mobile overflow, chart dimensions, safe text,
refresh failures and exact total/breakdown reconciliation:

`python -m pytest tests/test_insights_payments.py tests/test_insights_payments_browser.py -q`

The configured live database was also reconciled read-only across customer,
agent and branch totals. No live financial records were changed.
