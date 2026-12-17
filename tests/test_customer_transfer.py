import importlib.util
from datetime import datetime

from bson import BSON, ObjectId, Decimal128
from bson.raw_bson import RawBSONDocument
import pytest

spec=importlib.util.spec_from_file_location('customer_transfer','scripts/transfer_customer_cohort.py')
transfer=importlib.util.module_from_spec(spec);spec.loader.exec_module(transfer)


def test_bson_backup_roundtrip_preserves_every_byte_and_id_type(tmp_path):
    oid=ObjectId()
    documents=[RawBSONDocument(BSON.encode({'_id':oid,'date':datetime(2026,12,2,12,15),
               'amount':Decimal128('1234.56'),'customer_id':str(oid),'nested':{'data':b'original','values':[1,None,False]}}))]
    path=tmp_path/'backup.bson.gz'
    result=transfer.export(path,documents)
    recovered=list(transfer.load(path))
    assert result['count']==1 and recovered[0].raw==documents[0].raw
    assert transfer.id_key(oid)!=transfer.id_key(str(oid))


def test_complaints_respect_direct_ids_and_hold_ambiguous_phones():
    first,second,third=ObjectId(),ObjectId(),ObjectId()
    customers=[{'_id':first,'name':'Ama','phone_number':'0241234567'},
               {'_id':second,'name':'Other','phone_number':'0241234567'},
               {'_id':third,'name':'Yaw','phone_number':'0551234567'}]
    docs=[{'_id':ObjectId(),'customer_id':second,'customer_phone':'0551234567'},
          {'_id':ObjectId(),'customer_phone':'+233241234567','customer_name':'Ama'},
          {'_id':ObjectId(),'customer_phone':'0241234567'},
          {'_id':ObjectId(),'customer_id':third}]
    included,held,links=transfer.complaints_for_cohort(docs,customers,{str(first),str(third)})
    assert included==[docs[1],docs[3]] and len(held)==1
    assert set(links[transfer.id_key(docs[1]['_id'])])=={str(first)}


def test_asset_copy_is_scoped_and_never_downloads_remote_images(tmp_path,monkeypatch):
    old,new,run=tmp_path/'old',tmp_path/'v2',tmp_path/'backup'
    for path in (old/'uploads',new,run):path.mkdir(parents=True)
    (old/'uploads/evidence.jpg').write_bytes(b'original-file')
    monkeypatch.setattr(transfer,'ROOT',new);monkeypatch.setattr(transfer,'OLD_ROOT',old)
    manifest={}
    transfer.asset_plan(run,{'/uploads/evidence.jpg','https://external.example/images/photo.jpg'},manifest)
    assert len(manifest['files'])==1 and manifest['preexisting_missing_local_files']==[]
    assert (run/'files/uploads/evidence.jpg').read_bytes()==b'original-file'
    assert not (new/'uploads/evidence.jpg').exists()


def test_exact_per_customer_payment_type_reconciliation():
    first,second=ObjectId(),ObjectId()
    rows=[{'customer_id':first,'payment_type':'PRODUCT','amount':10},
          {'customer_id':first,'payment_type':'SUSU','amount':Decimal128('50.25')},
          {'customer_id':first,'payment_type':'WITHDRAWAL','amount':5},
          {'customer_id':second,'payment_type':'PRODUCT','amount':3}]
    result=transfer.financial_summary(rows)
    assert result[str(first)+'|WITHDRAWAL']['signed_amount']=='-5'
    assert result[str(first)+'|SUSU']['signed_amount']=='50.25'
    assert result[str(second)+'|PRODUCT']['count']==1


def test_apply_requires_explicit_pause_confirmation(tmp_path):
    with pytest.raises(AssertionError,match='paused'):
        transfer.apply(tmp_path,False)
