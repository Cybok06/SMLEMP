from copy import deepcopy
from datetime import datetime
import importlib.util
from pathlib import Path
import sys
import types
from unittest.mock import patch

from bson import ObjectId
from flask import Flask
import mongomock
import pytest


@pytest.fixture
def worksheet_flow(monkeypatch, tmp_path):
    database = mongomock.MongoClient().crm
    admin, executive, agent, manager, customer = [ObjectId() for _ in range(5)]
    database.users.insert_many([
        {'_id': admin, 'name': 'Audit Admin', 'role': 'admin', 'branch': 'Makola'},
        {'_id': executive, 'name': 'Executive One', 'role': 'executive'},
        {'_id': agent, 'name': 'Agent One', 'role': 'agent', 'manager_id': manager, 'branch': 'Makola'},
        {'_id': manager, 'name': 'Manager One', 'role': 'manager', 'branch': 'Makola'},
    ])
    database.customers.insert_one({'_id': customer, 'name': 'Ama Customer', 'agent_id': str(agent),
        'manager_id': manager, 'phone_number': '0241234567', 'purchases': [
            {'product': {'name': 'Television', 'total': 1000, 'status': 'active'}},
            {'product': {'name': 'Blender', 'total': 100, 'status': 'completed'}},
            {'product': {'name': 'Fan', 'total': 200, 'status': 'closed'}},
        ]})
    database.payments.insert_one({'_id': ObjectId(), 'customer_id': customer, 'agent_id': str(agent),
        'product_index': 0, 'payment_type': 'PRODUCT', 'amount': 900, 'date': '2026-12-01'})
    fake_db = types.ModuleType('db'); fake_db.db = database
    monkeypatch.chdir(tmp_path)  # Existing export directory initialization stays inside the fixture.
    root = Path(__file__).resolve().parents[1]
    with patch.dict(sys.modules, {'db': fake_db}):
        spec = importlib.util.spec_from_file_location('_worksheet_routes', root / 'routes/executive_auditing.py')
        routes = importlib.util.module_from_spec(spec); spec.loader.exec_module(routes)
        monkeypatch.setattr(routes, '_payments_stats', lambda *args: {'total_amount': 900, 'count': 1, 'min_date': None, 'max_date': None})
        monkeypatch.setattr(routes, '_payments_list', lambda *args: list(database.payments.find()))
        app = Flask(__name__, template_folder=str(root / 'templates'), static_folder=str(root / 'static'))
        app.secret_key = 'worksheet-tests'; app.testing = True
        app.jinja_env.filters['format_money'] = lambda value: f'{float(value or 0):,.2f}'
        app.url_build_error_handlers.append(lambda error, endpoint, values: '/_unused/' + endpoint)
        app.register_blueprint(routes.executive_auditing_bp)
        @app.get('/_signin/<role>')
        def signin(role):
            from flask import session
            session.clear()
            if role != 'anonymous':
                key = {'admin': admin, 'executive': executive, 'agent': agent, 'manager': manager}[role]
                session[role + '_id'] = str(key)
            return 'ok'
        client = app.test_client(); client.get('/_signin/admin')
        yield client, database, routes, str(agent), str(customer)


def open_table(flow, extra=''):
    client, _, routes, agent, _ = flow
    response = client.get('/executive/auditing/statement/table?agent_id=' + agent + extra)
    assert response.status_code == 200, response.data
    # Read the same token the browser receives, without depending on HTML parsing packages.
    import re
    token = re.search(r'data-token="([^"]+)"', response.text).group(1)
    with client.session_transaction() as state:
        csrf = state['agent_audit_table_csrf']
    return token, csrf, response


def save(flow, token, csrf, rows=None):
    client, _, _, _, customer = flow
    return client.post('/executive/auditing/statement/table/logs', json={
        'token': token, 'rows': rows if rows is not None else [
            {'customer_id': customer, 'product_index': 0, 'card_amount': '1000.00', 'remarks': 'Receipt verified.'}]},
        headers={'X-Agent-Audit-CSRF': csrf})


