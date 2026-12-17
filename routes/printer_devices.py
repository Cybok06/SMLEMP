"""Administrator/executive custody register, separate from receipt permissions."""
import hmac
import re
import secrets

from flask import Blueprint, jsonify, render_template, request, session
from db import db
from login import get_current_identity, role_required
from services.printer_registry import (AGENT_QUERY, IDENTIFIERS, RegistryError,
                                       object_id, save_device, serialize, change_deleted_state)

printer_devices_bp = Blueprint('printer_devices', __name__)
PAGE_SIZE = 25


@printer_devices_bp.errorhandler(RegistryError)
def invalid(error):
    return jsonify(ok=False, message=str(error)), error.status


@printer_devices_bp.after_request
def no_cache(response):
    response.headers['Cache-Control'] = 'no-store'
    return response


def csrf_check():
    token = session.get('printer_devices_csrf')
    supplied = request.headers.get('X-Printer-Devices-CSRF', '')
    if not token or not hmac.compare_digest(token.encode(), supplied.encode()):
        raise RegistryError('Your form has expired. Refresh the page and try again.', 403)


def actor():
    identity = get_current_identity()
    return {'id': str(identity['user_id']), 'role': identity.get('role', ''),
            'name': str(identity.get('name') or identity.get('username') or identity['user_id'])}


@printer_devices_bp.get('/printers')
@printer_devices_bp.get('/printer-devices')
@role_required('admin', 'executive')
def page():
    token = session.setdefault('printer_devices_csrf', secrets.token_urlsafe(32))
    sidebar = 'executive_sidebar.html' if get_current_identity().get('role') == 'executive' else 'admin_sidebar.html'
    return render_template('printer_devices.html', csrf=token, devices_sidebar=sidebar,
                           bluetooth_exclusions=bluetooth_exclusions())


def bluetooth_exclusions():
    # Include deleted records: their identifiers remain reserved for restore.
    return sorted({name.strip() for name in db.printer_devices.distinct('bluetooth_name')
                   if isinstance(name, str) and name.strip()})


@printer_devices_bp.get('/api/printer-devices/bluetooth-exclusions')
@role_required('admin', 'executive')
def exclusions():
    return jsonify(ok=True, names=bluetooth_exclusions())


@printer_devices_bp.get('/api/printer-devices')
@role_required('admin', 'executive')
def listing():
    view = request.args.get('view', 'active')
    if view not in ('active', 'deleted'):
        raise RegistryError('Invalid printer view.')
    live = {'deleted_at': {'$exists': False}}
    query = {'deleted_at': {'$exists': view == 'deleted'}}
    term = request.args.get('q', '').strip()[:100]
    if term:
        pattern = re.compile(re.escape(term), re.IGNORECASE)
        query['$or'] = [{field: pattern} for field in ('display_name', *IDENTIFIERS, 'model', 'assigned_agent.name', 'assigned_agent.branch', 'deleted_by.name', 'deleted_assignment.agent.name')]
        compact = re.sub('[:-]', '', term)
        if re.fullmatch('[0-9a-fA-F]{12}', compact):
            query['$or'].append({'mac_address_key': ':'.join(compact[i:i+2] for i in range(0, 12, 2)).casefold()})
        try:
            query['$or'].append({'_id': object_id(term)})
        except RegistryError:
            pass
    state = request.args.get('state', '')
    if state:
        if state not in ('active', 'maintenance', 'retired'):
            raise RegistryError('Invalid condition filter.')
        query['state'] = state
    custody = request.args.get('custody', '')
    if custody:
        if custody not in ('assigned', 'unassigned'):
            raise RegistryError('Invalid assignment filter.')
        query['agent_id'] = {'$exists': custody == 'assigned'}
    status = request.args.get('printer_status', '')
    status_queries = {
        'working': {'$or': [{'printer_status': 'working'}, {'printer_status': {'$exists': False}, 'state': 'active'}]},
        'faulty': {'$or': [{'printer_status': 'faulty'}, {'printer_status': {'$exists': False}, 'state': {'$in': ['maintenance', 'retired']}}]}}
    if status:
        if status not in status_queries:
            raise RegistryError('Invalid printer status filter.')
        query = {'$and': [query, status_queries[status]]}
    after = request.args.get('after', '')
    if after:
        clause = {'_id': {'$gt': object_id(after)}}
        query = {'$and': [query, clause]}
    docs = list(db.printer_devices.find(query, {'history': 0}).sort('_id', 1).limit(PAGE_SIZE + 1))
    rows = docs[:PAGE_SIZE]
    return jsonify(ok=True, devices=[serialize(doc) for doc in rows],
                   next_cursor=str(rows[-1]['_id']) if len(docs) > PAGE_SIZE else None,
                   summary={'total': db.printer_devices.count_documents(live),
                            'assigned': db.printer_devices.count_documents({**live, 'agent_id': {'$exists': True}}),
                            'available': db.printer_devices.count_documents({'$and': [live, {'state': 'active', 'agent_id': {'$exists': False}}, status_queries['working']]}),
                            'faulty': db.printer_devices.count_documents({'$and': [live, status_queries['faulty']]}),
                            'deleted': db.printer_devices.count_documents({'deleted_at': {'$exists': True}}),
                            'maintenance': db.printer_devices.count_documents({**live, 'state': 'maintenance'}),
                            'retired': db.printer_devices.count_documents({**live, 'state': 'retired'})})


