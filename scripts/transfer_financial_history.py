"""Backed-up, exact-ID finance migration. Source MongoDB is read-only."""
import argparse
from collections import defaultdict
from collections.abc import Mapping
from datetime import datetime,timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path

from bson import BSON
from pymongo.write_concern import WriteConcern

import transfer_customer_cohort as common

COLLECTIONS=('sales_close','accountability','account_confirmed','admin_withdrawals',
             'manager_deposits','branch_deposit_totals','manager_expenses',
             'expenses','expense_categories','expense_budgets','bank_accounts',
             'bank_withdrawals','withdrawals','account_transfers','journal_entries',
             'payment_vouchers','accounting_payment_routes','surplus_cash')
PROTECTED=('customers','users','Exited','inventory_products','inventory_branch_locations',
           'inventory_delivery_deductions','inventory_delivery_movements','inventory_deduction_attempts',
           'inventory_purchase_orders','inventory_procurement_requests','supplier_deliveries','ap_bills')
FIELDS=('amount','total_amount','total_payment','final_total','shortage','surplus','opening_balance',
        'balance','total_payable','subtotal','vat_amount','wht_amount')


def number(value):
    try:
        result=value.to_decimal() if hasattr(value,'to_decimal') else Decimal(str(value or 0))
        return result if result.is_finite() else Decimal(0)
    except Exception:return Decimal(0)


def signature(database,name):
    hashes=common.hashes(database,name)
    return {'count':len(hashes),'sha256':hashlib.sha256(json.dumps(sorted(hashes.items()),separators=(',',':')).encode()).hexdigest()}


def content_hash(document):
    def canonical(value):
        if isinstance(value,Mapping):return {field:canonical(value[field]) for field in sorted(value)}
        if isinstance(value,list):return [canonical(item) for item in value]
        return value
    return hashlib.sha256(BSON.encode(canonical(document))).hexdigest()


def summaries(documents):
    groups=defaultdict(lambda:{'count':0,'amounts':defaultdict(Decimal),'embedded_withdrawals':Decimal(0),'withdrawal_count':0})
    for document in documents:
        group='|'.join(str(document.get(field) or '') for field in ('manager_id','agent_id','status','currency'))
        row=groups[group];row['count']+=1
        for field in FIELDS:
            if field in document:row['amounts'][field]+=number(document[field])
        for withdrawal in document.get('withdrawals') or []:
            row['embedded_withdrawals']+=number(withdrawal.get('amount'));row['withdrawal_count']+=1
    return {key:{'count':row['count'],'amounts':{field:str(value) for field,value in row['amounts'].items()},
                 'embedded_withdrawals':str(row['embedded_withdrawals']),'withdrawal_count':row['withdrawal_count']}
            for key,row in groups.items()}


def prove_old_test_ledgers(target):
    """Only remove rows proven to derive from the previously cleared test payments."""
    path=common.ROOT/'.codex/backups/20261201T191320Z_v2_clear_customers_payments/payments.bson.gz'
    assert path.exists(),'The cleared-test-payment backup is required.'
    originals=defaultdict(lambda:{'amount':Decimal(0),'count':0})
    for row in common.load(path):
        group=originals[(str(row.get('agent_id')),str(row.get('date')))];group['count']+=1
        group['amount']+=number(row.get('amount'))*(-1 if row.get('payment_type')=='WITHDRAWAL' else 1)
    rows=list(common.raw_find(target,'sales_close'))
    transfers=[]
    for row in rows:
        pair=(str(row.get('agent_id')),str(row.get('date')))
        if pair in originals:
            original=originals[pair]
            withdrawals=row.get('withdrawals') or []
            assert number(row.get('total_amount'))+sum((number(w.get('amount')) for w in withdrawals),Decimal(0))==original['amount'],'V2 ledger is not a cleared test balance.'
            assert row.get('count')==original['count'],'V2 ledger has new activity.'
            transfers.extend((str(row.get('manager_id')),str(row.get('date')),number(w.get('amount'))) for w in withdrawals)
        else:
            amount=sum((value for manager,day,value in transfers if manager==pair[0] and day==pair[1]),Decimal(0))
            # Cursor order is not a contract: inspect all original agent rows.
            if not amount:
                amount=sum((number(w.get('amount')) for agent in rows if
                    (str(agent.get('agent_id')),str(agent.get('date'))) in originals and
                    str(agent.get('manager_id'))==pair[0] and str(agent.get('date'))==pair[1]
                    for w in agent.get('withdrawals') or []),Decimal(0))
            assert amount>0 and number(row.get('total_amount'))==amount and not row.get('withdrawals'),'Unrecognized V2-native cash ledger; manual reconciliation required.'
    return [row['_id'] for row in rows]


