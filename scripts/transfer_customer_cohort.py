"""Explicit, backed-up transfer of the approved old-app cohort into V2.

No application routes, SMS hooks, inventory actions or payment recalculations run.
prepare is read-only against MongoDB. apply requires --entries-paused.
"""
import argparse
import ast
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal
import getpass
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
from urllib.parse import unquote, urlsplit

from bson import BSON, ObjectId
from bson.codec_options import CodecOptions
from bson.raw_bson import RawBSONDocument
from dotenv import dotenv_values
from pymongo import MongoClient
from pymongo.server_api import ServerApi
from pymongo.write_concern import WriteConcern

ROOT = Path(__file__).resolve().parents[1]
OLD_ROOT = ROOT.parent / 'SmartLiving--main'
PLAN = ROOT / '.codex/reports/customer-migration-candidates-20261202.json'
RAW = CodecOptions(document_class=RawBSONDocument)
RELATED = ('payments', 'packages', 'card_closures', 'inventory_products_outflow',
           'customer_change_history', 'customer_support_calls', 'undelivered_items')
PROTECTED = ('users','Exited','inventory_products','inventory_branch_locations',
             'inventory_delivery_movements','inventory_delivery_deductions','inventory_deduction_attempts')


def emit(message, **values):
    print(json.dumps({'event':message, **values}, default=str), flush=True)


def write_json(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, indent=2, default=str), encoding='utf-8')
    temporary.replace(path)


def connect():
    tree = ast.parse((OLD_ROOT/'db.py').read_text(encoding='utf-8-sig'))
    constants = {target.id:node.value.value for node in tree.body if isinstance(node, ast.Assign)
                 and isinstance(node.value, ast.Constant) for target in node.targets if isinstance(target, ast.Name)}
    old_env = dotenv_values(OLD_ROOT/'.env') if (OLD_ROOT/'.env').exists() else {}
    new_env = dotenv_values(ROOT/'.env')
    old_uri = old_env.get('MONGODB_URI') or old_env.get('MONGO_URI') or constants['DEFAULT_URI']
    old_name = old_env.get('MONGODB_DB') or old_env.get('MONGO_DB_NAME') or constants['DEFAULT_DB_NAME']
    new_uri = new_env.get('MONGODB_URI') or new_env.get('MONGO_URI')
    new_name = new_env.get('MONGODB_DB') or new_env.get('MONGO_DB_NAME')
    assert old_name == 'crm_system' and new_name == 'crm_system_new', 'Unexpected databases.'
    assert 'caqk9vg.mongodb.net' in urlsplit(old_uri).netloc.rsplit('@',1)[-1], 'Unexpected source cluster.'
    assert 'pyn9fxn.mongodb.net' in urlsplit(new_uri).netloc.rsplit('@',1)[-1], 'Unexpected destination cluster.'
    options = dict(server_api=ServerApi('1'), serverSelectionTimeoutMS=20000, connectTimeoutMS=10000,
                   socketTimeoutMS=120000, retryWrites=True)
    source_client, target_client = MongoClient(old_uri, **options), MongoClient(new_uri, **options)
    source, target = source_client[old_name], target_client[new_name]
    source.command('ping'); target.command('ping')
    return source_client, target_client, source, target


def id_key(value):
    return BSON.encode({'_id':value}).hex()


def variants(ids):
    values = []
    for value in ids:
        values.append(str(value))
        if ObjectId.is_valid(str(value)):
            values.append(ObjectId(str(value)))
    return values


def phone(value):
    value = re.sub(r'\D', '', str(value or ''))
    if value.startswith('00'):
        value = value[2:]
    if len(value) == 10 and value.startswith('0'):
        return '233'+value[1:]
    if len(value) == 9:
        return '233'+value
    return value if len(value) >= 7 else ''


