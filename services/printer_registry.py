"""Printer inventory with recorded identifier sources and unique agent custody."""
import re
from datetime import datetime, timezone

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

IDENTIFIERS = ('bluetooth_name', 'mac_address', 'serial_number', 'asset_tag')
TEXT_LIMITS = {'display_name': 100, 'bluetooth_name': 100, 'mac_address': 40,
               'serial_number': 100, 'asset_tag': 100, 'model': 100, 'notes': 1000}
STATES = ('active', 'maintenance', 'retired')
PRINTER_STATUSES = ('working', 'faulty')
AGENT_QUERY = {'role': 'agent', 'login_blocked': {'$ne': True},
               'is_active': {'$ne': False}, 'account_locked': {'$ne': True},
               'agent_approval_status': {'$ne': 'pending'},
               'status': {'$nin': ['under review', 'Under Review', 'exited', 'Exited']}}
UNIQUE_FIELDS = tuple(field + '_key' for field in IDENTIFIERS) + ('agent_id',)


class RegistryError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def object_id(value):
    if not isinstance(value, str) or not ObjectId.is_valid(value):
        raise RegistryError('Invalid printer or agent ID.')
    return ObjectId(value)


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def check_indexes(database):
    """Fail closed if a deployment has not applied the reviewed index plan."""
    indexes = database.printer_devices.index_information().values()
    for field in UNIQUE_FIELDS:
        if not any(list(index.get('key', [])) == [(field, 1)] and
                   index.get('unique') and index.get('sparse') for index in indexes):
            raise RegistryError('Printer registration is temporarily unavailable. Contact your administrator to complete database setup.', 503)


def agent_snapshot(database, agent_id):
    oid = object_id(agent_id)
    agent = database.users.find_one({'_id': oid, **AGENT_QUERY})
    if not agent:
        raise RegistryError('Choose an active, approved agent.')
    branch = str(agent.get('branch') or '').strip()
    if not branch and ObjectId.is_valid(str(agent.get('manager_id', ''))):
        manager = database.users.find_one({'_id': ObjectId(str(agent['manager_id']))}, {'branch': 1}) or {}
        branch = str(manager.get('branch') or '').strip()
    return {'id': str(oid), 'name': agent.get('name') or agent.get('username') or str(oid), 'branch': branch}


def normalize(payload, previous=None):
    previous = previous or {}
    if not isinstance(payload, dict):
        raise RegistryError('Send a JSON object.')
    if set(payload) - set(TEXT_LIMITS) - {'state', 'printer_status', 'agent_id', 'revision', 'handover_note', 'bluetooth_detection'}:
        raise RegistryError('Unrecognized printer fields.')
    normalized = {}
    for field, limit in TEXT_LIMITS.items():
        value = payload.get(field, previous.get(field, ''))
        if not isinstance(value, str):
            raise RegistryError(f'{field.replace("_", " ").capitalize()} must be text.')
        value = value.strip()
        if len(value) > limit or any(ord(char) < 32 and char not in '\n\t' for char in value):
            raise RegistryError(f'{field.replace("_", " ").capitalize()} is invalid or exceeds {limit} characters.')
        normalized[field] = value
    if not normalized['display_name']:
        raise RegistryError('Enter a display name for the printer.')
    mac = normalized['mac_address']
    if mac:
        if not (re.fullmatch(r'[0-9a-fA-F]{12}', mac) or
                re.fullmatch(r'(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}', mac) or
                re.fullmatch(r'(?:[0-9a-fA-F]{2}-){5}[0-9a-fA-F]{2}', mac)):
            raise RegistryError('Enter a valid Bluetooth MAC address (six hexadecimal pairs).')
        compact = re.sub('[:-]', '', mac).upper()
        normalized['mac_address'] = ':'.join(compact[i:i+2] for i in range(0, 12, 2))
    if not any(normalized[field] for field in IDENTIFIERS):
        raise RegistryError('Enter at least one identifier: Bluetooth name, MAC address, serial number or asset label.')
    for field in IDENTIFIERS:
        if normalized[field]:
            normalized[field + '_key'] = normalized[field].casefold()
    state = payload.get('state', 'active' if 'printer_status' in payload else previous.get('state', 'active'))
    if state not in STATES:
        raise RegistryError('Choose a valid device condition.')
    normalized['state'] = state
    default_status = ('working' if state == 'active' else 'faulty') if 'state' in payload else (printer_status(previous) if previous else 'working')
    status = payload.get('printer_status', default_status)
    if status not in PRINTER_STATUSES:
        raise RegistryError('Choose Working or Faulty as the printer status.')
    normalized['printer_status'] = status
    # Browser metadata is client-reported evidence, never a server-verified
    # physical identity. Do not persist the browser's opaque BluetoothDevice.id.
    source = 'Manually provided'
    if previous.get('bluetooth_name') == normalized['bluetooth_name']:
        source = previous.get('bluetooth_name_source', source)
    if 'bluetooth_detection' in payload:
        detection = payload['bluetooth_detection']
        if (not isinstance(detection, dict) or set(detection) != {'name'} or
                not isinstance(detection.get('name'), str) or not detection['name'].strip() or
                detection['name'].strip() != normalized['bluetooth_name']):
            raise RegistryError('Detected Bluetooth name must match the printer name being saved.')
        source = 'Browser Bluetooth selection (client-reported)'
    normalized['bluetooth_name_source'] = source
    return normalized


