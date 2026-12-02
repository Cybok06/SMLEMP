"""Printer custody tests use an isolated database and the real role decorator."""
import ast
import importlib.util
import json
import sys
import types
from pathlib import Path

import mongomock
import pytest
from bson import ObjectId
from flask import Flask, jsonify, redirect, request, session, url_for
from jinja2 import ChoiceLoader, DictLoader

from services.printer_registry import RegistryError, save_device

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def registry_app(monkeypatch):
    database = mongomock.MongoClient().printer_registry_tests
    for index in json.loads((ROOT/'docs/printer-registry-indexes.json').read_text())['indexes']:
        database[index['collection']].create_index([tuple(key) for key in index['keys']], **index['options'])
    ids = {name: ObjectId() for name in ('admin', 'executive', 'agent', 'second', 'blocked', 'pending', 'manager')}
    for name, oid in ids.items():
        database.users.insert_one({'_id': oid, 'role': 'agent' if name in ('second', 'blocked', 'pending') else name,
                                   'name': name.title(), 'branch': 'Accra',
                                   'login_blocked': name == 'blocked', 'agent_approval_status': 'pending' if name == 'pending' else 'approved'})
    def identity():
        return {'is_authenticated': bool(session.get('role')), 'role': session.get('role'),
                'user_id': session.get('user_id', str(ids['executive'])), 'name': 'Executive', 'is_main_admin': False}
    tree = ast.parse((ROOT/'login.py').read_text(encoding='utf-8-sig'))
    decorator = next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='role_required')
    namespace = dict(get_current_identity=identity,request=request,jsonify=jsonify,redirect=redirect,url_for=url_for)
    exec(compile(ast.Module(body=[decorator],type_ignores=[]),'login.py','exec'),namespace)
    fake_login=types.ModuleType('login');fake_login.get_current_identity=identity;fake_login.role_required=namespace['role_required']
    fake_db=types.ModuleType('db');fake_db.db=database
    monkeypatch.setitem(sys.modules,'login',fake_login);monkeypatch.setitem(sys.modules,'db',fake_db)
    spec=importlib.util.spec_from_file_location('_printer_devices_test',ROOT/'routes/printer_devices.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    app=Flask(__name__,template_folder=str(ROOT/'templates'),static_folder=str(ROOT/'static'))
    app.secret_key='printer-registry-test';app.testing=True;app.register_blueprint(module.printer_devices_bp)
    app.add_url_rule('/login','login.login',lambda:'sign in')
    app.jinja_loader=ChoiceLoader([DictLoader({'executive_sidebar.html':'<nav>Executive</nav>','admin_sidebar.html':'<nav>Admin</nav>'}),app.jinja_loader])
    @app.get('/_signin/<role>')
    def signin(role):
        session.clear();session.update(role=role,user_id=str(ids.get(role,ids['executive'])),printer_devices_csrf='csrf')
        return 'ok'
    client=app.test_client();client.get('/_signin/executive')
    return app,client,database,ids


def create(client, **fields):
    return client.post('/api/printer-devices',json={'display_name':'Accra printer 01','asset_tag':'SL-P001',**fields},headers={'X-Printer-Devices-CSRF':'csrf'})


def update(client, device, **fields):
    return client.patch('/api/printer-devices/'+device['id'],json={'revision':device['revision'],**fields},headers={'X-Printer-Devices-CSRF':'csrf'})


@pytest.mark.parametrize('role,allowed',[('admin',True),('executive',True),('agent',False),('manager',False),('inventory',False),('hr',False),('customer_support',False),('accounting',False)])
def test_register_authorization(registry_app,role,allowed):
    _,client,db,_=registry_app;client.get('/_signin/'+role)
    for path in ['/printers','/printer-devices','/api/printer-devices','/api/printer-devices/agents','/api/printer-devices/bluetooth-exclusions']:
        assert client.get(path).status_code==(200 if allowed else 403)
    assert create(client).status_code==(201 if allowed else 403)
    if not allowed:assert db.printer_devices.count_documents({})==0


def test_anonymous_api_and_csrf(registry_app):
    app,client,db,_=registry_app
    assert client.post('/api/printer-devices',json={}).status_code==403
    assert client.post('/api/printer-devices',json={},headers={'X-Printer-Devices-CSRF':'wrong'}).status_code==403
    with client.session_transaction() as state:state.clear()
    assert client.get('/printer-devices').status_code==302
    assert client.get('/api/printer-devices').status_code==401
    assert db.printer_devices.count_documents({})==0


def test_agent_search_supports_phone_without_returning_private_fields(registry_app):
    _,client,db,ids=registry_app
    db.users.update_one({'_id':ids['agent']},{'$set':{'phone':'0247913723','password':'private-hash'}})
    rows=client.get('/api/printer-devices/agents?q=0247913723').json['agents']
    assert len(rows)==1 and rows[0]['id']==str(ids['agent']) and rows[0]['phone']=='0247913723'
    assert 'password' not in rows[0]


def test_register_assign_return_and_history_without_payment_effects(registry_app):
    _,client,db,ids=registry_app
    result=create(client,bluetooth_name='PT280A_TEST',mac_address='aabbccddeeff',serial_number='SERIAL-TEST',agent_id=str(ids['agent']))
    assert result.status_code==201,result.json
    device=result.json['device'];assert device['mac_address']=='AA:BB:CC:DD:EE:FF'
    assert device['assigned_agent']['name']=='Agent';assert device['identifier_source']=='Manually provided'
    response=update(client,device,agent_id='',handover_note='Collected for handover.')
    assert response.status_code==200
    device=response.json['device'];assert device['agent_id']=='';assert device['assigned_agent'] is None
    response=update(client,device,agent_id=str(ids['second']));assert response.status_code==200
    history=client.get('/api/printer-devices/'+device['id']+'/history').json['history']
    assert [event['action'] for event in history]==['assigned','returned','registered']
    assert history[1]['note']=='Collected for handover.'
    assert history[0]['actor']['id']==str(ids['executive'])
    assert db.printer_access.count_documents({})==0
    assert db.payments.count_documents({})==0
    assert db.printer_devices.find_one()['agent_id']==str(ids['second'])


@pytest.mark.parametrize('field,value,duplicate',[
    ('bluetooth_name','PT280A_Test','pt280a_test'),('mac_address','aa-bb-cc-dd-ee-ff','AABBCCDDEEFF'),
    ('serial_number','Serial-01','serial-01'),('asset_tag','SL-001',' sl-001 '),
])
def test_normalized_identifiers_are_unique(registry_app,field,value,duplicate):
    _,client,db,_=registry_app
    assert create(client,**{field:value}).status_code==201
    body={'asset_tag':'SL-P002',field:duplicate}
    assert create(client,**body).status_code==409
    assert db.printer_devices.count_documents({})==1


def test_one_printer_per_agent_and_failed_reassignment_preserves_custody(registry_app):
    _,client,db,ids=registry_app
    first=create(client,agent_id=str(ids['agent'])).json['device']
    second=create(client,asset_tag='SL-P002',agent_id=str(ids['second'])).json['device']
    before=db.printer_devices.find_one({'_id':ObjectId(first['id'])})
    assert update(client,first,agent_id=str(ids['second'])).status_code==409
    assert db.printer_devices.find_one({'_id':ObjectId(first['id'])})==before
    assert create(client,asset_tag='SL-P003',agent_id=str(ids['agent'])).status_code==409
    response=update(client,first,agent_id='');assert response.status_code==200
    response=update(client,second,agent_id=str(ids['agent']));assert response.status_code==200
    history=client.get('/api/printer-devices/'+second['id']+'/history').json['history']
    assert history[0]['action']=='reassigned'


def test_stale_edits_cannot_overwrite_history_or_identifiers(registry_app):
    _,client,db,_=registry_app
    device=create(client).json['device']
    assert update(client,device,notes='Fresh update').status_code==200
    assert update(client,device,notes='Stale update').status_code==409
    doc=db.printer_devices.find_one();assert doc['notes']=='Fresh update';assert len(doc['history'])==2


@pytest.mark.parametrize('fields',[
    {'asset_tag':''},{'mac_address':'not a MAC'},{'display_name':''},{'display_name':123},
    {'state':'fake'},{'notes':'x'*1001},{'history':[]},{'agent_id':None},
])
def test_invalid_values_are_rejected(registry_app,fields):
    _,client,db,_=registry_app
    assert create(client,**fields).status_code==400
    assert db.printer_devices.count_documents({})==0


@pytest.mark.parametrize('key',['blocked','pending','manager'])
def test_invalid_agent_assignment_rejected(registry_app,key):
    _,client,_,ids=registry_app
    assert create(client,agent_id=str(ids[key])).status_code==400


def test_maintenance_retirement_and_identifier_release(registry_app):
    _,client,db,ids=registry_app
    first=create(client,serial_number='SERIAL-01',agent_id=str(ids['agent'])).json['device']
    assert update(client,first,state='maintenance').status_code==400
    result=update(client,first,state='maintenance',agent_id='',serial_number='')
    assert result.status_code==200
    first=result.json['device']
    assert 'serial_number_key' not in db.printer_devices.find_one()
    assert create(client,asset_tag='SL-P002',serial_number='SERIAL-01').status_code==201
    assert update(client,first,state='retired').status_code==200
    first=client.get('/api/printer-devices?state=retired').json['devices'][0]
    assert update(client,first,agent_id=str(ids['agent'])).status_code==400
    assert client.delete('/api/printer-devices/'+first['id']).status_code==403


def test_paging_search_filters_and_agent_availability(registry_app):
    _,client,db,ids=registry_app
    for i in range(27):
        assert create(client,display_name=f'Fleet {i:02}',asset_tag=f'SL-{i:03}').status_code==201
    one=client.get('/api/printer-devices').json
    assert len(one['devices'])==25 and one['next_cursor'];assert one['summary']['available']==27
    two=client.get('/api/printer-devices?after='+one['next_cursor']).json
    assert len(two['devices'])==2
    device=one['devices'][0]
    assert update(client,device,agent_id=str(ids['agent']),mac_address='AABBCCDDEEFF').status_code==200
    assert client.get('/api/printer-devices?q=aa-bb-cc-dd-ee-ff').json['devices'][0]['id']==device['id']
    assert len(client.get('/api/printer-devices?custody=assigned&q=Agent').json['devices'])==1
    agents=client.get('/api/printer-devices/agents').json['agents']
    assert {a['id'] for a in agents}=={str(ids['agent']),str(ids['second'])}
    assert next(a for a in agents if a['id']==str(ids['agent']))['printer_id']==device['id']
    assert client.get('/api/printer-devices?after=bad').status_code==400


def test_missing_indexes_fail_closed_without_silent_duplicate_risk(registry_app):
    _,client,db,_=registry_app
    db.printer_devices.drop_indexes()
    assert create(client).status_code==503
    assert db.printer_devices.count_documents({})==0


def test_concurrent_assignments_and_audit_are_atomic(registry_app):
    from concurrent.futures import ThreadPoolExecutor
    _,_,database,ids=registry_app
    actor={'id':str(ids['executive']),'name':'Executive','role':'executive'}
    def register(number):
        try:
            save_device(database,{'display_name':f'Printer {number}','asset_tag':f'P-{number}','agent_id':str(ids['agent'])},actor)
            return 201
        except RegistryError as error:
            return error.status
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(register,[1,2]))==[201,409]
    assert database.printer_devices.count_documents({})==1
    assert len(database.printer_devices.find_one()['history'])==1


