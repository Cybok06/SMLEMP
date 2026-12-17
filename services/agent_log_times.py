"""Read-only attendance reporting for a manager's directly assigned agents."""
from datetime import datetime

from bson import ObjectId

from services.work_time import settings, summary


def _id_values(value):
    values = [str(value)]
    if ObjectId.is_valid(str(value)):
        values.append(ObjectId(str(value)))
    return values


def _elapsed(start, end):
    if not start or not end:
        return None
    try:
        first = datetime.fromisoformat(str(start).replace('Z', '+00:00'))
        last = datetime.fromisoformat(str(end).replace('Z', '+00:00'))
        minutes = (last - first).total_seconds() / 60
        return max(0, minutes)
    except (TypeError, ValueError):
        return None


def reporting_record(document):
    keys = ('attendance_date', 'report_to_work_at', 'lunch_start_at', 'lunch_return_at',
            'leave_office_at', 'schedule', 'events')
    row = {key: document.get(key) for key in keys}
    row['user_id'] = str(document['user_id'])
    schedule = row.get('schedule') or {}
    if not row['report_to_work_at']:
        punctuality = 'Not reported'
    elif not schedule.get('expected_start_at'):
        punctuality = 'Not assessed'
    elif schedule.get('scheduled_day') is False:
        punctuality = 'Non-workday'
    else:
        punctuality = 'Late' if schedule.get('is_late') else 'On time'
    row['punctuality'] = punctuality
    row['late_minutes'] = schedule.get('late_minutes', 0) if punctuality == 'Late' else 0
    row['status'] = ('Closed' if row['leave_office_at'] else 'At lunch'
                     if row['lunch_start_at'] and not row['lunch_return_at'] else
                     'At work' if row['report_to_work_at'] else 'Not reported')
    elapsed = _elapsed(row['report_to_work_at'], row['leave_office_at'])
    lunch = _elapsed(row['lunch_start_at'], row['lunch_return_at'])
    # An unreturned lunch ended when the employee clocked out.
    if row['lunch_start_at'] and not row['lunch_return_at']:
        lunch = _elapsed(row['lunch_start_at'], row['leave_office_at'])
    row['work_minutes'] = round(max(0, elapsed - (lunch or 0)), 1) if elapsed is not None else None
    return row


def manager_agent_report(database, manager_id, start, end):
    agents = list(database.users.find({
        'role': 'agent', 'manager_id': {'$in': _id_values(manager_id)},
        'is_deleted': {'$ne': True},
    }, {'name': 1, 'username': 1, 'phone': 1, 'branch': 1, 'leaves': 1,
        'created_at': 1, 'hire_date': 1, 'start_date': 1, 'is_active': 1, 'account_locked': 1}))
    agents.sort(key=lambda agent: str(agent.get('name') or agent.get('username') or '').casefold())
    references = [value for agent in agents for value in _id_values(agent['_id'])]
    records = list(database.attendance_workdays.find({
        'user_id': {'$in': references},
        'attendance_date': {'$gte': start.isoformat(), '$lte': end.isoformat()},
    }).sort([('attendance_date', -1), ('report_to_work_at', -1)])) if references else []
    grouped = {}
    for record in records:
        grouped.setdefault(str(record['user_id']), []).append(record)
    policy = database.work_time_settings.find_one({'_id': 'organization'}) or {}
    rows = []
    for agent in agents:
        user_id = str(agent['_id'])
        days = grouped.get(user_id, [])
        metrics = summary(database, agent, start, end, days, policy)
        logs = [reporting_record(day) for day in days]
        on_time = sum(day['punctuality'] == 'On time' for day in logs)
        late = sum(day['punctuality'] == 'Late' for day in logs)
        assessed = on_time + late
        rows.append({
            'user_id': user_id, 'name': agent.get('name') or agent.get('username') or 'Agent',
            'phone': str(agent.get('phone') or agent.get('username') or ''),
            'branch': str(agent.get('branch') or ''),
            'active': agent.get('is_active') is not False and agent.get('account_locked') is not True,
            **metrics, 'on_time_days': on_time, 'late_days': late,
            'late_minutes': sum(day['late_minutes'] for day in logs),
            'unassessed_days': sum(day['punctuality'] == 'Not assessed' for day in logs),
            'on_time_rate': round(on_time / assessed * 100, 1) if assessed else None,
            'work_minutes': round(sum(day['work_minutes'] or 0 for day in logs), 1),
            'records': logs,
        })
    totals = {key: sum(row[key] for row in rows) for key in (
        'reported_days', 'closed_days', 'late_days', 'late_minutes', 'on_time_days',
        'unassessed_days', 'missing_clock_in_days', 'approved_absence_days', 'work_minutes')}
    assessed = totals['on_time_days'] + totals['late_days']
    totals.update(agents=len(rows), agents_late=sum(row['late_days'] > 0 for row in rows),
                  on_time_rate=round(totals['on_time_days'] / assessed * 100, 1) if assessed else None)
    return {'agents': rows, 'totals': totals, 'settings': settings(database),
            'report_from': start.isoformat(), 'report_to': end.isoformat()}