def test_table_renders_workbook_card_groups_and_native_new_tab(worksheet_flow):
    client, database, _, agent, _ = worksheet_flow
    _, _, response = open_table(worksheet_flow)
    assert 'text/html' in response.content_type
    assert 'Content-Disposition' not in response.headers
    assert response.headers['Cache-Control'] == 'private, no-store'
    for label in ('Ongoing cards', 'Completed cards', 'Closed cards', 'Television', 'Blender', 'Fan', 'Automatic saving is on'):
        assert label in response.text
    page = client.get('/executive/auditing')
    assert page.status_code == 200
    assert 'Start Audit' in page.text
    assert 'target="_blank"' in page.text
    assert 'Export PDF' not in page.text and 'Export Excel' not in page.text
    assert 'exportProgressModal' not in page.text
    assert 'Saved Agent Audits' in page.text
    assert "startExport('excel')" not in page.text
    assert database.agent_card_audit_logs.count_documents({}) == 0


def test_log_preserves_snapshot_actor_time_and_does_not_change_balances(worksheet_flow):
    client, database, _, agent, customer = worksheet_flow
    before = deepcopy(list(database.customers.find())), deepcopy(list(database.payments.find()))
    token, csrf, _ = open_table(worksheet_flow)
    response = save(worksheet_flow, token, csrf)
    assert response.status_code == 200, response.json
    log = database.agent_card_audit_logs.find_one({})
    assert log['operator_name'] == 'Audit Admin' and log['operator_role'] == 'admin'
    assert isinstance(log['saved_at'], datetime)
    assert log['rows'][0]['app_cents'] == 90000
    assert log['rows'][0]['card_cents'] == 100000
    assert log['rows'][0]['difference_cents'] == 10000
    assert before == (list(database.customers.find()), list(database.payments.find()))
    assert save(worksheet_flow, token, csrf).json['log_id'] == response.json['log_id']
    assert database.agent_card_audit_logs.count_documents({}) == 1
    saved = client.get(response.json['url'])
    assert 'Audit Admin' in saved.text and 'Read only' in saved.text and 'GMT' in saved.text
    assert 'Receipt verified.' in saved.text
    assert 'View saved' not in saved.text  # It is the immutable record, not another editor.


def test_zero_notes_and_signed_differences_are_distinct(worksheet_flow):
    client, database, _, _, customer = worksheet_flow
    token, csrf, _ = open_table(worksheet_flow)
    response = save(worksheet_flow, token, csrf, [
        {'customer_id': customer, 'product_index': 0, 'card_amount': '0', 'remarks': ''},
        {'customer_id': customer, 'product_index': 1, 'card_amount': '', 'remarks': '<script>alert(1)</script>'},
    ])
    assert response.status_code == 200
    log = database.agent_card_audit_logs.find_one({})
    assert log['rows'][0]['difference_cents'] == -90000
    assert log['rows'][1]['card_cents'] is None and log['rows'][1]['difference_cents'] is None
    assert log['audited_count'] == 1 and log['row_count'] == 2
    html = client.get(response.json['url']).text
    assert '<script>alert(1)</script>' not in html and '&lt;script&gt;' in html


@pytest.mark.parametrize('amount', ['-1', 'NaN', 'Infinity', '1.001', '1000000001', [], 12])
def test_invalid_amounts_rejected(worksheet_flow, amount):
    _, database, _, _, customer = worksheet_flow
    token, csrf, _ = open_table(worksheet_flow)
    assert save(worksheet_flow, token, csrf, [{'customer_id': customer, 'product_index': 0, 'card_amount': amount}]).status_code == 400
    assert database.agent_card_audit_logs.count_documents({}) == 0


def test_foreign_duplicates_empty_rows_and_stale_source_are_rejected(worksheet_flow):
    _, database, _, _, customer = worksheet_flow
    token, csrf, _ = open_table(worksheet_flow)
    assert save(worksheet_flow, token, csrf, []).status_code == 400
    foreign = {'customer_id': str(ObjectId()), 'product_index': 0, 'card_amount': '100'}
    assert save(worksheet_flow, token, csrf, [foreign]).status_code == 400
    row = {'customer_id': customer, 'product_index': 0, 'card_amount': '100'}
    assert save(worksheet_flow, token, csrf, [row, row]).status_code == 400
    database.payments.update_one({}, {'$set': {'amount': 950}})
    assert save(worksheet_flow, token, csrf).status_code == 409
    assert database.agent_card_audit_logs.count_documents({}) == 0


@pytest.mark.parametrize('role,allowed', [('admin', True), ('executive', True), ('agent', False), ('manager', False), ('anonymous', False)])
def test_access_scope(worksheet_flow, role, allowed):
    client, _, _, agent, _ = worksheet_flow
    client.get('/_signin/' + role)
    response = client.get('/executive/auditing/statement/table?agent_id=' + agent)
    assert (response.status_code == 200) == allowed
    if not allowed:
        assert client.post('/executive/auditing/statement/table/logs', json={}).status_code == 401


