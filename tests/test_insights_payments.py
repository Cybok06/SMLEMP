from copy import deepcopy
from datetime import datetime, timezone
import importlib.util
import sys

from bson import ObjectId, Decimal128
import pytest

from services.insights_payments import insights_customer_payments, money
from test_work_time import work_flow


@pytest.fixture
def insights_flow(work_flow):
    client, db, signin, people, *_ = work_flow
    spec = importlib.util.spec_from_file_location('_test_reports_insights','routes/reports_insights.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    client.application.register_blueprint(module.reports_insights_bp)
    manager, agent = people['manager'], people['agent']
    other_manager, other_agent = ObjectId(), ObjectId()
    db.users.update_one({'_id':manager},{'$set':{'branch':'Accra'}})
    db.users.update_one({'_id':agent},{'$set':{'manager_id':str(manager),'name':'Team Agent'}})
    db.users.insert_many([{'_id':other_manager,'role':'manager','branch':'Kumasi','name':'Other Manager'},
                          {'_id':other_agent,'role':'agent','manager_id':other_manager,'name':'Other Agent'}])
    ongoing, unpaid, completed, mixed, susu, outside, unknown = [ObjectId() for _ in range(7)]
    def customer(cid,name,status='payment_ongoing',purchases=None,owner=agent):
        db.customers.insert_one({'_id':cid,'name':name,'status':status,'agent_id':str(owner),
                                 'purchases':purchases if purchases is not None else [{'product':{'total':10000,'status':'active'}}]})
    customer(ongoing,'Ongoing Customer')
    customer(unpaid,'Unpaid Customer')
    customer(completed,'Completed Customer',status='completed')
    customer(mixed,'Mixed Products',purchases=[{'product':{'total':900,'status':'delivered'}},{'product':{'total':2000,'status':'active'}}])
    customer(susu,'SUSU Customer',purchases=[])
    customer(outside,'Other Team Customer',owner=other_agent)
    customer(unknown,'Unknown Owner Customer',owner='missing-agent')
    def payment(cid,amount,kind='PRODUCT',index=0,day='2026-10-01',**fields):
        db.payments.insert_one({'customer_id':cid,'amount':amount,'payment_type':kind,'product_index':index,
                                'date':day,'agent_id':str(other_agent),'product_total':999999999,**fields})
    payment(ongoing,500)
    payment(str(ongoing),100,'WITHDRAWAL',method='Product refund')
    payment(ongoing,1000,'SUSU',None,day='2025-01-01')
    payment(ongoing,600,'WITHDRAWAL',None,method='SUSU Withdrawal')
    payment(ongoing,30,'WITHDRAWAL',None,method='SUSU Profit')
    payment(ongoing,99999,status='voided')
    payment(ongoing,'bad')
    payment(completed,99999)
    payment(mixed,900)
    payment(mixed,100,index='1')
    payment(susu,300,'SUS',None)
    payment(susu,350,'WITHDRAWAL',None,method='Manual')
    payment(outside,888)
    payment(unknown,100)
    signin('executive')
    return client, db, signin, people, module, ongoing, other_manager


def report(db,**filters):
    return insights_customer_payments(db,start='2026-10-01',end='2026-10-07',now=datetime(2026,10,7,tzinfo=timezone.utc),**filters)


def test_liability_is_ongoing_customer_money_not_product_values(insights_flow):
    _, db, _, people, _, ongoing, _ = insights_flow
    before = deepcopy(list(db.customers.find())), deepcopy(list(db.payments.find()))
    data = report(db,manager_id=str(people['manager']))
    assert data['total'] == 870 and data['product_balance'] == 500 and data['susu_balance'] == 370
    assert data['count'] == 2
    assert data['customers'][0]['customer_id'] == str(ongoing)
    assert data['customers'][0]['amount'] == 770
    assert sum(row['value'] for row in data['by_branch']) == data['total']
    assert sum(row['value'] for row in data['by_agent']) == data['total']
    assert sum(row['amount'] for row in data['customers']) == data['total']
    assert before == (list(db.customers.find()),list(db.payments.find()))
    # Changing every selling price cannot change money held.
    for customer in db.customers.find():
        purchases = customer['purchases']
        for purchase in purchases:purchase['product']['total'] = 999999999
        db.customers.update_one({'_id':customer['_id']},{'$set':{'purchases':purchases}})
    assert report(db,manager_id=str(people['manager']))['total'] == 870


def test_date_range_does_not_erase_opening_susu_balance(insights_flow):
    _, db, _, people, *_ = insights_flow
    kwargs = {'manager_id':str(people['manager']),'now':datetime(2026,10,7,tzinfo=timezone.utc)}
    earlier = insights_customer_payments(db,start='2025-01-01',end='2025-12-31',**kwargs)
    later = insights_customer_payments(db,start='2026-10-01',end='2026-10-07',**kwargs)
    assert earlier['total'] == later['total'] == 870
    assert sum(earlier['trend'].values()) == 1000
    assert sum(later['trend'].values()) == -180


@pytest.mark.parametrize('method',['SUSU Withdrawal','SUSU Profit','SUSU Deduction','Manual','Deduction','Cash'])
def test_all_supported_susu_deductions_reduce_only_susu(insights_flow,method):
    _, db, _, people, _, cid, _ = insights_flow
    db.payments.insert_one({'customer_id':str(cid),'payment_type':'WITHDRAWAL','method':method,'amount':10,'date':'2026-10-02'})
    data = report(db,manager_id=str(people['manager']))
    assert data['susu_balance'] == 360 and data['product_balance'] == 500 and data['total'] == 860


def test_manager_branch_and_agent_filters_do_not_widen_access(insights_flow):
    client, db, signin, people, _, _, other_manager = insights_flow
    assert report(db)['total'] == 1858
    assert report(db,branch='Kumasi')['total'] == 888
    assert report(db,manager_id=str(people['manager']),branch='Kumasi')['total'] == 0
    assert report(db,branch='Does not exist')['total'] == 0
    assert report(db,agent_id=str(people['agent']))['total'] == 870
    signin('manager')
    data = client.get('/reports/insights/data?range=custom&start=2026-10-01&end=2026-10-07&manager_id='+str(other_manager))
    assert data.status_code == 200, data.json
    assert data.json['summary']['liability_total'] == 870
    assert data.json['liability_basis']['susu_balance'] == 370
    assert client.get('/reports/insights/data?branch=Kumasi').json['summary']['liability_total'] == 0
    assert client.get('/reports/insights/data?branch=Kumasi').json['filters']['agents'] == []


def test_custom_date_end_includes_whole_day_and_negative_profit(insights_flow):
    client, db, *_ = insights_flow
    db.inventory_products_outflow.insert_many([
        {'created_at':datetime(2026,10,7,23,59,59),'total_profit':100},
        {'created_at':datetime(2026,10,7,12),'total_profit':-20},
        {'created_at':datetime(2026,10,8),'total_profit':9999},
    ])
    data = client.get('/reports/insights/data?range=custom&start=2026-10-07&end=2026-10-07').json
    assert data['summary']['profit_total'] == 80
    assert sum(data['charts']['profit_trend']) == 80
    assert data['summary']['liability_total'] == 1858


@pytest.mark.parametrize('query',['range=custom&start=bad&end=2026-10-07','range=custom&start=2026-10-07&end=2026-10-01','range=bad'])
def test_bad_dates_are_reported_instead_of_silently_changing_the_range(insights_flow,query):
    client, *_ = insights_flow
    assert client.get('/reports/insights/data?'+query).status_code == 400


def test_money_formats_and_empty_ledger(insights_flow):
    _,db,*_=insights_flow
    assert money(Decimal128('1000.10')) == money('1,000.10')
    assert money(float('nan')) == money('bad') == 0
    db.payments.delete_many({})
    assert report(db)['total'] == 0 and report(db)['count'] == 0


@pytest.mark.parametrize('status',['completed','closed','delivered','approved','packaging','delivering','archived'])
def test_completed_accounts_do_not_contribute_even_with_susu_deposits(insights_flow,status):
    _, db, _, people, _, cid, _ = insights_flow
    db.customers.update_one({'_id':cid},{'$set':{'status':status}})
    assert report(db,manager_id=str(people['manager']))['total'] == 100


def test_unknown_agent_can_use_customer_manager_without_stale_ownership_leaks(insights_flow):
    _, db, _, people, _, cid, other_manager = insights_flow
    db.customers.update_one({'name':'Unknown Owner Customer'},{'$set':{'manager_id':people['manager']}})
    assert report(db,manager_id=str(people['manager']))['total'] == 970
    # A stale manager field cannot move a currently assigned customer's funds.
    db.customers.update_one({'_id':cid},{'$set':{'manager_id':other_manager}})
    assert report(db,manager_id=str(other_manager))['total'] == 888


def test_repaid_susu_is_zero_not_a_negative_offset_against_other_customers(insights_flow):
    _, db, _, people, _, cid, _ = insights_flow
    db.payments.insert_one({'customer_id':cid,'payment_type':'WITHDRAWAL','method':'SUSU deduction','amount':370,'date':'2026-10-02'})
    result = report(db,manager_id=str(people['manager']))
    assert result['susu_balance'] == 0 and result['total'] == 500


def test_undated_legacy_payment_is_in_current_balance_but_not_date_trend(insights_flow):
    _, db, _, people, _, cid, _ = insights_flow
    db.payments.insert_one({'customer_id':str(cid),'amount':Decimal128('12.34'),'product_index':0})
    result = report(db,manager_id=str(people['manager']))
    assert result['total'] == 882.34 and result['undated_receipts'] == 1
    assert sum(result['trend'].values()) == -180
