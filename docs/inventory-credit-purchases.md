# Inventory credit purchases and accounting

Inventory credit purchases now add their amount to the existing AP bill selected as the creditor. They do not create a new AP bill or supplier record. The purchase order's funding `billId` continues to point to that selected bill. Bank, cash and MoMo purchases retain their existing withdrawal-based behavior.

The accounting amount and outstanding balance are recalculated using the prior amount and paid total, with decimal arithmetic to cents. Existing payments, payment history, invoice numbers, references and original bill creation dates are retained. A new `add_amount` entry records the purchase order ID/number, added amount, acting user, creation date and new purchase due date. Its readable note appears in Accounting's existing Amount history interface.

An outstanding bill retains its original due date. A settled bill reopens with the new purchase's due date and the appropriate unpaid/partial status. Cancelled/void creditors and inconsistent accounting totals are rejected. Creditor options use a stable representative bill for each vendor/currency and exclude cancelled/void rows; fully paid creditors remain available for another purchase.

The creditor update, purchase order and delivery synchronization all use the existing MongoDB transaction. Retrying the same user/request UUID returns the already-posted order. The unique sparse `funding_request_key` index is required; the focused deployment plan is `docs/purchase-funding-index.json`. Existing keys were checked for conflicts, then this index was applied to the configured database on 1 December 2026. No historical bills, balances, payments or purchase orders were rewritten during deployment.

Accounting's payment and manual Add amount endpoints now compare the original amount, paid total, balance and status before updating. A stale request is rejected instead of overwriting a concurrently posted inventory charge. Existing payment failure handling removes its attempted withdrawal on this conflict.

Existing separate historical bills have not been merged or deleted. This change prevents new credit purchases from creating further bill rows; historical consolidation needs its own review of bill IDs, payment histories and purchase-order links.

Both Profit & Loss paths allocate new inventory amount-history entries to their own posting dates, subtracting those entries from the original bill-date amount so they are not counted twice. Historical balance-sheet creditors with these entries exclude later inventory charges and later recorded payments. Legacy bills without inventory charge entries keep their existing allocation behavior. Missing legacy payment timestamps cannot be reconstructed by this change.

Validation uses isolated collections and mocked MongoDB sessions; it does not create test financial entries in the live database:

```powershell
python -m pytest tests/test_purchase_funding.py tests/test_supplier_credit_posting.py tests/test_ap_bill_periods.py -q
```

All 27 focused checks passed. Coverage includes repeated purchases against one bill, unchanged prior payments and history, exact retry behavior, paid/overdue/invalid creditors, stable creditor selection, session propagation, accounting-payment/manual-addition conflicts, both Profit & Loss paths and historical creditor balances. Actual atomic commit/rollback is supplied by MongoDB's transaction implementation.
