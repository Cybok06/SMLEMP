"""Document-level checks with isolated collections; no live financial writes."""
import ast
from copy import deepcopy
from datetime import datetime
import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from uuid import uuid4

from bson import ObjectId
from flask import Flask, jsonify, request
import mongomock
import pytest

ROOT=Path(__file__).resolve().parents[1]


@pytest.fixture
def funding(monkeypatch):
    raw=mongomock.MongoClient().isolated_credit
    calls=[]
    class Session:
        def __enter__(self):return self
        def __exit__(self,*args):return False
        def with_transaction(self,callback):return callback(self)
    session=Session()
    class Collection:
        def __init__(self,name):self.name=name
        def __getattr__(self,method):
            def call(*args,**kwargs):
                used_session=kwargs.pop('session',None)
                calls.append((self.name,method,used_session))
                return getattr(raw[self.name],method)(*args,**kwargs)
            return call
    class Database:
        client=SimpleNamespace(start_session=lambda:session)
        def __getattr__(self,name):return Collection(name)
    db=ModuleType('db');db.db=Database();monkeypatch.setitem(sys.modules,'db',db)
    ap=ModuleType('accounting_routes.ap_payment_service');ap.account_live_balance=lambda *a,**kw:1000;ap.account_label=lambda *a:'Account';ap.list_payment_accounts=lambda:[]
    monkeypatch.setitem(sys.modules,'accounting_routes.ap_payment_service',ap)
    spec=importlib.util.spec_from_file_location('isolated_funding',ROOT/'Backend/inventory/purchase_funding.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    bill={'_id':ObjectId(),'vendor':'SUP-1','vendor_name':'Original supplier','amount':1000,'paid':200,'balance':800,'currency':'GHS',
          'status':'partial','bill_no':'ORIGINAL-1','due_date':'2026-11-10','payment_history':[{'amount':200,'note':'Original payment'}],
          'amount_history':[{'type':'initial_amount','amount':1000}], 'created_at':datetime(2026,10,1)}
    raw.ap_bills.insert_one(deepcopy(bill))
    payload={'totalAmount':150,'paymentType':'credit','paymentSourceId':str(bill['_id']),'paymentDueDate':'2026-12-15','requestId':str(uuid4())}
    doc={'po_number':'PO-TEST-1','supplier_name':'Original supplier','supplier_id':'INV-1','notes':'Extra stock'}
    return raw,module,bill,payload,doc,calls,session


def test_two_purchases_reuse_bill_and_preserve_previous_payments(funding):
    db,module,before,payload,doc,calls,session=funding
    first=module.create_funded_order(doc,payload,{'user_id':'inventory-user','name':'Inventory Officer','role':'inventory'})
    payload={**payload,'requestId':str(uuid4())};second=module.create_funded_order({**doc,'po_number':'PO-TEST-2'},payload,{'user_id':'inventory-user'})
    after=db.ap_bills.find_one()
    assert db.ap_bills.count_documents({})==1 and db.inventory_purchase_orders.count_documents({})==2
    assert (after['amount'],after['paid'],after['balance'])==(1300,200,1100)
    assert after['payment_history']==before['payment_history'] and after['bill_no']==before['bill_no'] and after['due_date']==before['due_date']
    assert after['created_at']==before['created_at'] and after['amount_history'][0]==before['amount_history'][0]
    assert [r['purchase_order_no'] for r in after['amount_history'][1:]]==['PO-TEST-1','PO-TEST-2']
    assert {r['purchase_order_id'] for r in after['amount_history'][1:]}=={first['_id'],second['_id']}
    assert first['funding']['billId']==second['funding']['billId']==str(before['_id'])
    assert all(used is session for collection,method,used in calls if method in ('update_one','insert_one'))
    assert db.withdrawals.count_documents({})==0


def test_retry_same_request_does_not_increase_supplier_twice(funding):
    db,module,before,payload,doc,_,_=funding
    first=module.create_funded_order(doc,payload,{'user_id':'inventory-user'})
    original=deepcopy(db.ap_bills.find_one())
    second=module.create_funded_order(doc,payload,{'user_id':'inventory-user'})
    assert first['_id']==second['_id'] and db.inventory_purchase_orders.count_documents({})==1
    assert db.ap_bills.find_one()==original and db.ap_bills.count_documents({})==1


