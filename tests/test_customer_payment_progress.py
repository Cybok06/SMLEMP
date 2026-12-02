import ast
from copy import deepcopy
from datetime import datetime,timedelta
from pathlib import Path

from bson import ObjectId
from flask import Flask,session,render_template,redirect,url_for,flash
import mongomock
import pytest

from services.customer_payment_progress import payment_progress,product_net_paid

ROOT=Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('total,paid,expected',[(1000,400,40),(1000,0,0),(1000,1000,100),(1000,1500,100),
    (1000,-10,0),(0,0,None),(None,50,None),(-1,10,None),('bad',50,None),('1000','250',25),
    (3,1,33.33),(100000,99999.99,99.99),(100,float('nan'),0)])
def test_payment_progress_bounds_and_unknown_totals(total,paid,expected):
    assert payment_progress(total,paid)==expected


def test_net_payment_is_per_product_and_excludes_susu():
    rows=[{'product_index':0,'payment_type':'PRODUCT','amount':500},
          {'product_index':'0','payment_type':'WITHDRAWAL','amount':100},
          {'product_index':0,'payment_type':'SUSU','amount':1000},
          {'product_index':0,'payment_type':'SUS','amount':1000},
          {'product_index':0,'is_susu':True,'amount':1000},
          {'product_index':0,'payment_type':'WITHDRAWAL','method':'SUSU Withdrawal','amount':1000},
          {'product_index':1,'payment_type':'PRODUCT','amount':200},
          {'product_index':0,'amount':50}]
    assert product_net_paid(rows,0)==450 and product_net_paid(rows,1)==200


def load_functions(filename,names,namespace):
    tree=ast.parse((ROOT/filename).read_text(encoding='utf-8-sig'))
    functions=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names]
    for function in functions:function.decorator_list=[]
    exec(compile(ast.Module(body=functions,type_ignores=[]),filename,'exec'),namespace)
    return namespace


@pytest.fixture
def profile_flow():
    db=mongomock.MongoClient().progress
    cid,agent,manager=ObjectId(),ObjectId(),ObjectId()
    db.customers.insert_one({'_id':cid,'name':'Test Customer','agent_id':str(agent),'status':'payment_ongoing','purchases':[
        {'product':{'name':'Fridge','price':1000,'quantity':1,'total':1000,'status':'active'},'purchase_date':'2020-01-01','end_date':'2020-06-29'},
        {'product':{'name':'TV','price':200,'quantity':1,'total':200,'status':'active'},'purchase_date':'2020-01-01','end_date':'2020-06-29'},
        {'product':{'name':'Unpriced product','quantity':1,'status':'active'},'purchase_date':'bad'}]})
    db.payments.insert_many([{'customer_id':cid,'payment_type':'PRODUCT','product_index':0,'amount':500},
                             {'customer_id':cid,'payment_type':'WITHDRAWAL','product_index':'0','method':'Reversal','amount':100},
                             {'customer_id':cid,'payment_type':'SUSU','amount':5000},
                             {'customer_id':cid,'product_index':1,'amount':150}])
    app=Flask(__name__,template_folder=str(ROOT/'templates'),static_folder=str(ROOT/'static'));app.secret_key='progress-tests'
    app.url_build_error_handlers.append(lambda error,endpoint,values:'#')
    ns={'ObjectId':ObjectId,'datetime':datetime,'timedelta':timedelta,'session':session,'render_template':render_template,
        'customers_collection':db.customers,'payments_collection':db.payments,'undelivered_items_col':db.undelivered_items,
        'payment_progress':payment_progress,'_resolve_product_def':lambda *args:None,'_build_component_catalog':lambda *args:[]}
    load_functions('view.py',{'_can_view_customer_tabs','_manager_id_from_session','_to_float','calculate_progress','customer_tab_products'},ns)
    app.add_url_rule('/products/<customer_id>','products',ns['customer_tab_products'])
    @app.get('/test/signin/<role>')
    def login(role):
        session.clear();session[role+'_id']=str(agent if role=='agent' else manager)
        return 'ok'
    return app,db,cid,ns


@pytest.mark.parametrize('role',['agent','manager','admin','executive'])
def test_product_tab_has_independent_bars_and_does_not_change_data(profile_flow,role):
    app,db,cid,_=profile_flow;client=app.test_client();client.get('/test/signin/'+role)
    before=deepcopy(list(db.customers.find())),deepcopy(list(db.payments.find()))
    response=client.get('/products/'+str(cid));assert response.status_code==200
    html=response.data.decode()
    assert 'Time progress' in html and 'Payment progress' in html
    assert 'data-payment-progress="40.0"' in html and 'data-payment-progress="75.0"' in html
    assert 'GHS 400.00 paid of GHS 1,000.00' in html and '>N/A<' in html
    assert before==(list(db.customers.find()),list(db.payments.find()))


@pytest.mark.parametrize('filename,function_name,role',[('customers.py','customer_profile','manager'),('executive_view_customer.py','executive_customer_profile','executive')])
def test_full_profiles_receive_per_product_payment_percentages(profile_flow,filename,function_name,role):
    app,db,cid,_=profile_flow
    # The full manager profile requires a numeric total on its older debt path.
    db.customers.update_one({'_id':cid},{'$set':{'purchases.2.product.total':0}})
    ns={'ObjectId':ObjectId,'datetime':datetime,'timedelta':timedelta,'session':session,'redirect':redirect,'url_for':url_for,'flash':flash,
        'customers_col':db.customers,'payments_col':db.payments,'users_col':db.users,'receipt_tracking':lambda row:{},
        '_default_payment_product_index':lambda purchases:0,'payment_progress':payment_progress,'product_net_paid':product_net_paid,
        'render_template':lambda template,**values:values}
    load_functions(filename,{function_name},ns)
    with app.test_request_context():
        session[role+'_id']=str(ObjectId())
        result=ns[function_name](str(cid))
    purchases=result['customer']['purchases']
    assert purchases[0]['payment_progress']==40 and purchases[1]['payment_progress']==75
    assert purchases[2]['payment_progress'] is None