def test_browser_name_source_is_recorded_preserved_and_reset_after_edit(registry_app):
    _,client,database,_=registry_app
    result=create(client,asset_tag='',display_name='DETECTED_TEST',bluetooth_name='DETECTED_TEST',
                  bluetooth_detection={'name':'DETECTED_TEST'})
    assert result.status_code==201
    device=result.json['device']
    assert device['bluetooth_name_source']=='Browser Bluetooth selection (client-reported)'
    saved=database.printer_devices.find_one()
    assert 'device_id' not in saved and 'bluetooth_detection' not in saved
    result=update(client,device,notes='Metadata edit')
    device=result.json['device']
    assert device['bluetooth_name_source']=='Browser Bluetooth selection (client-reported)'
    device=update(client,device,bluetooth_name='MANUAL_EDIT').json['device']
    assert device['bluetooth_name_source']=='Manually provided'
    history=client.get('/api/printer-devices/'+device['id']+'/history').json['history']
    assert history[0]['changes']['bluetooth_name_source']['to']=='Manually provided'


@pytest.mark.parametrize('detection',[None,{},True,{'name':''},{'name':'DIFFERENT'},{'name':'BLE_NAME','mac':'invented'}])
def test_detection_requires_matching_nonempty_name_without_extra_claims(registry_app,detection):
    _,client,database,_=registry_app
    result=create(client,bluetooth_name='BLE_NAME',bluetooth_detection=detection)
    assert result.status_code==400
    assert database.printer_devices.count_documents({})==0


