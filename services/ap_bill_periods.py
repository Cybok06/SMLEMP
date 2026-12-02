"""Date allocation for inventory charges added to an existing creditor bill."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation


def _date(value):
    try:
        result=value if isinstance(value,datetime) else datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return result.astimezone(timezone.utc).replace(tzinfo=None) if result.tzinfo else result
    except (ValueError,TypeError):return None


def _amount(value):
    try:
        result=Decimal(str(value or 0))
        return result if result.is_finite() else Decimal(0)
    except (InvalidOperation,TypeError,ValueError):return Decimal(0)


def inventory_charges(bill):
    return [entry for entry in bill.get('amount_history') or [] if entry.get('source')=='inventory_purchase_order']


def ap_bill_period_query(start,end):
    return {'$or':[{'bill_date_dt':{'$gte':start,'$lte':end}},
                   {'amount_history':{'$elemMatch':{'source':'inventory_purchase_order','date':{'$gte':start,'$lte':end}}}}]}


def ap_bill_period_amount(bill,start,end):
    entries=inventory_charges(bill)
    total=Decimal(0)
    original_date=_date(bill.get('bill_date_dt') or bill.get('bill_date') or bill.get('created_at'))
    if original_date and start<=original_date<=end:
        total=_amount(bill.get('amount'))-sum((_amount(entry.get('amount')) for entry in entries),Decimal(0))
    for entry in entries:
        posted=_date(entry.get('date') or entry.get('created_at'))
        if posted and start<=posted<=end:total+=_amount(entry.get('amount'))
    return float(total)


def ap_bill_balance_at(bill,cutoff):
    balance=_amount(bill.get('balance')) if bill.get('balance') is not None else _amount(bill.get('amount'))-_amount(bill.get('paid'))
    entries=inventory_charges(bill)
    if not entries:return float(balance) # Retain existing handling for legacy bills.
    for entry in entries:
        posted=_date(entry.get('date') or entry.get('created_at'))
        if posted and posted>cutoff:balance-=_amount(entry.get('amount'))
    for entry in bill.get('payment_history') or []:
        paid=_date(entry.get('date') or entry.get('created_at'))
        if paid and paid>cutoff:balance+=_amount(entry.get('amount'))
    return float(balance)
