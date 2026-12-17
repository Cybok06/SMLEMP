# Insights stock cost

**Stock Cost Value** on `/reports/insights` is the current physical stock value:

`sum(positive net units at each product/warehouse × that warehouse's current unit cost)`

The source is V2's `inventory_products.entries` ledger. All positive and negative
quantities are summed by product and location before valuation, so packaging
deductions, issues, stock adjustments and transfers are included once. Orders
that have not entered physical stock do not increase the value. Location records
provide the current warehouse branch, with the entry's branch as a legacy fallback.

Unit cost is the latest positive recorded cost for that product/location, ordered
by update/create timestamp. This follows V2's existing `_location_stock` cost method;
it is not a FIFO or weighted-average accounting change. Selling prices and the
legacy `initial_price` field are not substituted for a missing purchase cost.
Arithmetic uses Decimal and line values round to cents.

`inventory` is used only in databases with no V2 inventory product documents.
The two sources are never added together because older inventory snapshots may
represent the same stock.

- Manager filters scope to the manager's branch; agents scope to their manager's
  branch. Agent selection does not imply the warehouse stock belongs to that agent.
  Incompatible or unknown filters return an empty scope.
- Date filters apply to activity, not the current stock position.
- Missing costs leave units visible with an explicit **Not valued** warning and
  mark the total incomplete. Negative positions are flagged for reconciliation;
  they do not reduce stock value at another warehouse. Invalid quantities are
  excluded with a warning. No inventory records are repaired or rewritten here.
- The card, inline totals, branch breakdown and product/warehouse detail use one
  calculation. Live read-only totals were reconciled to both detail and branches.

Verification:

`python -m pytest tests/test_insights_stock.py tests/test_insights_payments.py tests/test_insights_payments_browser.py -q`

The isolated browser check uses real Chart.js and Tailwind, verifies current
stock after a deduction, missing-cost warnings, manager scope and mobile layout.