def name_key(value):
    return re.sub(r'[^a-z0-9]', '', str(value or '').casefold())


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, ObjectId):
        yield str(value)
    elif hasattr(value, 'items'):
        for child in value.values():
            yield from strings(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            yield from strings(child)


def export(path, documents):
    digest, count, hashes = hashlib.sha256(), 0, {}
    with gzip.open(path, 'wb') as stream:
        for document in documents:
            raw = document.raw if isinstance(document, RawBSONDocument) else BSON.encode(document)
            stream.write(raw); digest.update(raw)
            hashes[id_key(document['_id'])] = hashlib.sha256(raw).hexdigest()
            count += 1
    # Verify the compressed backup by decoding every original BSON document.
    check = hashlib.sha256()
    checked = 0
    for document in load(path):
        check.update(document.raw); checked += 1
    assert check.hexdigest() == digest.hexdigest() and checked == count, 'Backup verification failed.'
    return {'count':count,'sha256':digest.hexdigest(),'document_hashes':hashes}


def load(path):
    with gzip.open(path, 'rb') as stream:
        while True:
            prefix = stream.read(4)
            if not prefix:
                return
            assert len(prefix) == 4, 'Truncated BSON backup.'
            length = struct.unpack('<i', prefix)[0]
            assert 5 <= length <= 16*1024*1024, 'Invalid BSON length.'
            body = stream.read(length-4)
            assert len(body) == length-4, 'Truncated BSON backup.'
            yield RawBSONDocument(prefix+body)


def raw_find(database, name, query=None, session=None):
    return database.get_collection(name, codec_options=RAW).find(query or {}, session=session).batch_size(1000)


def hashes(database, name):
    return {id_key(doc['_id']):hashlib.sha256(doc.raw).hexdigest() for doc in raw_find(database, name)}


def complaints_for_cohort(documents, all_customers, selected):
    by_phone = defaultdict(list)
    for customer in all_customers:
        number = phone(customer.get('phone_number') or customer.get('phone'))
        if number:
            by_phone[number].append(customer)
    included, held, associations = [], [], {}
    for doc in documents:
        linked = str(doc.get('customer_id') or '')
        if linked:
            if linked in selected:
                included.append(doc); associations[id_key(doc['_id'])] = [linked]
            continue
        matches = by_phone.get(phone(doc.get('customer_phone')), [])
        if len(matches) > 1:
            exact = [row for row in matches if name_key(row.get('name')) and name_key(row.get('name')) == name_key(doc.get('customer_name'))]
            if len(exact) == 1:
                matches = exact
        if len(matches) == 1 and str(matches[0]['_id']) in selected:
            included.append(doc); associations[id_key(doc['_id'])] = [str(matches[0]['_id'])]
        elif any(str(row['_id']) in selected for row in matches):
            held.append({'complaint_id':str(doc['_id']), 'reason':'ambiguous phone/name match',
                         'candidate_customer_ids':[str(row['_id']) for row in matches]})
    return included, held, associations


def secure_directory(path):
    path.mkdir(parents=True, exist_ok=False)
    if os.name == 'nt':
        user = os.environ.get('USERDOMAIN','')+'\\'+getpass.getuser()
        result = subprocess.run(['icacls',str(path),'/inheritance:r','/grant:r',user+':(OI)(CI)F','SYSTEM:(OI)(CI)F'],
                                capture_output=True)
        assert result.returncode == 0, 'Could not restrict backup directory access.'


def asset_plan(run, references, manifest):
    files, missing = [], []
    relative = set()
    for value in references:
        parsed = urlsplit(value)
        if parsed.netloc and parsed.hostname not in {'localhost','127.0.0.1','0.0.0.0'}:
            continue
        path = unquote(parsed.path).replace('\\','/')
        for marker in ('/static/uploads/','/uploads/','/images/'):
            if marker in path or path.startswith(marker.lstrip('/')):
                suffix = path.split(marker,1)[-1] if marker in path else path[len(marker)-1:]
                if suffix and not any(part == '..' for part in Path(suffix).parts):
                    relative.add((marker.strip('/'), suffix))
                break
    destination_root = ROOT.resolve()
    (run/'files').mkdir()
    for directory, suffix in sorted(relative):
        # Only application-relative files are copied. Public remote image URLs
        # retain their original provider/URL and are not downloaded.
        candidates = [OLD_ROOT/directory/suffix]
        if directory == 'uploads':
            candidates.append(OLD_ROOT.parent/'uploads'/suffix)
        source = next((path for path in candidates if path.is_file()),None)
        target = (ROOT/directory/suffix).resolve()
        assert target.is_relative_to(destination_root), 'File destination escapes app root.'
        if source is None:
            if not target.is_file():
                missing.append({'relative_path':directory+'/'+suffix,'reason':'already unavailable in source and target'})
            continue
        data = source.read_bytes(); digest = hashlib.sha256(data).hexdigest()
        if target.exists():
            assert target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == digest, 'Referenced file conflict.'
        backup = run/'files'/directory/suffix
        backup.parent.mkdir(parents=True,exist_ok=True);backup.write_bytes(data)
        files.append({'relative_path':directory+'/'+suffix,'sha256':digest,'target_existed':target.exists()})
    manifest['files'] = files
    manifest['preexisting_missing_local_files'] = missing


def prepare():
    plan = json.loads(PLAN.read_text(encoding='utf-8'))
    selected = {row['customer_id'] for row in plan['selected']}
    assert len(selected) == 2084, 'Approved cohort changed.'
    run = ROOT/'.codex/backups'/('customer_transfer_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
    secure_directory(run);(run/'source').mkdir();(run/'target_before').mkdir()
    manifest = {'status':'preparing','created_at':datetime.now(timezone.utc).isoformat(),
                'source_database':'crm_system','target_database':'crm_system_new',
                'selected_customer_ids':sorted(selected),'collections':{},'protected_before':{},
                'original_cohort_plan_sha256':hashlib.sha256(PLAN.read_bytes()).hexdigest(),
                'entries_paused_confirmed_by_user':True}
    write_json(run/'manifest.json',manifest)
    source_client,target_client,source,target = connect()
    documents = {}
    try:
        with source_client.start_session(snapshot=True) as session:
            query = {'customer_id':{'$in':variants(selected)}}
            documents['customers'] = list(raw_find(source,'customers',{'_id':{'$in':variants(selected)}},session))
            assert len(documents['customers']) == len(selected), 'Missing or duplicate source customers.'
            for name in RELATED:
                documents[name] = list(raw_find(source,name,query,session))
                emit('source_selected',collection=name,count=len(documents[name]))
            all_customers = list(source.customers.find({}, {'name':1,'phone_number':1,'phone':1},session=session))
            documents['complaints'],held,associations = complaints_for_cohort(
                list(raw_find(source,'complaints',session=session)),all_customers,selected)
            manifest['complaints_held_for_review'] = held
            manifest['complaint_associations'] = associations
            references = {value for values in documents.values() for doc in values for value in strings(doc)}
            tokens = set(references)
            for value in references:
                if value.startswith(('http://','https://','/')):
                    tokens.update(unquote(urlsplit(value).path).strip('/').split('/'))
            for name in ('images','images_upload'):
                images = list(raw_find(source,name,session=session))
                documents[name] = [doc for doc in images if str(doc['_id']) in tokens or
                    str(doc.get('image_id') or '__no_reference__') in tokens or str(doc.get('url') or '__no_reference__') in references]
                if not documents[name] and name == 'images_upload':
                    del documents[name]
            manifest['source_snapshot_time'] = str(getattr(session,'_snapshot_time',None))
            for name, docs in documents.items():
                info = export(run/'source'/(name+'.bson.gz'),docs)
                manifest['collections'][name] = {'source':info}
                emit('source_backup_verified',collection=name,count=info['count'])
        asset_plan(run,references,manifest)
        for name, info in manifest['collections'].items():
            existing = list(raw_find(target,name))
            info['target_before'] = export(run/'target_before'/(name+'.bson.gz'),existing)
            incoming = info['source']['document_hashes']
            conflicts = [key for key,value in info['target_before']['document_hashes'].items() if key in incoming and value != incoming[key]]
            assert not conflicts, 'Destination ID conflict in '+name+'; no records changed.'
            extra = [doc for doc in existing if id_key(doc['_id']) not in incoming]
            # Any new target record for an approved customer must be reviewed,
            # never discarded as an old test record.
            assert not any(str(doc.get('customer_id') or '') in selected for doc in extra), 'New V2 customer activity found; reconcile before transfer.'
            info['remove_outside_cohort'] = [id_key(doc['_id']) for doc in extra]
            emit('destination_backup_verified',collection=name,count=len(existing),outside_cohort=len(extra))
        for name in PROTECTED:
            manifest['protected_before'][name] = hashes(target,name)
        target_users = {str(doc['_id']) for doc in target.users.find({}, {'_id':1})}
        missing = Counter(str(doc.get('agent_id') or '') for doc in documents['customers'] if str(doc.get('agent_id') or '') not in target_users)
        manifest['historical_missing_user_references'] = dict(missing)
        manifest['status'] = 'prepared'
        write_json(run/'manifest.json',manifest)
        emit('prepared',run=str(run),counts={name:info['source']['count'] for name,info in manifest['collections'].items()},
             local_files=len(manifest['files']),missing_local_files=len(manifest['preexisting_missing_local_files']),
             ambiguous_complaints=len(manifest['complaints_held_for_review']))
        return run
    finally:
        source_client.close();target_client.close()


def file_verified(run,name,info,side='source'):
    path = run/side/(name+'.bson.gz')
    digest = hashlib.sha256()
    for doc in load(path):
        digest.update(doc.raw)
    expected = info['source' if side == 'source' else 'target_before']
    assert digest.hexdigest() == expected['sha256'], 'Backup checksum mismatch.'
    return path


def financial_summary(documents):
    result = defaultdict(lambda:{'count':0,'signed_amount':Decimal(0)})
    for doc in documents:
        cid = str(doc.get('customer_id') or '')
        kind = str(doc.get('payment_type') or '').strip().upper()
        value = doc.get('amount',0)
        try:
            amount = value.to_decimal() if hasattr(value,'to_decimal') else Decimal(str(value))
            if not amount.is_finite():
                continue
        except Exception:
            continue
        row = result[(cid,kind)]
        row['count'] += 1
        row['signed_amount'] += -amount if kind == 'WITHDRAWAL' else amount
    return {cid+'|'+kind:{'count':values['count'],'signed_amount':str(values['signed_amount'])}
            for (cid,kind),values in result.items()}


def verify(run, manifest, source, target):
    report = {'verified_at':datetime.now(timezone.utc).isoformat(),'collections':{},'protected_unchanged':{},
              'financial_totals_match':False,'source_matches_snapshot':True}
    for name,info in manifest['collections'].items():
        actual = hashes(target,name)
        expected = info['source']['document_hashes']
        assert actual == expected, 'Destination document verification failed: '+name
        ids = [doc['_id'] for doc in load(run/'source'/(name+'.bson.gz'))]
        live = {id_key(doc['_id']):hashlib.sha256(doc.raw).hexdigest()
                for doc in raw_find(source,name,{'_id':{'$in':ids}})} if ids else {}
        assert live == expected, 'Source changed after snapshot: '+name
        report['collections'][name] = {'count':len(actual),'every_document_identical':True}
        emit('verified',collection=name,count=len(actual))
    # ID equality detects new/deleted payments and other directly linked records,
    # not just changed copies of the original documents.
    cohort_query = {'customer_id':{'$in':variants(manifest['selected_customer_ids'])}}
    for name in RELATED:
        actual_ids = {id_key(doc['_id']) for doc in source[name].find(cohort_query,{'_id':1})}
        assert actual_ids == set(manifest['collections'][name]['source']['document_hashes']), 'Source gained/lost records: '+name
    expected_financials = financial_summary(load(run/'source/payments.bson.gz'))
    actual_financials = financial_summary(raw_find(target,'payments'))
    assert actual_financials == expected_financials, 'Customer financial totals differ.'
    write_json(run/'financial-verification.json',expected_financials)
    report['financial_totals_match'] = True
    for name,before in manifest['protected_before'].items():
        assert hashes(target,name) == before, 'Protected collection changed: '+name
        report['protected_unchanged'][name] = True
    for item in manifest['files']:
        target_file = ROOT/item['relative_path']
        assert target_file.is_file() and hashlib.sha256(target_file.read_bytes()).hexdigest() == item['sha256'], 'File verification failed.'
    write_json(run/'verification.json',report)
    return report


def apply(run, entries_paused):
    assert entries_paused, 'Confirm paused entries with --entries-paused.'
    manifest = json.loads((run/'manifest.json').read_text(encoding='utf-8'))
    assert manifest['status'] in {'prepared','applying','verified'}, 'Run is not ready.'
    source_client,target_client,source,target = connect()
    try:
        if manifest['status'] == 'prepared':
            for name,info in manifest['collections'].items():
                assert hashes(target,name) == info['target_before']['document_hashes'], 'Destination changed since backup: '+name
        manifest['status'] = 'applying';write_json(run/'manifest.json',manifest)
        for item in manifest['files']:
            path = ROOT/item['relative_path']
            backup = run/'files'/item['relative_path']
            assert hashlib.sha256(backup.read_bytes()).hexdigest() == item['sha256'], 'Asset checksum mismatch.'
            if not path.exists():
                path.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(backup,path)
            assert hashlib.sha256(path.read_bytes()).hexdigest() == item['sha256'], 'File conflict.'
        for name,info in manifest['collections'].items():
            path = file_verified(run,name,info)
            collection = target.get_collection(name,write_concern=WriteConcern('majority'))
            current = hashes(target,name)
            conflicts = [key for key,value in current.items() if key in info['source']['document_hashes'] and value != info['source']['document_hashes'][key]]
            assert not conflicts, 'Destination document conflict: '+name
            remove = set(info['remove_outside_cohort'])
            unwanted = [doc['_id'] for doc in collection.find({}, {'_id':1}) if id_key(doc['_id']) in remove]
            if unwanted:
                collection.delete_many({'_id':{'$in':unwanted}})
            batch,inserted = [],0
            for doc in load(path):
                if id_key(doc['_id']) in current:
                    continue
                batch.append(doc)
                if len(batch) >= 500:
                    collection.insert_many(batch,ordered=True);inserted += len(batch);batch=[]
                    if inserted % 10000 == 0:
                        emit('copy_progress',collection=name,inserted=inserted)
            if batch:
                collection.insert_many(batch,ordered=True);inserted += len(batch)
            emit('copied',collection=name,inserted=inserted,removed_backed_up_outside_cohort=len(unwanted))
        verify(run,manifest,source,target)
        manifest['status'] = 'verified';manifest['completed_at'] = datetime.now(timezone.utc).isoformat()
        write_json(run/'manifest.json',manifest)
        emit('complete',run=str(run),counts={name:info['source']['count'] for name,info in manifest['collections'].items()})
    except Exception as error:
        manifest['status'] = 'applying';manifest['last_error_type'] = type(error).__name__
        write_json(run/'manifest.json',manifest)
        raise
    finally:
        source_client.close();target_client.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('mode',choices=('prepare','apply','verify'))
    parser.add_argument('--run',type=Path)
    parser.add_argument('--entries-paused',action='store_true')
    args = parser.parse_args()
    if args.mode == 'prepare':
        prepare()
    elif args.mode == 'apply':
        apply(args.run,args.entries_paused)
    else:
        manifest = json.loads((args.run/'manifest.json').read_text(encoding='utf-8'))
        sc,tc,source,target = connect()
        try:
            verify(args.run,manifest,source,target)
        finally:
            sc.close();tc.close()
