from copy import deepcopy
from datetime import datetime

from bson import ObjectId, Decimal128
import pytest

from services.insights_stock import current_stock_cost
from test_insights_payments import insights_flow
from test_work_time import work_flow


@pytest.fixture
def stock_flow(insights_flow):
    client,db,signin,people,*_=insights_flow
    first,second,other = ObjectId(),ObjectId(),ObjectId()
    db.inventory_branch_locations.insert_many([
        {'_id':first,'name':'Accra Main','branch':'Accra'},
        {'_id':second,'name':'Accra Store','branch':'Accra'},
        {'_id':other,'name':'Kumasi Main','branch':'Kumasi'},
    ])
    def entry(location,qty,cost,day=1):
        return {'location_id':str(location),'branch':'Stale label','quantity':qty,'cost_price':cost,
                'selling_price':999999,'created_at':datetime(2026,10,day)}
    entries=[entry(first,10,100),entry(first,-3,100,2),entry(second,5,200),entry(other,4,500),entry(other,-1,500,2)]
    pid = db.inventory_products.insert_one({'name':'Fridge','sku':'FRIDGE','entries':entries}).inserted_id
    # A legacy snapshot cannot be added on top of the authoritative V2 ledger.
    db.inventory.insert_one({'name':'Duplicated snapshot','qty':999,'cost_price':999,'manager_id':people['manager']})
    return client,db,signin,people,pid,first,second,other,entry


def test_remaining_stock_uses_net_quantities_and_warehouse_costs(stock_flow):
    _,db,_,_,_,*_=stock_flow
    before=deepcopy(list(db.inventory_products.find()))
    result=current_stock_cost(db)
    assert result['total']==3200 and result['units']==15
    assert result['source']=='inventory_products' and result['products']==1 and result['positions']==3
    assert sum(row['value'] for row in result['rows'])==sum(row['value'] for row in result['by_branch'])==3200
    assert before==list(db.inventory_products.find())


def test_branch_manager_agent_and_incompatible_scopes(stock_flow):
    client,db,signin,people,_,*_=stock_flow
    assert current_stock_cost(db,branch='accra')['total']==1700
    assert current_stock_cost(db,manager_id=str(people['manager']))['total']==1700
    assert current_stock_cost(db,agent_id=str(people['agent']))['total']==1700
    assert current_stock_cost(db,manager_id=str(people['manager']),branch='Kumasi')['total']==0
    assert current_stock_cost(db,branch='Unknown')['total']==0
    assert current_stock_cost(db,agent_id='not-an-agent')['total']==0
    signin('manager')
    data=client.get('/reports/insights/data?manager_id=forged').json
    assert data['summary']['stock_cost_total']==1700
    assert data['stock_basis']['branch']=='Accra'
    assert client.get('/reports/insights/data?branch=Kumasi').json['summary']['stock_cost_total']==0


def test_costs_do_not_use_selling_prices_or_other_warehouses(stock_flow):
    _,db,_,_,pid,first,second,_,entry=stock_flow
    db.inventory_products.update_one({'_id':pid},{'$set':{'entries':[entry(first,2,Decimal128('12.34')),entry(second,3,0)]}})
    result=current_stock_cost(db)
    assert result['total']==24.68 and result['missing_cost_units']==3 and result['units']==5
    assert next(row for row in result['rows'] if row['unit_cost'] is None)['value']==0


def test_current_unit_cost_matches_v2_location_stock_method(stock_flow):
    _,db,_,_,pid,first,_,_,entry=stock_flow
    db.inventory_products.update_one({'_id':pid},{'$set':{'entries':[entry(first,10,100),entry(first,-3,100,2),entry(first,2,120,3)]}})
    result=current_stock_cost(db)
    assert result['total']==1080 and result['units']==9
    assert result['rows'][0]['unit_cost']==120


def test_transfer_is_not_added_as_an_extra_purchase(stock_flow):
    _,db,_,_,pid,first,second,_,entry=stock_flow
    db.inventory_products.update_one({'_id':pid},{'$set':{'entries':[entry(first,10,100),entry(first,-4,100,2),entry(second,4,100,2)]}})
    result=current_stock_cost(db)
    assert result['total']==1000 and result['units']==10
    db.inventory_products.update_one({'_id':pid},{'$push':{'entries':entry(second,-4,100,3)}})
    assert current_stock_cost(db)['total']==600


def test_negative_and_invalid_quantities_are_flagged_not_subtracted_elsewhere(stock_flow):
    _,db,_,_,pid,first,second,other,entry=stock_flow
    db.inventory_products.update_one({'_id':pid},{'$set':{'entries':[entry(first,-2,100),entry(second,5,100),entry(other,'bad',100)]}})
    result=current_stock_cost(db)
    assert result['total']==500 and result['negative_positions']==1 and result['invalid_entries']==1


def test_legacy_is_used_only_without_v2_and_never_initial_selling_price(stock_flow):
    _,db,_,people,*_=stock_flow
    db.inventory_products.delete_many({})
    db.inventory.delete_many({})
    db.inventory.insert_many([
        {'qty':'2','cost_price':'100','manager_id':str(people['manager'])},
        {'qty':5,'initial_price':99999,'manager_id':people['manager']},
    ])
    result=current_stock_cost(db,manager_id=str(people['manager']))
    assert result['total']==200 and result['missing_cost_units']==5 and result['source']=='inventory'


def test_stock_is_current_and_does_not_change_with_activity_range(stock_flow):
    client,db,*_=stock_flow
    one=client.get('/reports/insights/data?range=7').json
    two=client.get('/reports/insights/data?range=custom&start=2020-01-01&end=2020-01-02').json
    assert one['summary']['stock_cost_total']==two['summary']['stock_cost_total']==3200