def test_printer_status_and_filters_preserve_custody(registry_app):
    _,client,db,ids=registry_app
    device=create(client,agent_id=str(ids['agent'])).json['device']
    assert device['printer_status']=='working'
    result=update(client,device,printer_status='faulty');assert result.status_code==200
    faulty=result.json['device'];assert faulty['agent_id']==str(ids['agent'])
    assert client.get('/api/printer-devices?printer_status=faulty&q=Accra').json['devices'][0]['id']==device['id']
    summary=client.get('/api/printer-devices').json['summary']
    assert summary['faulty']==1 and summary['assigned']==1 and summary['available']==0
    assert update(client,faulty,printer_status='broken').status_code==400
    assert client.get('/api/printer-devices?printer_status=broken').status_code==400
    returned=update(client,faulty,agent_id='').json['device']
    assert client.get('/api/printer-devices').json['summary']['available']==0
    assert update(client,returned,printer_status='working').status_code==200
    assert client.get('/api/printer-devices').json['summary']['available']==1
    # Old records without this field still have a meaningful status.
    db.printer_devices.update_one({'_id':ObjectId(device['id'])},{'$unset':{'printer_status':''},'$set':{'state':'maintenance'}})
    assert client.get('/api/printer-devices?printer_status=faulty').json['devices'][0]['printer_status']=='faulty'


