from copy import deepcopy
import importlib.util
from pathlib import Path
import sys
import types
from unittest.mock import patch

from bson import ObjectId
from flask import Blueprint, session
import pytest

from test_agent_audit_worksheet import worksheet_flow


def record_debt(flow, **changes):
    client, _, _, agent, customer = flow
    data = {'subject_role': 'agent', 'subject_id': agent, 'issue_type': "Customer's Debt",
        'customer_id': customer, 'description': 'Customer collections missing from remittance',
        'incident_date': '2026-12-17', 'amount_lost': '1000.00', 'amount_paid': '100.00'}
    data.update(changes)
    return client.post('/executive/auditing/new', data=data)


def test_customer_debt_links_profile_and_preserves_contributions(worksheet_flow):
    client, database, _, agent, customer = worksheet_flow
    before = deepcopy(list(database.payments.find())), deepcopy(list(database.customers.find()))
    assert record_debt(worksheet_flow).status_code == 302
    debt = database.executive_audits.find_one({})
    assert debt['customer_id'] == customer and debt['subject_id'] == agent
    assert debt['customer_name'] == 'Ama Customer'
    assert debt['amount_left'] == 900 and debt['recorded_by_name'] == 'Audit Admin'
    history = client.get(f'/executive/auditing/customer/{customer}/audits')
    assert '1,000.00' in history.text and '100.00' in history.text and 'Audit Admin' in history.text
    client.post('/executive/auditing/update_paid', data={'audit_id': str(debt['_id']), 'update_field': 'paid', 'amount_value': '400'})
    debt = database.executive_audits.find_one({})
    assert debt['amount_paid'] == 400 and debt['amount_left'] == 600
    assert len(debt['repayment_history']) == 2
    assert '400.00' in client.get(f'/executive/auditing/customer/{customer}/audits').text
    assert before == (list(database.payments.find()), list(database.customers.find()))


@pytest.mark.parametrize('changes', [
    {'customer_id': str(ObjectId())}, {'customer_id': ''}, {'subject_role': 'manager'},
    {'amount_paid': '1001'}, {'amount_lost': 'NaN'}, {'amount_lost': '1.001'},
    {'incident_date': 'invalid'}, {'issue_type': 'invalid'},
])
def test_invalid_link_and_amount_rejected(worksheet_flow, changes):
    _, database, *_ = worksheet_flow
    record_debt(worksheet_flow, **changes)
    assert database.executive_audits.count_documents({}) == 0


def test_customer_search_is_agent_bound_searchable_and_paginated(worksheet_flow):
    client, database, _, agent, customer = worksheet_flow
    database.customers.insert_one({'_id': ObjectId(), 'agent_id': str(ObjectId()), 'name': 'Foreign Customer'})
    url = f'/executive/auditing/agent-customers?agent_id={agent}'
    assert client.get(url + '&q=Ama').json['results'][0]['id'] == customer
    assert client.get(url + '&q=0241234567').json['results'][0]['id'] == customer
    assert client.get(url + '&q=Foreign').json['results'] == []
    for index in range(25):
        database.customers.insert_one({'_id': ObjectId(), 'agent_id': agent, 'name': f'Customer {index}'})
    assert len(client.get(url).json['results']) == 20
    assert client.get(url).json['pagination']['more']
    assert len(client.get(url + '&page=2').json['results']) == 6
    client.get('/_signin/agent')
    assert client.get(url).status_code == 401


def test_existing_audit_types_still_work_without_customer(worksheet_flow):
    _, database, *_ = worksheet_flow
    record_debt(worksheet_flow, issue_type='Theft', customer_id='')
    record_debt(worksheet_flow, issue_type='Lost Item', customer_id='')
    assert database.executive_audits.count_documents({}) == 2
    assert all(row.get('customer_id') is None for row in database.executive_audits.find())


def test_hr_debts_read_same_audit_records_with_live_updates(worksheet_flow):
    client, database, _, agent, _ = worksheet_flow
    record_debt(worksheet_flow)
    database.users.update_one({'_id': ObjectId(agent)}, {'$set': {'debts': [{'_id': ObjectId(), 'description': 'Existing HR debt', 'total_amount': 20, 'amount_paid': 5}]}})
    fake_db = types.ModuleType('db'); fake_db.db = database
    fake_hr = types.ModuleType('hr_backend.hr_dashboard')
    fake_hr.hr_bp = Blueprint('hr', __name__, url_prefix='/hr')
    fake_hr._hr_access_guard = lambda: bool(session.get('admin_id'))
    fake_scope = types.ModuleType('services.manager_suite_scope'); fake_scope.scoped_db = lambda value: value
    path = Path(__file__).resolve().parents[1] / 'hr_backend/hr_assets_debts.py'
    with patch.dict(sys.modules, {'db': fake_db, 'hr_backend.hr_dashboard': fake_hr, 'services.manager_suite_scope': fake_scope}):
        spec = importlib.util.spec_from_file_location('_hr_debt_test', path)
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        from flask import Flask
        app = Flask(__name__); app.secret_key = 'hr-test'; app.register_blueprint(fake_hr.hr_bp)
        hr_client = app.test_client()
        with hr_client.session_transaction() as state:
            state['admin_id'] = 'test'
        response = hr_client.get(f'/hr/employee/{agent}/assets_debts')
        assert response.status_code == 200
        assert len(response.json['debts']) == 2
        audit_debt = next(row for row in response.json['debts'] if row.get('source') == 'audit')
        assert audit_debt['total_amount'] == 1000 and audit_debt['amount_paid'] == 100
        assert audit_debt['customer_name'] == 'Ama Customer'
        debt = database.executive_audits.find_one({})
        client.post('/executive/auditing/update_paid', data={'audit_id': str(debt['_id']), 'amount_value': '300', 'update_field': 'paid'})
        updated = hr_client.get(f'/hr/employee/{agent}/assets_debts').json['debts']
        assert next(row for row in updated if row.get('source') == 'audit')['amount_paid'] == 300
        assert len(database.users.find_one({'_id': ObjectId(agent)})['debts']) == 1


def test_manager_hr_cannot_read_foreign_audit_debts():
    import mongomock
    from flask import Flask
    from services.manager_suite_scope import scoped_db
    database = mongomock.MongoClient().branch_test
    manager, other_manager, agent, other_agent = [ObjectId() for _ in range(4)]
    database.users.insert_many([
        {'_id': manager, 'role': 'manager', 'branch': 'Accra'},
        {'_id': other_manager, 'role': 'manager', 'branch': 'Kumasi'},
        {'_id': agent, 'role': 'agent', 'manager_id': str(manager)},
        {'_id': other_agent, 'role': 'agent', 'manager_id': str(other_manager)},
    ])
    local = database.executive_audits.insert_one({'subject_id': str(agent), 'amount_lost': 100}).inserted_id
    foreign = database.executive_audits.insert_one({'subject_id': str(other_agent), 'amount_lost': 999}).inserted_id
    fake_login = types.ModuleType('login')
    fake_login.get_current_identity = lambda: {'is_authenticated': True, 'role': 'manager', 'user_id': str(manager)}
    with patch.dict(sys.modules, {'login': fake_login}):
        with Flask(__name__).test_request_context('/hr/employee/test/assets_debts'):
            scoped = scoped_db(database)
            assert scoped.executive_audits.find_one({'_id': local})
            assert not scoped.executive_audits.find_one({'_id': foreign})
