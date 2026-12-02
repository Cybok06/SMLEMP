"""Read-only product payment progress, independent of the payment schedule."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def _number(value):
    try:
        result=value.to_decimal() if hasattr(value,'to_decimal') else Decimal(str(value if value is not None else 0))
        return result if result.is_finite() else Decimal(0)
    except (ValueError,TypeError,InvalidOperation):return Decimal(0)


def payment_progress(total,paid):
    total,paid=_number(total),_number(paid)
    if total<=0:return None
    if paid>=total:return 100.0
    percentage=(max(paid,Decimal(0))/total*100).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP)
    # An almost-paid product must not look paid off due to rounding.
    return float(min(percentage,Decimal('99.99')))


def product_net_paid(payments,index):
    result=Decimal(0)
    for payment in payments:
        if str(payment.get('product_index'))!=str(index):continue
        kind=str(payment.get('payment_type') or '').strip().upper()
        if kind in ('SUSU','SUS') or payment.get('is_susu') is True:continue
        if kind=='WITHDRAWAL':
            method=str(payment.get('method') or '').strip().lower()
            if method in ('susu withdrawal','susu profit','susu deduction','deduction') or 'susu' in str(payment.get('note') or '').lower():continue
            result-=_number(payment.get('amount'))
        else:result+=_number(payment.get('amount'))
    return float(result)
