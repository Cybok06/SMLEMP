# Agent Log Times

Managers can open **Agent Log Times** from their sidebar or visit
`/manager/agent-log-times`. Their personal attendance remains at `/log-time`.

The page defaults to the current month through today and supports a maximum
366-day period. The date and agent selection control the metrics. Name/phone
search and the late/missing selection filter the overview and daily tables.
Details opens an accessible dialog containing daily checkpoints, saved schedule,
recorded locations, missing dates and approved leave dates.

## Scope and calculations

- The read-only `/api/manager/agent-log-times` endpoint requires the manager role.
  Team ownership comes from the authenticated identity, never a request parameter.
  Agents must reference that manager through `users.manager_id`; both string and
  ObjectId references are supported. A matching branch alone does not grant access.
- Currently assigned inactive/locked agents remain visible and marked inactive.
  Deleted agents and agents assigned to another manager are excluded.
- Lateness uses the schedule snapshot saved at clock-in, including grace minutes.
  Minutes late are measured from the scheduled start. Later schedule edits do not
  change existing assessments.
- On-time rate includes assessed scheduled-day clock-ins only. Historical records
  without a schedule and non-workdays do not count as on time or late.
- Missing clock-ins use the existing work-time summary rules: completed scheduled
  days after tracking/joining, excluding approved absence. Today is excluded.
  Missing records do not establish absence. No tracking policy shows N/A.
- Logged hours include closed days, less completed lunch breaks. If an agent
  clocks out during lunch, that break ends at clock-out. Open days have no duration.
- Display times use Africa/Accra even when the viewer's device uses another zone.
  Location denial does not prevent attendance logging.

The personal page starts with disabled controls until attendance loads, locks all
action buttons during submission and requires a successful refresh before another
action if the result cannot be retrieved. Server-side transition checks and atomic
version checks continue to prevent duplicate or conflicting records.

## Verification

Run `python -m pytest tests/test_work_time.py tests/test_agent_log_times.py
tests/test_agent_log_times_browser.py tests/test_work_time_ui.py -q`.
Browser tests use Playwright with Edge. All tests use isolated MongoDB fixtures;
they do not create attendance records in the live database. Visual captures are
written under `.test-tools/agent-log-times-*.png`.
The separate React integration check is skipped when its optional frontend
`dist` builds are absent; the agent, manager and HR attendance browser checks
still run.
