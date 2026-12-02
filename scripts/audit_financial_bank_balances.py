"""Read-only reconciliation using the V2 application's actual balance functions."""
import ast
from pathlib import Path
import sys
from typing import Any

import transfer_customer_cohort as common


def calculator(database):
    namespace={'Any':Any}
    files={
        'services/payment_account_routing.py':{'confirmed_payment_match'},
        'accounting_routes/ap_payment_service.py':{'_number','_sum','account_live_balance'},
    }
    for relative,names in files.items():
        tree=ast.parse((common.ROOT/relative).read_text(encoding='utf-8-sig'))
        definitions=[node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name in names]
        assert len(definitions)==len(names)
        exec(compile(ast.Module(body=definitions,type_ignores=[]),relative,'exec'),namespace)
    for variable,collection in {
        'payments_col':'payments','manager_deposits_col':'manager_deposits',
        'transfers_col':'account_transfers','tax_col':'tax_records',
        'withdrawals_col':'withdrawals','sbdc_col':'s_bdc_payment',
    }.items():namespace[variable]=database[collection]
    return namespace['account_live_balance']


def audit(run):
    sc,tc,source,target=common.connect()
    try:
        old_balance,new_balance=calculator(source),calculator(target)
        rows=[]
        for account in source.bank_accounts.find({}):
            destination=target.bank_accounts.find_one({'_id':account['_id']})
            assert destination is not None,'Missing bank account'
            old,new=round(old_balance(account),2),round(new_balance(destination),2)
            rows.append({'account_id':str(account['_id']),'currency':account.get('currency'),
                         'source_balance':old,'v2_balance':new,'difference':round(old-new,2)})
        report={'accounts':rows,'all_balances_match':all(row['difference']==0 for row in rows),
                'source_writes':False,'target_writes':False}
        common.write_json(run/'bank-balance-verification.json',report)
        common.emit('bank_balance_audit',accounts=len(rows),all_balances_match=report['all_balances_match'],
                    differences=[{'account_id':row['account_id'],'difference':row['difference']} for row in rows if row['difference']])
    finally:sc.close();tc.close()


if __name__=='__main__':audit(Path(sys.argv[1]))
