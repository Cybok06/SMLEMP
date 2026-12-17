from copy import deepcopy
from datetime import datetime, timezone

from bson import ObjectId
import pytest

from services.agent_log_times import reporting_record
from test_work_time import work_flow, config


@pytest.fixture
def team_flow(work_flow):
    client, db, signin, people, attendance, _ = work_flow
    manager, agent = people['manager'], people['agent']
    second, outsider, deleted = ObjectId(), ObjectId(), ObjectId()
    db.users.update_one({'_id': agent}, {'$set': {'name': 'Ama Agent', 'phone': '0240000001', 'manager_id': manager}})
    db.users.insert_many([
        {'_id': second, 'name': 'Yaw Agent', 'phone': '0240000002', 'role': 'agent', 'manager_id': str(manager), 'is_active': False},
        {'_id': outsider, 'name': 'Outside Team', 'role': 'agent', 'branch': 'Accra', 'manager_id': str(ObjectId())},
        {'_id': deleted, 'name': 'Deleted Agent', 'role': 'agent', 'manager_id': str(manager), 'is_deleted': True},
    ])
    policy = {**config(), 'tracking_from': '2026-10-01', 'timezone': 'Africa/Accra', 'effective_date': '2026-10-01'}
    db.work_time_settings.insert_one({'_id': 'organization', **policy, 'history': [policy]})
    db.users.update_one({'_id': agent}, {'$set': {'leaves': [{'_id':ObjectId(), 'status':'Approved', 'start_date':'2026-10-05', 'days':1}]}})
    def log(user_id, day, start='08:00', *, late=False, schedule=True, closed=True):
        data = {'user_id':user_id, 'attendance_date':day, 'report_to_work_at':f'{day}T{start}:00Z',
                'events':[{'label':'Report to Work','at':f'{day}T{start}:00Z','location':{'status':'denied'}}]}
        if schedule:
            data['schedule'] = {**policy, 'expected_start_at':f'{day}T08:00:00+00:00','scheduled_day':True,'is_late':late,'late_minutes':15 if late else 0}
        if closed:
            data.update(leave_office_at=f'{day}T17:00:00Z',lunch_start_at=f'{day}T12:00:00Z',lunch_return_at=f'{day}T13:00:00Z')
        db.attendance_workdays.insert_one(data)
    log(str(agent), '2026-10-01')
    log(agent, '2026-10-02', '08:15', late=True)
    log(str(second), '2026-10-01', schedule=False, closed=False)
    log(str(outsider), '2026-10-01', '08:15', late=True)
    log(str(deleted), '2026-10-01', '08:15', late=True)
    signin('manager')
    return client, db, signin, people, attendance, second


REPORT = '/api/manager/agent-log-times?from=2026-10-01&to=2026-10-07'


def test_report_is_read_only_and_scoped_to_direct_assignments(team_flow):
    client, db, _, people, _, second = team_flow
    before = deepcopy(list(db.users.find())), deepcopy(list(db.attendance_workdays.find()))
    result = client.get(REPORT + '&manager_id=forged&user_id=forged')
    assert result.status_code == 200, result.json
    report = result.json
    assert {row['user_id'] for row in report['agents']} == {str(people['agent']), str(second)}
    assert report['totals']['agents'] == 2
    assert report['totals']['reported_days'] == 3 and report['totals']['closed_days'] == 2
    assert report['totals']['late_days'] == 1 and report['totals']['agents_late'] == 1
    assert report['totals']['on_time_rate'] == 50 and report['totals']['unassessed_days'] == 1
    agent = next(row for row in report['agents'] if row['user_id'] == str(people['agent']))
    assert agent['late_minutes'] == 15 and agent['work_minutes'] == 945
    assert agent['missing_dates'] == ['2026-10-06']
    assert agent['approved_absence_dates'] == ['2026-10-05']
    assert agent['records'][0]['punctuality'] == 'Late'
    assert 'leaves' not in agent
    assert before == (list(db.users.find()), list(db.attendance_workdays.find()))
    assert client.get('/manager/agent-log-times').status_code == 200


@pytest.mark.parametrize('role', ['agent','admin','executive','hr','accounting','inventory','customer_support'])
def test_other_roles_cannot_access_manager_team_page_or_api(team_flow, role):
    client, _, signin, *_ = team_flow
    signin(role)
    assert client.get('/manager/agent-log-times').status_code == 403
    assert client.get(REPORT).status_code == 403


def test_no_session_empty_team_and_bad_dates(team_flow):
    client, db, _, people, *_ = team_flow
    for query in ('from=bad','from=2026-10-07&to=2026-10-01','from=2020-01-01&to=2026-10-01','to=2099-01-01'):
        assert client.get('/api/manager/agent-log-times?' + query).status_code == 400
    db.users.update_many({'role':'agent'},{'$set':{'manager_id':'other'}})
    report = client.get(REPORT).json
    assert report['agents'] == [] and report['totals']['agents'] == 0
    assert report['totals']['on_time_rate'] is None
    with client.session_transaction() as state:
        state.clear()
    assert client.get(REPORT).status_code == 401


def test_schedule_and_break_assessments_are_honest():
    day = {'user_id':'agent','attendance_date':'2026-10-01','report_to_work_at':'2026-10-01T08:00:00Z',
           'lunch_start_at':'2026-10-01T12:00:00Z','leave_office_at':'2026-10-01T17:00:00Z'}
    result = reporting_record(day)
    assert result['punctuality'] == 'Not assessed' and result['work_minutes'] == 240
    day['schedule'] = {'expected_start_at':'2026-10-01T08:00:00Z','scheduled_day':False}
    assert reporting_record(day)['punctuality'] == 'Non-workday'
    day['leave_office_at'] = None
    assert reporting_record(day)['work_minutes'] is None


def test_agent_lunch_cycle_close_and_daily_reset(work_flow, monkeypatch):
    client, db, _, people, attendance, _ = work_flow
    assert client.post('/attendance/api/action',json={'action':'lunch_start'}).status_code == 409
    for action in ('report_to_work','lunch_start','lunch_return','leave_office'):
        result = client.post('/attendance/api/action',json={'action':action,'location_status':'denied'})
        assert result.status_code == 200, result.json
    saved = result.json['attendance']
    assert len(saved['events']) == 4 and saved['status']['next_action'] is None
    assert client.post('/attendance/api/action',json={'action':'lunch_return'}).status_code == 409
    assert client.get('/attendance/api/history').json['history'][0]['attendance_date'] == '2026-10-07'
    monkeypatch.setattr(attendance,'_utc_now',lambda:datetime(2026,10,8,8,tzinfo=timezone.utc))
    assert client.get('/attendance/api/today').json['attendance']['status']['next_action'] == 'report_to_work'
    assert client.post('/attendance/api/action',json={'action':'report_to_work'}).status_code == 200
    assert db.attendance_workdays.count_documents({'user_id':str(people['agent'])}) == 2