def prepare():
    source_client,target_client,source,target=common.connect()
    run=common.ROOT/'.codex/backups'/('financial_transfer_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
    common.secure_directory(run);(run/'source').mkdir();(run/'target_before').mkdir()
    manifest={'status':'preparing','created_at':datetime.now(timezone.utc).isoformat(),
              'source_database':source.name,'target_database':target.name,'collections':{},'protected_before':{},
              'entries_paused_confirmed_by_user':True,'source_modified':False}
    try:
        with source_client.start_session(snapshot=True) as session:
            for name in COLLECTIONS:
                info=common.export(run/'source'/(name+'.bson.gz'),common.raw_find(source,name,session=session))
                manifest['collections'][name]={'source':info}
                common.emit('source_backup_verified',collection=name,count=info['count'])
            info=common.export(run/'source/payments.bson.gz',common.raw_find(source,'payments',{'status':'confirmed'},session=session))
            manifest['collections']['payments']={'source':info,'partial_collection':True}
            manifest['source_snapshot_time']=str(getattr(session,'_snapshot_time',None))
        removable=prove_old_test_ledgers(target)
        manifest['proven_test_sales_close_ids']=[common.id_key(value) for value in removable]
        for name,info in manifest['collections'].items():
            current=list(common.raw_find(target,name))
            info['target_before']=common.export(run/'target_before'/(name+'.bson.gz'),current)
            incoming=info['source']['document_hashes'];prior=info['target_before']['document_hashes']
            conflicts=[key for key,value in prior.items() if key in incoming and value!=incoming[key]]
            # Existing categories may differ only in BSON field order. Keep
            # those originals intact while checking every value and BSON type.
            if conflicts:
                source_docs={common.id_key(doc['_id']):doc for doc in common.load(run/'source'/(name+'.bson.gz'))}
                target_docs={common.id_key(doc['_id']):doc for doc in current}
                equivalent={key:prior[key] for key in conflicts if content_hash(source_docs[key])==content_hash(target_docs[key])}
                info['keep_existing_equivalent']=equivalent
                conflicts=[key for key in conflicts if key not in equivalent]
            assert not conflicts,'Conflicting destination documents in '+name
            if name=='sales_close':
                assert not set(incoming).intersection(manifest['proven_test_sales_close_ids']),'Test IDs unexpectedly overlap source.'
                info['remove_ids']=manifest['proven_test_sales_close_ids']
            else:info['remove_ids']=[]
            common.emit('target_backup_verified',collection=name,count=len(current),source_count=info['source']['count'])
        for name in PROTECTED:manifest['protected_before'][name]=signature(target,name)
        # Existing V2 payment history remains intact. Only the explicitly approved
        # bank-confirmed receipts may be appended to this otherwise protected collection.
        manifest['requires_additional_bank_receipt_approval']=sum(key not in manifest['collections']['payments']['target_before']['document_hashes']
            for key in manifest['collections']['payments']['source']['document_hashes'])
        manifest['status']='prepared';common.write_json(run/'manifest.json',manifest)
        common.emit('prepared',run=str(run),counts={name:info['source']['count'] for name,info in manifest['collections'].items()},
                    additional_bank_receipts=manifest['requires_additional_bank_receipt_approval'])
        return run
    finally:source_client.close();target_client.close()


def verify(run,manifest,source,target):
    report={'verified_at':datetime.now(timezone.utc).isoformat(),'collections':{},'protected_unchanged':{},'source_unchanged':True}
    for name,info in manifest['collections'].items():
        current=common.hashes(target,name)
        incoming=info['source']['document_hashes']
        preserved={key:value for key,value in info['target_before']['document_hashes'].items() if key not in info['remove_ids']}
        pending_receipts=name=='payments' and manifest.get('defer_bank_receipts')
        expected=info['target_before']['document_hashes'] if pending_receipts else {**preserved,**incoming,**info.get('keep_existing_equivalent',{})}
        assert current==expected,'Destination contents differ: '+name
        if info.get('partial_collection'):
            documents=list(common.raw_find(source,name,{'status':'confirmed'}))
        else:documents=list(common.raw_find(source,name))
        live={common.id_key(doc['_id']):hashlib.sha256(doc.raw).hexdigest() for doc in documents}
        assert live==incoming,'Source changed during migration: '+name
        verified_source=[doc for doc in documents if not pending_receipts or common.id_key(doc['_id']) in expected]
        ids=[doc['_id'] for doc in verified_source]
        copied=list(common.raw_find(target,name,{'_id':{'$in':ids}})) if ids else []
        assert summaries(verified_source)==summaries(copied),'Money/status totals differ: '+name
        report['collections'][name]={'source_records':len(incoming),'source_records_verified_in_v2':len(verified_source),'target_records':len(current),
                                    'preserved_v2_records':len(set(preserved)-set(incoming)),
                                    'documents_and_financial_totals_identical':True}
        common.write_json(run/(name+'-financial-totals.json'),summaries(copied))
        common.emit('verified',collection=name,source_records=len(incoming),target_records=len(current))
    for name,before in manifest['protected_before'].items():
        assert signature(target,name)==before,'Protected collection changed: '+name
        report['protected_unchanged'][name]=True
    report['pending_bank_receipts']=manifest['requires_additional_bank_receipt_approval'] if manifest.get('defer_bank_receipts') else 0
    common.write_json(run/'verification.json',report)
    manifest['status']='core_verified_pending_bank_receipts' if manifest.get('defer_bank_receipts') else 'verified'
    manifest['completed_at']=datetime.now(timezone.utc).isoformat()
    common.write_json(run/'manifest.json',manifest)
    return report


def apply(run,paused,include_bank_receipts,defer_bank_receipts=False):
    assert paused,'Confirm paused entries.'
    manifest=json.loads((run/'manifest.json').read_text(encoding='utf-8'))
    assert include_bank_receipts or defer_bank_receipts or not manifest['requires_additional_bank_receipt_approval'],'Explicit scope confirmation required for the 3 bank receipts.'
    assert manifest['status'] in {'prepared','applying','core_verified_pending_bank_receipts'},'Unexpected run status.'
    source_client,target_client,source,target=common.connect()
    try:
        if manifest['status']=='prepared':
            for name,info in manifest['collections'].items():
                assert common.hashes(target,name)==info['target_before']['document_hashes'],'V2 changed since backup: '+name
        for name,info in manifest['collections'].items():
            query={'status':'confirmed'} if info.get('partial_collection') else {}
            live={common.id_key(doc['_id']):hashlib.sha256(doc.raw).hexdigest()
                  for doc in common.raw_find(source,name,query)}
            assert live==info['source']['document_hashes'],'Source changed since backup: '+name
        manifest['status']='applying';manifest['additional_bank_receipts_approved']=include_bank_receipts
        manifest['defer_bank_receipts']=bool(defer_bank_receipts and not include_bank_receipts)
        common.write_json(run/'manifest.json',manifest)
        for name,info in manifest['collections'].items():
            if name=='payments' and manifest['defer_bank_receipts']:
                common.emit('held_for_scope_decision',collection=name,new_bank_receipts=manifest['requires_additional_bank_receipt_approval'])
                continue
            path=common.file_verified(run,name,info)
            collection=target.get_collection(name,write_concern=WriteConcern('majority'))
            current=common.hashes(target,name);incoming=info['source']['document_hashes']
            compatible={**incoming,**info.get('keep_existing_equivalent',{})}
            assert not [key for key,value in current.items() if key in compatible and value!=compatible[key]],'Destination conflict: '+name
            remove=set(info['remove_ids'])
            remove_ids=[row['_id'] for row in collection.find({}, {'_id':1}) if common.id_key(row['_id']) in remove] if remove else []
            if remove_ids:collection.delete_many({'_id':{'$in':remove_ids}})
            batch=[];count=0
            for doc in common.load(path):
                if common.id_key(doc['_id']) in current:continue
                batch.append(doc)
                if len(batch)>=500:collection.insert_many(batch,ordered=True);count+=len(batch);batch=[]
            if batch:collection.insert_many(batch,ordered=True);count+=len(batch)
            common.emit('copied',collection=name,inserted=count,backed_up_test_records_removed=len(remove_ids))
        verify(run,manifest,source,target)
        common.emit(manifest['status'],run=str(run))
    finally:source_client.close();target_client.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('mode',choices=('prepare','apply','verify'))
    parser.add_argument('--run',type=Path);parser.add_argument('--entries-paused',action='store_true')
    parser.add_argument('--include-bank-receipts',action='store_true')
    parser.add_argument('--defer-bank-receipts',action='store_true');args=parser.parse_args()
    if args.mode=='prepare':prepare()
    elif args.mode=='apply':apply(args.run,args.entries_paused,args.include_bank_receipts,getattr(args,'defer_bank_receipts',False))
    else:
        sc,tc,source,target=common.connect()
        try:verify(args.run,json.loads((args.run/'manifest.json').read_text(encoding='utf-8')),source,target)
        finally:sc.close();tc.close()
