"""Recover only deposit proof paths from the staged source snapshot."""
from concurrent.futures import ThreadPoolExecutor,as_completed
import hashlib
import json
from pathlib import Path
from urllib.parse import quote,unquote,urlsplit
import sys

import requests
import transfer_customer_cohort as common


def fetch(run):
    root=run/'receipt_files';root.mkdir(exist_ok=True)
    records=list(common.load(run/'source/manager_deposits.bson.gz'))
    paths=sorted({str(row.get('receipt_path') or '') for row in records if row.get('receipt_path')})
    old_roots=(common.OLD_ROOT/'uploads',common.OLD_ROOT.parent/'uploads')
    def recover(value):
        if urlsplit(value).scheme in ('http','https'):return {'path':value,'status':'external_url_preserved'}
        relative=unquote(value).replace('\\','/').lstrip('/')
        if relative.startswith('uploads/'):relative=relative[len('uploads/'):]
        parts=Path(relative).parts
        if not parts or parts[0]!='receipts' or '..' in parts:return {'path':value,'status':'invalid_path_held'}
        destination=(root/relative).resolve()
        assert destination.is_relative_to(root.resolve())
        if destination.is_file():
            return {'path':value,'relative_path':relative,'status':'recovered','sha256':hashlib.sha256(destination.read_bytes()).hexdigest()}
        existing=next((folder/relative for folder in old_roots if (folder/relative).is_file()),None)
        if existing:
            data=existing.read_bytes();origin='source_disk'
        else:
            url='https://smartliving-u2rf.onrender.com/uploads/'+quote(relative,safe='/')
            try:
                response=requests.get(url,timeout=12,allow_redirects=True)
                if response.status_code!=200:return {'path':value,'status':'source_unavailable','http_status':response.status_code}
                if urlsplit(response.url).hostname!='smartliving-u2rf.onrender.com':return {'path':value,'status':'unexpected_redirect_held'}
                if not any(kind in response.headers.get('Content-Type','').lower() for kind in ('image/','application/pdf')):
                    return {'path':value,'status':'source_not_an_image_or_pdf'}
                data=response.content;origin='old_app_https'
                if len(data)>25*1024*1024:return {'path':value,'status':'file_too_large_held'}
            except requests.RequestException as error:return {'path':value,'status':'source_request_failed','error_type':type(error).__name__}
        destination.parent.mkdir(parents=True,exist_ok=True);destination.write_bytes(data)
        return {'path':value,'relative_path':relative,'status':'recovered','sha256':hashlib.sha256(data).hexdigest(),'origin':origin}
    results=[]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for future in as_completed([pool.submit(recover,path) for path in paths]):
            results.append(future.result())
            if len(results)%50==0:
                common.write_json(run/'receipt-verification.json',{'files':results,'total_references':len(paths)})
                common.emit('receipt_progress',checked=len(results),total=len(paths),recovered=sum(row['status']=='recovered' for row in results))
    report={'files':results,'total_references':len(paths),'recovered':sum(row['status']=='recovered' for row in results)}
    common.write_json(run/'receipt-verification.json',report)
    common.emit('receipts_checked',references=len(paths),recovered=report['recovered'])


if __name__=='__main__':fetch(Path(sys.argv[1]))