def save_device(database, payload, actor, device_id=None):
    check_indexes(database)
    if not isinstance(payload, dict):
        raise RegistryError('Send a JSON object.')
    previous = None
    if device_id:
        previous = database.printer_devices.find_one({'_id': object_id(device_id), 'deleted_at': {'$exists': False}}, {'history': 0})
        if not previous:
            raise RegistryError('Printer not found.', 404)
        revision = payload.get('revision')
        if type(revision) is not int or revision != previous['revision']:
            raise RegistryError('This printer was changed by another user. Refresh and try again.', 409)
    values = normalize(payload, previous)
    handover = payload.get('handover_note', '')
    if not isinstance(handover, str) or len(handover) > 500:
        raise RegistryError('Handover note must be text of at most 500 characters.')
    agent_id = payload.get('agent_id', (previous or {}).get('agent_id', ''))
    if not isinstance(agent_id, str):
        raise RegistryError('Choose an agent or leave the printer unassigned.')
    old_agent = (previous or {}).get('agent_id', '')
    if agent_id and values['state'] != 'active':
        raise RegistryError('Return the printer before marking it for maintenance or retirement.')
    if agent_id:
        # An existing inactive custodian can be retained during a metadata edit;
        # new assignments always require an active approved agent.
        snapshot = previous.get('assigned_agent', {}) if previous and old_agent == agent_id else agent_snapshot(database, agent_id)
        values.update(agent_id=agent_id, assigned_agent=snapshot,
                      assigned_at=previous.get('assigned_at') if previous and old_agent == agent_id else timestamp())
    changes = {field: {'from': (previous or {}).get(field, ''), 'to': values.get(field, '')}
               for field in (*TEXT_LIMITS, 'state', 'printer_status', 'agent_id')
               if (previous or {}).get(field, '') != values.get(field, '')}
    old_source = (previous or {}).get('bluetooth_name_source', 'Manually provided')
    if old_source != values['bluetooth_name_source']:
        changes['bluetooth_name_source'] = {'from': old_source, 'to': values['bluetooth_name_source']}
    if previous and not changes:
        return serialize(previous)
    if not previous:
        action = 'registered'
    elif old_agent != agent_id:
        action = 'reassigned' if old_agent and agent_id else ('assigned' if agent_id else 'returned')
    else:
        action = 'updated'
    at = timestamp()
    event = {'action': action, 'at': at, 'actor': actor, 'changes': changes,
             'from_agent': (previous or {}).get('assigned_agent'),
             'to_agent': values.get('assigned_agent'), 'note': handover.strip()}
    values.update(updated_at=at, identifier_source=(
        'Mixed sources; see Bluetooth name source' if values['bluetooth_name_source'] != 'Manually provided'
        else 'Manually provided'))
    try:
        if previous:
            # Unique indexes and this compare-and-swap apply identifiers, custody
            # and history together, without partial releases on failed reassignment.
            unset = {field: '' for field in (*UNIQUE_FIELDS, 'assigned_agent', 'assigned_at') if field not in values}
            result = database.printer_devices.update_one(
                {'_id': previous['_id'], 'revision': previous['revision'], 'deleted_at': {'$exists': False}},
                {'$set': values, '$unset': unset, '$inc': {'revision': 1}, '$push': {'history': event}})
            if not result.matched_count:
                raise RegistryError('This printer was changed by another user. Refresh and try again.', 409)
            document = {**previous, **values, 'revision': previous['revision'] + 1}
            for field in unset:
                document.pop(field, None)
        else:
            document = {**values, 'created_at': at, 'created_by': actor, 'revision': 1, 'history': [event]}
            document['_id'] = database.printer_devices.insert_one(document).inserted_id
    except DuplicateKeyError:
        raise RegistryError('An identifier is already registered, or the selected agent already has a printer. Check the register and Recently deleted before trying again.', 409) from None
    return serialize(document)


