"""Short-lived, single-use agent authentication claims shared by both apps."""
import os
import secrets

from bson import ObjectId
from itsdangerous import URLSafeTimedSerializer

ISSUER='smartliving-main'
AUDIENCE='smartliving-v2'


def redirect_enabled():
    return os.getenv('AGENT_V2_REDIRECT_ENABLED','0').lower() in {'1','true','yes'}


def active_agent(document):
    from services.account_access import login_blocked
    if not document or str(document.get('role') or '').strip().lower()!='agent':return False
    status={str(document.get(field) or '').strip().lower().replace('_',' ') for field in ('status','employment_status')}
    return not (status.intersection({'exited','not active','inactive','disabled','terminated','resigned','deleted','under review'})
        or document.get('is_active') is False or document.get('is_deleted') is True or
        document.get('account_locked') is True or login_blocked(document))


def signer():
    secret=os.getenv('AGENT_HANDOFF_SECRET','')
    if len(secret)<32:raise RuntimeError('Agent handoff is not configured.')
    return URLSafeTimedSerializer(secret,salt='smartliving-agent-handoff-v1')


def issue(document):
    if not active_agent(document):raise ValueError('Agent is not active.')
    return signer().dumps({'iss':ISSUER,'aud':AUDIENCE,'role':'agent','uid':str(document['_id']),
                           'auth_version':str(document.get('auth_version','0')),'nonce':secrets.token_urlsafe(32)})


def decode(token):
    payload=signer().loads(token,max_age=60)
    if (not isinstance(payload,dict) or payload.get('iss')!=ISSUER or payload.get('aud')!=AUDIENCE or payload.get('role')!='agent'
            or not ObjectId.is_valid(str(payload.get('uid') or '')) or
            not isinstance(payload.get('nonce'),str) or len(payload['nonce'])<32):
        raise ValueError('Invalid agent handoff.')
    return payload
