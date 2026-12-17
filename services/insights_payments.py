"""Customer money held for ongoing accounts, independent of product prices."""
from collections import defaultdict
from datetime import date, datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from bson import ObjectId


def money(value):
    try:
        number = value.to_decimal() if hasattr(value, 'to_decimal') else Decimal(str(value or 0).replace(',', ''))
        return number.quantize(Decimal('.01'), rounding=ROUND_HALF_UP) if number.is_finite() else Decimal(0)
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(0)


def key(value):
    raw = str(value or '')
    return str(ObjectId(raw)) if ObjectId.is_valid(raw) else raw


def variants(values):
    result = set()
    for value in values:
        if value is None or str(value) == '':
            continue
        result.add(str(value))
        if ObjectId.is_valid(str(value)):
            result.add(ObjectId(str(value)))
    return list(result)


def payment_day(row):
    for field in ('date', 'payment_recorded_at', 'created_at'):
        value = row.get(field)
        if not value:
            continue
        try:
            if isinstance(value, datetime):
                return (value.astimezone(timezone.utc) if value.tzinfo else value).date().isoformat()
            if isinstance(value, date):
                return value.isoformat()
            parsed = datetime.fromisoformat(str(value).strip().replace('Z', '+00:00'))
            return (parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed).date().isoformat()
        except (ValueError, TypeError):
            continue
    return ''


def _valid_record(row):
    status = str(row.get('status') or row.get('payment_status') or '').strip().lower()
    return not (row.get('is_deleted') is True or row.get('voided') is True or
                status in {'void', 'voided', 'cancelled', 'canceled', 'failed', 'rejected', 'pending', 'draft'})


def _susu_withdrawal(row):
    method = str(row.get('method') or '').strip().lower()
    note = str(row.get('note') or '').strip().lower()
    return (row.get('is_susu') is True or method in {
        'susu withdrawal', 'manual', 'cash', 'withdrawal', 'susu cash',
        'susu profit', 'deduction', 'susu deduction',
    } or 'susu' in method or 'susu' in note)