def printer_status(document):
    return document.get('printer_status') or ('working' if document.get('state', 'active') == 'active' else 'faulty')


def change_deleted_state(database, device_id, payload, actor, *, restore=False):
    """Archive/restore one document atomically, including custody release and audit."""
    if not isinstance(payload, dict) or set(payload) != {'revision'} or type(payload.get('revision')) is not int:
        raise RegistryError('Send the current printer revision.')
    query = {'_id': object_id(device_id), 'deleted_at': {'$exists': restore}}
    previous = database.printer_devices.find_one(query, {'history': 0})
    if not previous:
        raise RegistryError('Deleted printer not found.' if restore else 'Printer not found.', 404)
    if previous['revision'] != payload['revision']:
        raise RegistryError('This printer was changed by another user. Refresh and try again.', 409)
    at = timestamp()
    event = {'action': 'restored' if restore else 'deleted', 'at': at, 'actor': actor, 'changes': {},
             'from_agent': previous.get('assigned_agent'), 'to_agent': None, 'note': ''}
    values = {'updated_at': at}
    unset = {'agent_id': '', 'assigned_agent': '', 'assigned_at': ''}
    if restore:
        unset.update(deleted_at='', deleted_by='', deleted_assignment='')
    else:
        values.update(deleted_at=at, deleted_by=actor,
                      deleted_assignment={'agent_id': previous.get('agent_id'), 'agent': previous.get('assigned_agent'), 'assigned_at': previous.get('assigned_at')})
    query['revision'] = previous['revision']
    result = database.printer_devices.update_one(query, {'$set': values, '$unset': unset, '$inc': {'revision': 1}, '$push': {'history': event}})
    if not result.matched_count:
        raise RegistryError('This printer was changed by another user. Refresh and try again.', 409)
    document = {**previous, **values, 'revision': previous['revision']+1}
    for field in unset:
        document.pop(field, None)
    return serialize(document)


def serialize(document):
    return {**{key: document.get(key, '') for key in (*TEXT_LIMITS, 'state', 'agent_id', 'assigned_at', 'created_at', 'updated_at')},
            'id': str(document['_id']), 'revision': document['revision'],
            'assigned_agent': document.get('assigned_agent'),
            'printer_status': printer_status(document),
            'deleted_at': document.get('deleted_at'), 'deleted_by': document.get('deleted_by'),
            'deleted_assignment': document.get('deleted_assignment'),
            'bluetooth_name_source': document.get('bluetooth_name_source', 'Manually provided'),
            'identifier_source': document.get('identifier_source', 'Manually provided')}
