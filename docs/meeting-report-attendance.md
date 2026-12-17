# Customer attendance in v2

Customer Attendance on `/meeting-report/` now measures paying customers rather than every assigned customer/lead record.

The total is the current agent/team portfolio with at least one positive non-WITHDRAWAL payment at any time. Product, SUSU and older untyped contributions qualify. A product assignment, saved SUSU rate or customer/lead status flag alone does not qualify. Zero, negative, invalid and withdrawal-only entries do not establish a paying customer. Customers who paid previously remain in the denominator when fully paid or when they make no payment during the selected period.

The numerator is the number of distinct qualified customers with a positive contribution recorded by their current owning agent during the selected period. String/ObjectId references are normalized so one customer cannot count twice. Transferred or unrelated customer receipts cannot inflate another agent's ratio. The denominator follows current customer ownership; a previous agent's valid contribution can establish that a transferred customer is a paying customer.

The rule is used in agent, manager and team views, attendance comparisons, the inactive-customer sample, top-paying-customer list and the Active/Completed partition displayed in Customer Attendance. Lead-conversion reporting and financial collection totals retain their existing definitions. These are read-only report changes; no customer, payment or lead records are edited.

Example: two leads with no payments plus three paying customers, of whom two paid in the period, gives **2 / 3 (66.7%)**. A portfolio containing only unpaid leads gives 0 / 0 and a safe zero rate.

Validation:

```powershell
python -m pytest tests/test_meeting_report_breakdowns.py tests/test_meeting_report_browser.py -q
```

The 21 checks include all permitted report roles, empty portfolios, date comparisons, mixed ID representations, zero/withdrawal-only accounts, current ownership and browser verification of the 2/3 ratio and team breakdown.