@printer_devices_bp.get('/api/printer-devices/agents')
@role_required('admin', 'executive')
def agents():
    query = dict(AGENT_QUERY)
    term = request.args.get('q', '').strip()[:100]
    if term:
        pattern = re.compile(re.escape(term), re.IGNORECASE)
        query['$or'] = [{field: pattern} for field in ('name', 'username', 'branch', 'phone', 'phone_number')]
        try:
            query['$or'].append({'_id': object_id(term)})
        except RegistryError:
            pass
    if request.args.get('after'):
        query['_id'] = {'$gt': object_id(request.args['after'])}
    docs = list(db.users.find(query, {key: 1 for key in ('name', 'username', 'branch', 'phone', 'phone_number', 'manager_id')}).sort('_id', 1).limit(PAGE_SIZE + 1))
    selected = docs[:PAGE_SIZE]
    manager_ids = {str(doc.get('manager_id')) for doc in selected if not doc.get('branch') and doc.get('manager_id')}
    manager_oids = []
    for value in manager_ids:
        try:
            manager_oids.append(object_id(value))
        except RegistryError:
            pass
    manager_branches = {str(doc['_id']): doc.get('branch', '') for doc in db.users.find(
        {'_id': {'$in': manager_oids}}, {'branch': 1})} if manager_oids else {}
    assignments = {doc['agent_id']: doc for doc in db.printer_devices.find(
        {'deleted_at': {'$exists': False}, 'agent_id': {'$in': [str(doc['_id']) for doc in selected]}}, {'agent_id': 1, 'display_name': 1})}
    rows = []
    for doc in selected:
        value = {'id': str(doc['_id']), 'name': doc.get('name') or doc.get('username') or str(doc['_id']),
                 'branch': doc.get('branch') or manager_branches.get(str(doc.get('manager_id')), ''),
                 'phone': doc.get('phone') or doc.get('phone_number') or ''}
        assigned = assignments.get(value['id'])
        value.update(printer_id=str(assigned['_id']) if assigned else None,
                     printer_name=assigned.get('display_name') if assigned else None)
        rows.append(value)
    return jsonify(ok=True, agents=rows, next_cursor=str(selected[-1]['_id']) if len(docs) > PAGE_SIZE else None)


@printer_devices_bp.post('/api/printer-devices')
@role_required('admin', 'executive')
def create():
    csrf_check()
    device = save_device(db, request.get_json(silent=True), actor())
    return jsonify(ok=True, device=device), 201


@printer_devices_bp.patch('/api/printer-devices/<device_id>')
@role_required('admin', 'executive')
def update(device_id):
    csrf_check()
    return jsonify(ok=True, device=save_device(db, request.get_json(silent=True), actor(), device_id))


@printer_devices_bp.delete('/api/printer-devices/<device_id>')
@role_required('admin', 'executive')
def delete(device_id):
    csrf_check()
    return jsonify(ok=True, device=change_deleted_state(db, device_id, request.get_json(silent=True), actor()))


@printer_devices_bp.post('/api/printer-devices/<device_id>/restore')
@role_required('admin', 'executive')
def restore(device_id):
    csrf_check()
    return jsonify(ok=True, device=change_deleted_state(db, device_id, request.get_json(silent=True), actor(), restore=True))


@printer_devices_bp.get('/api/printer-devices/<device_id>/history')
@role_required('admin', 'executive')
def history(device_id):
    doc = db.printer_devices.find_one({'_id': object_id(device_id)}, {'history': {'$slice': -50}, 'display_name': 1, 'revision': 1})
    if not doc:
        raise RegistryError('Printer not found.', 404)
    return jsonify(ok=True, name=doc['display_name'], total=doc['revision'], history=list(reversed(doc.get('history', []))))