def test_accounting_amount_addition_rejects_stale_inventory_balance():
    db=mongomock.MongoClient().test
    oid=ObjectId();db.ap_bills.insert_one({'_id':oid,'amount':100,'paid':0,'balance':100,'status':'approved'})
    class ConcurrentBillCollection:
        def find_one(self,query):
            old=db.ap_bills.find_one(query)
            db.ap_bills.update_one(query,{'$set':{'amount':150,'balance':150}})
            return old
        def update_one(self,*args,**kwargs):return db.ap_bills.update_one(*args,**kwargs)
    tree=ast.parse((ROOT/'accounting_routes/ap_bills.py').read_text(encoding='utf-8-sig'))
    functions=[node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name in {'_safe_float','_safe_str','_recalc_status','_append_amount_history_entry','add_amount'}]
    for function in functions:function.decorator_list=[]
    ns={'ObjectId':ObjectId,'datetime':datetime,'request':request,'jsonify':jsonify,'bills_col':ConcurrentBillCollection(),'Any':object,'Dict':dict}
    exec(compile(ast.Module(body=functions,type_ignores=[]),'ap_bills.py','exec'),ns)
    app=Flask(__name__)
    with app.test_request_context(method='POST',data={'amount':'20'}):
        response,status=ns['add_amount'](str(oid))
        assert status==409 and not response.json['ok']
    assert db.ap_bills.find_one() ['amount']==150 and db.ap_bills.find_one()['balance']==150


@pytest.mark.parametrize('concurrent_purchase',[False,True])
def test_accounting_payment_cannot_overwrite_new_inventory_charge(monkeypatch,concurrent_purchase):
    db=mongomock.MongoClient().payment_conflict
    bill_id,account_id=ObjectId(),ObjectId()
    db.ap_bills.insert_one({'_id':bill_id,'vendor':'SUP-1','amount':1000 if concurrent_purchase else 1150,
                            'paid':200,'balance':800 if concurrent_purchase else 950,'status':'partial','currency':'GHS','payment_history':[]})
    db.bank_accounts.insert_one({'_id':account_id,'account_name':'Main bank','account_type':'bank','currency':'GHS'})
    def post_withdrawal(payload):
        withdrawal=db.withdrawals.insert_one({'amount':payload['amount']}).inserted_id
        if concurrent_purchase:
            db.ap_bills.update_one({'_id':bill_id},{'$inc':{'amount':150,'balance':150}})
        return {'ok':True,'withdrawal_id':str(withdrawal)}
    fake_db=ModuleType('db');fake_db.db=db;monkeypatch.setitem(sys.modules,'db',fake_db)
    services=ModuleType('accounting_services');services.post_withdrawal=post_withdrawal;monkeypatch.setitem(sys.modules,'accounting_services',services)
    routing=ModuleType('services.payment_account_routing');routing.confirmed_payment_match=lambda account:{};monkeypatch.setitem(sys.modules,'services.payment_account_routing',routing)
    spec=importlib.util.spec_from_file_location('payment_conflict_service',ROOT/'accounting_routes/ap_payment_service.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    module.account_live_balance=lambda account:5000
    args={'bill_id':str(bill_id),'account_id':str(account_id),'amount':50,'payment_date':datetime(2026,12,1),'method':'Bank','note':'Supplier payment'}
    if concurrent_purchase:
        with pytest.raises(ValueError,match='bill changed'):module.pay_ap_bill(**args)
        assert db.withdrawals.count_documents({})==0
        assert (db.ap_bills.find_one()['amount'],db.ap_bills.find_one()['paid'],db.ap_bills.find_one()['balance'])==(1150,200,950)
    else:
        result=module.pay_ap_bill(**args)
        assert (result['paid'],result['balance'])==(250,900)
        assert db.ap_bills.find_one()['amount']==1150 and db.withdrawals.count_documents({})==1
