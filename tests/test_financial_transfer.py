import importlib.util
from pathlib import Path
import sys

from bson import BSON,ObjectId,Decimal128
from bson.raw_bson import RawBSONDocument
import mongomock
import pytest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
spec=importlib.util.spec_from_file_location('finance_transfer',ROOT/'scripts/transfer_financial_history.py')
transfer=importlib.util.module_from_spec(spec);spec.loader.exec_module(transfer)


def test_value_comparison_ignores_field_order_but_preserves_types():
    oid=ObjectId()
    first=RawBSONDocument(BSON.encode({'_id':oid,'name':'Fuel','nested':{'a':1,'b':2}}))
    second=RawBSONDocument(BSON.encode({'nested':{'b':2,'a':1},'name':'Fuel','_id':oid}))
    assert first.raw!=second.raw and transfer.content_hash(first)==transfer.content_hash(second)
    assert transfer.content_hash({'amount':1})!=transfer.content_hash({'amount':1.0})
    assert transfer.content_hash({'amount':Decimal128('1')})!=transfer.content_hash({'amount':1})
    assert transfer.content_hash({'a':[1,2]})!=transfer.content_hash({'a':[2,1]})


def test_money_status_and_embedded_withdrawal_reconciliation():
    documents=[{'manager_id':'manager','agent_id':'agent','status':'Approved','amount':Decimal128('10.20'),
                'total_amount':3,'withdrawals':[{'amount':7.2}]},
               {'manager_id':'manager','agent_id':'agent','status':'Approved','amount':5.3,'total_amount':2}]
    report=transfer.summaries(documents)['manager|agent|Approved|']
    assert report['amounts']['amount']=='15.50' and report['amounts']['total_amount']=='5'
    assert report['embedded_withdrawals']=='7.2' and report['withdrawal_count']==1


def test_only_proven_cleared_test_ledgers_can_be_removed(monkeypatch,tmp_path):
    path=tmp_path/'.codex/backups/20261201T191320Z_v2_clear_customers_payments/payments.bson.gz'
    path.parent.mkdir(parents=True);path.touch()
    monkeypatch.setattr(transfer.common,'ROOT',tmp_path)
    monkeypatch.setattr(transfer.common,'load',lambda path:iter([{'agent_id':'agent','date':'2026-11-17','amount':3200}]))
    monkeypatch.setattr(transfer.common,'raw_find',lambda database,name:list(database[name].find()))
    db=mongomock.MongoClient().db
    db.sales_close.insert_many([{'agent_id':'agent','manager_id':'manager','date':'2026-11-17','total_amount':20,'count':1,
                                'withdrawals':[{'amount':3180}]},
                               {'agent_id':'manager','date':'2026-11-17','total_amount':3180,'count':1}])
    assert len(transfer.prove_old_test_ledgers(db))==2
    db.sales_close.update_one({'agent_id':'agent'},{'$inc':{'total_amount':25}})
    with pytest.raises(AssertionError,match='cleared test balance'):transfer.prove_old_test_ledgers(db)


def test_required_scope_confirmation_blocks_writes(tmp_path):
    import json
    (tmp_path/'manifest.json').write_text(json.dumps({'requires_additional_bank_receipt_approval':3}),encoding='utf-8')
    with pytest.raises(AssertionError,match='scope confirmation'):
        transfer.apply(tmp_path,True,False)
