from datetime import datetime,timedelta,timezone
import hashlib
import os

from bson import ObjectId
from flask import Blueprint,g,redirect,render_template,request,session,url_for
from flask_login import logout_user
from itsdangerous import BadSignature
from pymongo.errors import DuplicateKeyError

from db import db
from services.agent_handoff import active_agent,decode

agent_handoff_bp=Blueprint('agent_handoff',__name__)


@agent_handoff_bp.post('/auth/agent-handoff')
def accept():
    origin=os.getenv('AGENT_HANDOFF_SOURCE_ORIGIN','https://smartliving-u2rf.onrender.com').rstrip('/')
    if request.headers.get('Origin')!=origin:
        return render_template('agent_handoff_error.html'),403
    token=request.form.get('token','')
    if not token or len(token)>4096:return render_template('agent_handoff_error.html'),400
    try:
        payload=decode(token)
        user=db.users.find_one({'_id':ObjectId(payload['uid'])})
        if not active_agent(user) or str(user.get('auth_version','0'))!=payload.get('auth_version'):
            return render_template('agent_handoff_error.html'),403
    except (BadSignature,ValueError,TypeError,RuntimeError):
        return render_template('agent_handoff_error.html'),400
    now=datetime.now(timezone.utc)
    try:
        db.agent_handoff_nonces.insert_one({'_id':hashlib.sha256(payload['nonce'].encode()).hexdigest(),
            'user_id':str(user['_id']),'consumed_at':now,'expires_at':now+timedelta(minutes=10)})
    except DuplicateKeyError:
        return render_template('agent_handoff_error.html'),409
    from login import _set_role_session
    logout_user();session.clear();session.permanent=True
    _set_role_session('agent',user)
    g.pop('_current_identity',None)
    db.login_logs.insert_one({'user_id':str(user['_id']),'agent_id':str(user['_id']),
        'username':user.get('username'),'role':'agent','timestamp':now,
        'login_method':'old_app_agent_handoff','source':payload['iss'],
        'ip':request.headers.get('X-Forwarded-For','').split(',')[0].strip() or request.remote_addr,
        'user_agent':request.headers.get('User-Agent')})
    response=redirect(url_for('dashboard_agent.agent_dashboard'),code=303)
    response.headers['Cache-Control']='no-store, private'
    response.headers['Referrer-Policy']='no-referrer'
    return response


@agent_handoff_bp.after_request
def private_response(response):
    response.headers['Cache-Control']='no-store, private'
    response.headers['Referrer-Policy']='no-referrer'
    return response