def test_csrf_signed_token_and_operator_binding(worksheet_flow):
    client, database, _, _, _ = worksheet_flow
    token, csrf, _ = open_table(worksheet_flow)
    assert save(worksheet_flow, token, 'wrong').status_code == 403
    assert save(worksheet_flow, token + 'tampered', csrf).status_code == 409
    client.get('/_signin/executive')
    _, other_csrf, _ = open_table(worksheet_flow)
    assert save(worksheet_flow, token, other_csrf).status_code == 403
    assert database.agent_card_audit_logs.count_documents({}) == 0


@pytest.mark.parametrize('extra', ['&range=invalid', '&range=custom', '&range=custom&start=2026-12-03&end=2026-12-01'])
def test_invalid_periods(worksheet_flow, extra):
    client, _, _, agent, _ = worksheet_flow
    assert client.get('/executive/auditing/statement/table?agent_id=' + agent + extra).status_code == 400



def test_saved_audits_connected_main_page_search_and_pagination(worksheet_flow):
    client, database, _, agent, _ = worksheet_flow
    token, csrf, _ = open_table(worksheet_flow, '&range=custom&start=2026-12-01&end=2026-12-10')
    result = save(worksheet_flow, token, csrf)
    assert result.status_code == 200
    log = database.agent_card_audit_logs.find_one({})
    assert log['range'] == 'custom' and log['start'] == '2026-12-01' and log['end'] == '2026-12-10'
    page = client.get('/executive/auditing')
    assert result.json['url'] in page.text
    assert 'Agent One' in page.text and 'Audit Admin' in page.text
    assert 'Custom (2026-12-01 to 2026-12-10)' in page.text
    assert 'Open Audit' in page.text
    assert result.json['url'] in client.get('/executive/auditing?audit_search=Makola').text
    assert result.json['url'] not in client.get('/executive/auditing?audit_search=nonexistent').text
    for index in range(21):
        copy = deepcopy(log); copy['_id'] = 'historical-' + str(index)
        database.agent_card_audit_logs.insert_one(copy)
    page = client.get('/executive/auditing')
    assert 'Page 1 of 2' in page.text
    assert 'Page 2 of 2' in client.get('/executive/auditing?audit_page=2').text
    assert client.get('/executive/auditing?audit_page=invalid').status_code == 200



def test_autosave_updates_one_audit_and_customer_history_preserves_corrections(worksheet_flow):
    client, database, _, agent, customer = worksheet_flow
    token, csrf, _ = open_table(worksheet_flow)
    def auto(amount, revision, note='Physical card checked.'):
        return client.post('/executive/auditing/statement/table/logs', json={'token': token, 'autosave': True,
            'revision': revision, 'rows': [{'customer_id': customer, 'product_index': 0, 'card_amount': amount, 'remarks': note}]},
            headers={'X-Agent-Audit-CSRF': csrf})
    first = auto('1000', 0)
    assert first.status_code == 200 and first.json['revision'] == 1
    assert auto('1000', 0).json['revision'] == 1  # Lost response retry.
    second = auto('1050', 1, 'Corrected card total.')
    assert second.status_code == 200 and second.json['revision'] == 2
    assert auto('1060', 1).status_code == 409
    assert database.agent_card_audit_logs.count_documents({}) == 1
    log = database.agent_card_audit_logs.find_one({})
    assert log['history'][0]['card_cents'] == 100000
    assert log['rows'][0]['card_cents'] == 105000
    assert log['rows'][0]['app_cents'] == 90000
    database.payments.update_one({}, {'$set': {'amount': 980}})
    response = client.get(f'/executive/auditing/customer/{customer}/audits')
    assert response.status_code == 200
    for value in ('1,000.00', '1,050.00', '900.00', 'Audit Admin', 'GMT', 'Television'):
        assert value in response.text
    assert '980.00' not in response.text
    client.get('/_signin/agent')
    response = client.get(f'/executive/auditing/customer/{customer}/audits')
    assert response.status_code == 200 and 'Open audit' not in response.text
    database.customers.update_one({}, {'$set': {'agent_id': str(ObjectId())}})
    assert client.get(f'/executive/auditing/customer/{customer}/audits').status_code == 403
    client.get('/_signin/anonymous')
    assert client.get(f'/executive/auditing/customer/{customer}/audits').status_code == 401
