"""Current on-hand valuation, using V2's per-product/location stock ledger."""
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from services.insights_payments import key, variants


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        number = value.to_decimal() if hasattr(value, 'to_decimal') else Decimal(str(value).replace(',', ''))
        return number if number.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def _stamp(value):
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return parsed.astimezone(timezone.utc).replace(tzinfo=None) if parsed.tzinfo else parsed
    except (ValueError, TypeError):
        return datetime.min


def current_stock_cost(database, *, manager_id='', branch='', agent_id=''):
    managers = {key(row['_id']):row for row in database.users.find({'role':'manager'}, {'branch':1})}
    required_branches = []
    if branch:
        required_branches.append(str(branch).strip())
    if manager_id:
        required_branches.append(str(managers.get(key(manager_id), {}).get('branch') or '').strip())
    if agent_id:
        agent = database.users.find_one({'_id':{'$in':variants([agent_id])},'role':'agent'}, {'manager_id':1}) or {}
        required_branches.append(str(managers.get(key(agent.get('manager_id')), {}).get('branch') or '').strip())
        if manager_id and key(agent.get('manager_id')) != key(manager_id):
            required_branches.append('')
    allowed = {name.casefold() for name in required_branches}
    empty_scope = bool(required_branches and ('' in allowed or len(allowed) > 1))
    selected_branch = required_branches[0] if required_branches else ''
    modern = database.inventory_products.find_one({}, {'_id':1}) is not None
    source = 'inventory_products' if modern else 'inventory'
    result = {'total':0.0,'units':0.0,'products':0,'positions':0,'missing_cost_units':0.0,
              'negative_positions':0,'invalid_entries':0,'source':source,'branch':selected_branch,
              'scope_empty':empty_scope,'by_branch':[],'rows':[],
              'valuation_method':'net_location_quantity_times_latest_positive_cost'}
    if empty_scope:
        return result
    locations = {key(row['_id']):row for row in database.inventory_branch_locations.find({}, {'branch':1,'name':1,'code':1})} if modern else {}
    def matches(name):
        return not required_branches or str(name).strip().casefold() in allowed
    rows = []
    if modern:
        for product in database.inventory_products.find({}, {'name':1,'sku':1,'entries':1}):
            positions = {}
            for index, entry in enumerate(product.get('entries') or []):
                if not isinstance(entry, dict):
                    result['invalid_entries'] += 1
                    continue
                location_id = key(entry.get('location_id'))
                location = locations.get(location_id, {})
                branch_name = str(location.get('branch') or entry.get('branch') or 'Unassigned').strip()
                if not matches(branch_name):
                    continue
                quantity = _number(entry.get('quantity'))
                if quantity is None:
                    result['invalid_entries'] += 1
                    continue
                position = positions.setdefault(location_id or 'unassigned:'+branch_name.casefold(), {
                    'quantity':Decimal(0),'cost':None,'rank':(datetime.min,-1),'branch':branch_name,
                    'location':location.get('name') or entry.get('location_name') or 'Unassigned location',
                })
                # Receipts and negative deductions/transfers belong to one net
                # position. Never sum only the positive entries.
                position['quantity'] += quantity
                cost = _number(entry.get('cost_price'))
                rank = (_stamp(entry.get('updated_at') or entry.get('created_at')), index)
                if cost is not None and cost > 0 and rank >= position['rank']:
                    position.update(cost=cost,rank=rank)
            for location_id, position in positions.items():
                rows.append({'product_id':key(product['_id']), 'name':product.get('name') or 'Product',
                             'sku':product.get('sku') or '', 'location_id':location_id, **position})
    else:
        # Legacy is a fallback for databases without a V2 product ledger, never
        # an additional copy of the same stock. initial_price may be a selling
        # price and therefore is not a cost fallback.
        for product in database.inventory.find({}, {'name':1,'sku':1,'qty':1,'cost_price':1,'manager_id':1,'branch':1}):
            owner = managers.get(key(product.get('manager_id')), {})
            branch_name = str(owner.get('branch') or product.get('branch') or 'Unassigned').strip()
            if not matches(branch_name):
                continue
            quantity = _number(product.get('qty'))
            if quantity is None:
                result['invalid_entries'] += 1
                continue
            cost = _number(product.get('cost_price'))
            rows.append({'product_id':key(product['_id']),'name':product.get('name') or 'Product',
                         'sku':product.get('sku') or '', 'branch':branch_name,'location':'Legacy stock',
                         'quantity':quantity,'cost':cost if cost is not None and cost > 0 else None})
    branches = defaultdict(lambda:{'amount':Decimal(0),'units':Decimal(0)})
    total = Decimal(0)
    products = set()
    for row in rows:
        quantity, cost = row['quantity'], row['cost']
        if quantity < 0:
            result['negative_positions'] += 1
        if quantity <= 0:
            continue
        value = (quantity * cost).quantize(Decimal('.01'),rounding=ROUND_HALF_UP) if cost is not None else Decimal(0)
        total += value
        products.add(row['product_id'])
        result['units'] += float(quantity)
        if cost is None:
            result['missing_cost_units'] += float(quantity)
        branches[row['branch']]['amount'] += value
        branches[row['branch']]['units'] += quantity
        result['rows'].append({name:row[name] for name in ('product_id','name','sku','branch','location')})
        result['rows'][-1].update(quantity=float(quantity),unit_cost=float(cost) if cost is not None else None,
                                  value=float(value))
    result.update(total=float(total),products=len(products),positions=len(result['rows']))
    result['by_branch'] = [{'label':name,'value':float(values['amount']),'units':float(values['units'])}
                           for name,values in sorted(branches.items(),key=lambda pair:pair[1]['amount'],reverse=True)]
    result['rows'].sort(key=lambda row:(-row['value'],row['name'],row['branch']))
    return result
