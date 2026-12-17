"""Exercise assignment routes with an isolated database; never connect to production."""
import ast
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace, ModuleType
import sys

import mongomock
import pytest
from bson import ObjectId
from flask import Blueprint, Flask, jsonify, request, session


@pytest.fixture
def flow(monkeypatch):
    tree = ast.parse((Path(__file__).resolve().parents[1] / "customers.py").read_text(encoding="utf8"))
    names = {"_require_manager", "_assignment_manager", "_customer_has_agent", "assignment_agents", "assign_customer_agent"}
    isolated = ast.Module(body=[node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names], type_ignores=[])
    database = mongomock.MongoClient().assignment_tests
    blueprint = Blueprint("customers", __name__)
    namespace = dict(Blueprint=Blueprint, customers_bp=blueprint, users_col=database.users,
                     customers_col=database.customers, ObjectId=ObjectId, datetime=datetime,
                     jsonify=jsonify, request=request, session=session, Optional=__import__('typing').Optional)
    exec(compile(isolated, "customers.py", "exec"), namespace)
    login = ModuleType("login")
    login.get_current_identity = lambda: {"is_authenticated": bool(session.get("user_id")),
        "role": session.get("role"), "user_id": session.get("user_id")}
    monkeypatch.setitem(sys.modules, "login", login)
    app = Flask(__name__)
    app.secret_key = "assignment-tests"
    app.register_blueprint(blueprint)
    manager, other_manager, agent, other_agent, customer = [ObjectId() for _ in range(5)]
    database.users.insert_many([
        {"_id": agent, "name": "Own Agent", "role": "agent", "manager_id": manager, "status": "Active"},
        {"_id": other_agent, "name": "Foreign Agent", "role": "agent", "manager_id": other_manager},
    ])
    database.customers.insert_one({"_id": customer, "manager_id": manager, "name": "Customer",
                                  "purchases": [{"product": {"name": "TV", "total": 1000}}]})
    client = app.test_client()
    with client.session_transaction() as state:
        state.update(manager_id=str(manager), user_id=str(manager), role="manager")
    return SimpleNamespace(db=database, client=client, manager=manager, other_manager=other_manager,
                           agent=agent, other_agent=other_agent, customer=customer)


def assign(f, **changes):
    token = f.client.get('/customers/assignment-agents').get_json()['csrf_token']
    return f.client.post(f'/customers/{f.customer}/assign-agent', json={
        'agent_id': str(f.agent), 'csrf_token': token, **changes})


@pytest.mark.parametrize('owner', ['missing', None, '', 'dangling'])
def test_assigns_unresolved_owner_and_preserves_customer(flow, owner):
    f = flow
    if owner != 'missing':
        f.db.customers.update_one({'_id': f.customer}, {'$set': {'agent_id': str(ObjectId()) if owner == 'dangling' else owner}})
    original = f.db.customers.find_one({'_id': f.customer})
    f.db.payments.insert_one({'customer_id': f.customer, 'amount': 50, 'agent_id': 'historical'})
    assert assign(f).status_code == 200
    customer = f.db.customers.find_one({'_id': f.customer})
    assert customer['agent_id'] == str(f.agent)
    assert customer['manager_id'] == f.manager
    assert customer['purchases'] == original['purchases']
    assert customer['agent_assigned_by'] == str(f.manager)
    assert f.db.payments.find_one()['agent_id'] == 'historical'
    assert list(f.db.customers.find({'agent_id': str(f.agent)}))[0]['_id'] == f.customer


def test_lists_only_own_active_approved_agents_with_both_manager_id_types(flow):
    f = flow
    second = ObjectId()
    f.db.users.insert_many([
        {'_id': second, 'role': 'agent', 'name': 'Second', 'manager_id': str(f.manager)},
        {'role': 'agent', 'manager_id': f.manager, 'status': 'Under Review'},
        {'role': 'agent', 'manager_id': f.manager, 'is_active': False},
        {'role': 'agent', 'manager_id': f.manager, 'login_blocked': True},
    ])
    response = f.client.get('/customers/assignment-agents')
    assert {a['id'] for a in response.json['agents']} == {str(f.agent), str(second)}
    assert response.headers['Cache-Control'] == 'no-store'


def test_rejects_foreign_agent_and_customer(flow):
    f = flow
    assert assign(f, agent_id=str(f.other_agent)).status_code == 403
    f.db.customers.update_one({'_id': f.customer}, {'$set': {'manager_id': f.other_manager}})
    assert assign(f).status_code == 404
    assert 'agent_id' not in f.db.customers.find_one({'_id': f.customer})


def test_rejects_existing_owner_and_repeat_assignment(flow):
    f = flow
    assert assign(f).status_code == 200
    assert assign(f).status_code == 409
    assert f.db.customers.find_one({'_id': f.customer})['agent_id'] == str(f.agent)


def test_rejects_inactive_agent(flow):
    f = flow
    f.db.users.update_one({'_id': f.agent}, {'$set': {'is_active': False}})
    assert assign(f).status_code == 403


def test_rejects_invalid_csrf_and_ids(flow):
    f = flow
    assert assign(f, csrf_token='wrong').status_code == 400
    assert assign(f, agent_id='invalid').status_code == 400


@pytest.mark.parametrize('role', ['agent', 'admin', None])
def test_requires_manager_identity_even_with_stale_manager_session(flow, role):
    f = flow
    with f.client.session_transaction() as state:
        state['role'] = role
    assert f.client.get('/customers/assignment-agents').status_code == 403
    assert f.client.post(f'/customers/{f.customer}/assign-agent', json={}).status_code == 403


def test_concurrent_assignment_does_not_overwrite_owner(flow, monkeypatch):
    f = flow
    original = f.db.customers.update_one
    def concurrent(query, update):
        original({'_id': f.customer}, {'$set': {'agent_id': str(f.other_agent)}})
        return original(query, update)
    monkeypatch.setattr(f.db.customers, 'update_one', concurrent)
    assert assign(f).status_code == 409
    assert f.db.customers.find_one({'_id': f.customer})['agent_id'] == str(f.other_agent)
