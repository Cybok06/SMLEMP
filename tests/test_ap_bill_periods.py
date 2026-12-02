import ast
from datetime import date,datetime,time
from pathlib import Path
from types import SimpleNamespace
from typing import Any,Dict,Optional

import mongomock
import pytest

from services.ap_bill_periods import ap_bill_period_amount,ap_bill_period_query,ap_bill_balance_at

ROOT=Path(__file__).resolve().parents[1]
NOV=(datetime(2026,11,1),datetime(2026,11,30,23,59,59))
DEC=(datetime(2026,12,1),datetime(2026,12,31,23,59,59))


def bill():
    return {'amount':650,'paid':150,'balance':500,'vendor':'Supplier','status':'partial','bill_date_dt':datetime(2026,11,1),
            'amount_history':[{'type':'initial_amount','amount':500},
                              {'source':'inventory_purchase_order','type':'add_amount','amount':150,'date':datetime(2026,12,1)}],
            'payment_history':[{'amount':100,'date':datetime(2026,11,2)},{'amount':50,'date':datetime(2026,12,2)}]}


def test_charges_stay_in_their_own_period_without_double_counting():
    row=bill()
    assert ap_bill_period_amount(row,*NOV)==500
    assert ap_bill_period_amount(row,*DEC)==150
    assert ap_bill_period_amount(row,NOV[0],DEC[1])==650
    db=mongomock.MongoClient().periods;db.bills.insert_one(row)
    assert db.bills.count_documents(ap_bill_period_query(*DEC))==1


def test_historical_balance_excludes_later_charges_and_payments():
    assert ap_bill_balance_at(bill(),NOV[1])==400
    assert ap_bill_balance_at(bill(),datetime(2026,12,1,23,59,59))==550
    assert ap_bill_balance_at(bill(),DEC[1])==500


def test_legacy_bill_allocation_is_unchanged():
    row={'amount':650,'paid':150,'balance':500,'bill_date_dt':datetime(2026,11,1),
         'amount_history':[{'type':'add_amount','amount':150,'date':datetime(2026,12,1)}]}
    assert ap_bill_period_amount(row,*NOV)==650 and ap_bill_period_amount(row,*DEC)==0
    assert ap_bill_balance_at(row,NOV[1])==500


def load(filename,name,namespace):
    tree=ast.parse((ROOT/filename).read_text(encoding='utf-8-sig'))
    function=next(node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name==name)
    function.decorator_list=[]
    exec(compile(ast.Module(body=[function],type_ignores=[]),filename,'exec'),namespace)
    return namespace[name]


@pytest.mark.parametrize('filename,name',[('services/profit_loss_service.py','_sum_ap_bills'),('accounting_routes/profit_loss.py','_calc_cogs')])
def test_both_profit_loss_paths_use_charge_dates(filename,name):
    db=mongomock.MongoClient().reports;db.ap_bills.insert_one(bill())
    ns={'datetime':datetime,'Dict':Dict,'Any':Any,'Optional':Optional,'ap_bills_col':db.ap_bills,
        'ap_bill_period_query':ap_bill_period_query,'ap_bill_period_amount':ap_bill_period_amount,
        '_field_exists':lambda *args:False}
    function=load(filename,name,ns)
    for bounds,expected in [(NOV,500),(DEC,150)]:
        result=function(*bounds,None) if name=='_sum_ap_bills' else function(*bounds)['total']
        assert result==expected


def test_balance_sheet_as_of_uses_history_for_aggregated_creditors():
    db=mongomock.MongoClient().reports;db.ap_bills.insert_one(bill())
    ns={'datetime':datetime,'date':date,'time':time,'Dict':Dict,'Any':Any,'ap_bills_col':db.ap_bills,
        '_safe_float':lambda value:float(value or 0),'_coerce_datetime':lambda value:value if isinstance(value,datetime) else None,
        'current_app':SimpleNamespace(debug=False),'ap_bill_balance_at':ap_bill_balance_at}
    function=load('accounting_routes/balance_sheet.py','_get_ap_creditors_outstanding',ns)
    assert function(date(2026,11,30))==400
    assert function(date(2026,12,31))==500