def test_soft_delete_audit_release_and_restore_without_reassigning_agent(registry_app):
    _,client,db,ids=registry_app
    device=create(client,agent_id=str(ids['agent']),notes='Keep original note',serial_number='KEEP-01').json['device']
    headers={'X-Printer-Devices-CSRF':'csrf'}
    deleted=client.delete('/api/printer-devices/'+device['id'],json={'revision':device['revision']},headers=headers)
    assert deleted.status_code==200
    archived=deleted.json['device'];assert archived['deleted_by']=={'id':str(ids['executive']),'name':'Executive','role':'executive'}
    assert archived['deleted_at'] and archived['deleted_assignment']['agent']['id']==str(ids['agent'])
    assert archived['notes']=='Keep original note' and archived['serial_number']=='KEEP-01'
    assert archived['agent_id']=='' and archived['assigned_agent'] is None
    listing=client.get('/api/printer-devices').json
    assert not listing['devices'] and listing['summary']['total']==0 and listing['summary']['assigned']==0 and listing['summary']['deleted']==1
    assert client.get('/api/printer-devices?view=deleted&q=Executive').json['devices'][0]['id']==device['id']
    assert update(client,archived,display_name='Cannot edit deleted').status_code==404
    assert create(client).status_code==409 # Deleted identifiers are reserved for restore.
    assert create(client,asset_tag='OTHER',agent_id=str(ids['agent'])).status_code==201
    assert client.delete('/api/printer-devices/'+device['id'],json={'revision':archived['revision']},headers=headers).status_code==404
    restored=client.post('/api/printer-devices/'+device['id']+'/restore',json={'revision':archived['revision']},headers=headers)
    assert restored.status_code==200 and restored.json['device']['agent_id']=='' and restored.json['device']['deleted_at'] is None
    assert client.get('/api/printer-devices').json['summary']['total']==2
    assert client.get('/api/printer-devices').json['summary']['assigned']==1
    history=client.get('/api/printer-devices/'+device['id']+'/history').json['history']
    assert [event['action'] for event in history]==['restored','deleted','registered']
    assert history[1]['actor']['id']==str(ids['executive']) and history[1]['from_agent']['id']==str(ids['agent'])
    assert db.printer_devices.count_documents({})==2 and db.payments.count_documents({})==0


def test_delete_restore_csrf_roles_revision_and_actor_cannot_be_spoofed(registry_app):
    _,client,db,ids=registry_app;device=create(client).json['device'];path='/api/printer-devices/'+device['id']
    headers={'X-Printer-Devices-CSRF':'csrf'}
    assert client.delete(path,json={'revision':1}).status_code==403
    assert client.delete(path,json={'revision':0},headers=headers).status_code==409
    assert client.delete(path,json={'revision':1,'deleted_by':{'name':'Fake'}},headers=headers).status_code==400
    for role in ('agent','manager','inventory','hr'):
        client.get('/_signin/'+role)
        assert client.delete(path,json={'revision':1},headers=headers).status_code==403
        assert client.post(path+'/restore',json={'revision':1},headers=headers).status_code==403
    client.get('/_signin/executive')
    archived=client.delete(path,json={'revision':1},headers=headers).json['device']
    assert client.post(path+'/restore',json={'revision':1},headers=headers).status_code==409
    assert client.post(path+'/restore',json={'revision':archived['revision']}).status_code==403
    assert db.printer_devices.find_one()['deleted_by']['name']=='Executive'


def test_bluetooth_exclusions_cover_whole_register_and_deleted_printers(registry_app):
    _,client,db,_=registry_app
    for number in range(32):
        assert create(client,asset_tag=f'ASSET-{number}',bluetooth_name=f'BLE-{number:02}').status_code==201
    first=client.get('/api/printer-devices').json['devices'][0]
    assert client.delete('/api/printer-devices/'+first['id'],json={'revision':first['revision']},headers={'X-Printer-Devices-CSRF':'csrf'}).status_code==200
    names=client.get('/api/printer-devices/bluetooth-exclusions').json['names']
    assert len(names)==32 and 'BLE-00' in names and 'BLE-31' in names
    html=client.get('/printers').data.decode()
    assert 'BLE-00' in html and 'BLE-31' in html
    assert client.get('/api/printer-devices?printer_status=faulty').json['devices']==[]
    assert len(client.get('/api/printer-devices/bluetooth-exclusions').json['names'])==32