def insights_customer_payments(database, *, manager_id='', branch='', agent_id='', start='', end='', now=None):
    """Current customer money held, with period movements reported separately.

    Current customer ownership determines scope. Every lifetime receipt and
    deduction follows that customer, including those recorded before a transfer.
    No product price participates in the liability calculation.
    """
    today = (now or datetime.now(timezone.utc)).date()
    manager_id, agent_id = key(manager_id), key(agent_id)
    managers = {key(row['_id']): row for row in database.users.find({'role':'manager'}, {'name':1,'branch':1})}
    agents = {key(row['_id']): row for row in database.users.find({'role':'agent'}, {'name':1,'username':1,'manager_id':1})}
    allowed_managers = {mid for mid, row in managers.items() if (not manager_id or mid == manager_id) and (not branch or row.get('branch') == branch)}
    allowed_agents = {aid for aid, row in agents.items() if (not agent_id or aid == agent_id) and
                      (not manager_id and not branch or key(row.get('manager_id')) in allowed_managers)}
    filtered = bool(manager_id or branch or agent_id)
    customer_query = {'$or': [{'agent_id': {'$in': variants(allowed_agents)}}]} if filtered else {}
    if filtered and not agent_id:
        customer_query['$or'].append({'manager_id':{'$in':variants(allowed_managers)}})
    def owns_customer(row):
        aid = key(row.get('agent_id'))
        mid = key(agents.get(aid, {}).get('manager_id')) or key(row.get('manager_id'))
        return ((not manager_id or mid == manager_id) and (not agent_id or aid == agent_id) and
                (not branch or managers.get(mid, {}).get('branch') == branch))
    excluded_statuses = {'completed','approved','packaging','delivering','delivered','closed','cancelled','canceled','archived'}
    customers = {key(row['_id']): row for row in database.customers.find(customer_query,
                 {'name':1,'phone_number':1,'agent_id':1,'manager_id':1,'purchases':1,'status':1,'is_deleted':1})
                 if str(row.get('status') or '').strip().lower() not in excluded_statuses and
                 row.get('is_deleted') is not True and owns_customer(row)}
    product_ledger, susu_ledger = defaultdict(Decimal), defaultdict(Decimal)
    product_by_index = defaultdict(Decimal)
    trend, paying, last_paid = defaultdict(Decimal), defaultdict(Decimal), {}
    receipts = undated = excluded_invalid = 0
    total_deposits = total_withdrawals = Decimal(0)
    excluded_product_statuses = {'completed','closed','packaged','delivered','cancelled','canceled'}
    projection = {name:1 for name in ('customer_id','amount','payment_type','product_index','method','note','is_susu',
                  'date','created_at','payment_recorded_at','is_deleted','voided','status','payment_status')}
    cursor = database.payments.find({'customer_id':{'$in':variants(customers)}}, projection) if customers else []
    for row in cursor:
        if not _valid_record(row):
            continue
        cid = key(row.get('customer_id'))
        customer = customers.get(cid)
        if customer is None:
            continue
        amount = money(row.get('amount'))
        if amount <= 0:
            excluded_invalid += 1
            continue
        day = payment_day(row)
        if day and day > today.isoformat():
            continue
        kind = str(row.get('payment_type') or '').strip().upper()
        withdrawal = kind == 'WITHDRAWAL'
        susu = (kind in {'SUSU','SUS'} or row.get('is_susu') is True or
                withdrawal and _susu_withdrawal(row))
        signed = -amount if withdrawal else amount
        purchases = customer.get('purchases') or []
        raw_index = row.get('product_index')
        index = str(raw_index) if raw_index is not None else ('0' if len(purchases) == 1 else 'unallocated')
        if not susu:
            try:
                position = int(index)
            except (ValueError, TypeError):
                position = -1
            purchase = purchases[position] if 0 <= position < len(purchases) else {}
            product = purchase.get('product') or {}
            status = str(product.get('status') or purchase.get('status') or '').strip().lower()
            if status in excluded_product_statuses:
                continue
            product_ledger[cid] += signed
            product_by_index[(cid, index)] += signed
        else:
            susu_ledger[cid] += signed
        if withdrawal:
            total_withdrawals += amount
        else:
            total_deposits += amount
            receipts += 1
            if not day:
                undated += 1
            if day:
                last_paid[cid] = max(last_paid.get(cid, ''), day)
                if start <= day <= end:
                    paying[cid] += amount
        if day and start <= day <= end:
            trend[day] += signed
    def agent_name(aid):
        row = agents.get(aid, {})
        return row.get('name') or row.get('username') or 'Unknown'
    def customer_row(cid, amount):
        row = customers.get(cid, {})
        aid = key(row.get('agent_id'))
        mid = key(agents.get(aid, {}).get('manager_id')) or key(row.get('manager_id'))
        manager = managers.get(mid, {})
        return {'customer_id':cid, 'name':row.get('name') or 'Customer', 'phone':row.get('phone_number') or '',
                'agent':agent_name(aid), 'agent_id':aid, 'branch':manager.get('branch') or 'Unknown', 'amount':float(amount)}
    by_branch, by_agent = defaultdict(Decimal), defaultdict(Decimal)
    owing, dormant, balances = [], [], []
    product_total = susu_total = Decimal(0)
    cutoff = (today - timedelta(days=14)).isoformat()
    for cid, customer in customers.items():
        # A negative balance on one customer's account cannot cancel another
        # customer's funds, nor can a product refund consume SUSU savings.
        product_balance = max(Decimal(0), product_ledger[cid])
        susu_balance = max(Decimal(0), susu_ledger[cid])
        held = product_balance + susu_balance
        if held > 0:
            row = customer_row(cid, held)
            balances.append({**row,'product_balance':float(product_balance),'susu_balance':float(susu_balance)})
            by_branch[row['branch']] += held
            by_agent[row['agent_id']] += held
            product_total += product_balance
            susu_total += susu_balance
        # Receivables belong exclusively to the owing tables, never liability.
        outstanding = Decimal(0)
        for index, purchase in enumerate(customer.get('purchases') or []):
            product = purchase.get('product') or {}
            if str(product.get('status') or purchase.get('status') or '').strip().lower() in excluded_product_statuses:
                continue
            outstanding += max(Decimal(0), money(product.get('total')) - product_by_index[(cid, str(index))])
        if outstanding > 0:
            row = customer_row(cid, outstanding)
            owing.append(row)
            if last_paid.get(cid, '') < cutoff:
                dormant.append({**row,'last_payment':last_paid.get(cid) or 'N/A'})
    return {
        'total':float(product_total + susu_total),'product_balance':float(product_total),'susu_balance':float(susu_total),
        'count':len(balances),'receipt_count':receipts,'deposits':float(total_deposits),'withdrawals':float(total_withdrawals),
        'undated_receipts':undated,'excluded_nonpositive_or_invalid':excluded_invalid,'as_of':today.isoformat(),
        'by_branch':[{'label':label,'value':float(value)} for label,value in sorted(by_branch.items(),key=lambda pair:pair[1],reverse=True)],
        'by_agent':[{'id':aid,'label':agent_name(aid),'value':float(value)} for aid,value in sorted(by_agent.items(),key=lambda pair:pair[1],reverse=True)],
        'trend':{day:float(value) for day,value in trend.items()},
        'customers':sorted(balances,key=lambda row:row['amount'],reverse=True),
        'top_owing':sorted(owing,key=lambda row:row['amount'],reverse=True)[:10],
        'dormant':sorted(dormant,key=lambda row:row['last_payment'])[:10],
        'top_paying':[customer_row(cid,value) for cid,value in sorted(paying.items(),key=lambda pair:pair[1],reverse=True)[:10]],
    }
