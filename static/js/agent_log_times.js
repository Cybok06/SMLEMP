(() => {
  'use strict';
  const root = document.querySelector('.alt-page');
  if (!root) return;
  const $ = id => document.getElementById(id);
  const escape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const date = value => value ? new Date(value + 'T12:00:00Z').toLocaleDateString('en-GH', {day:'numeric',month:'short',year:'numeric',timeZone:'Africa/Accra'}) : '—';
  const time = value => value && !isNaN(new Date(value)) ? new Date(value).toLocaleTimeString('en-GH',{hour:'2-digit',minute:'2-digit',hour12:true,timeZone:'Africa/Accra'}) : '—';
  const hours = minutes => { const rounded = Math.round(minutes); return `${Math.floor(rounded / 60)}h ${rounded % 60}m`; };
  const pill = value => `<span class="alt-pill ${String(value).toLowerCase().replace(/[^a-z]/g,'')}">${escape(value)}</span>`;
  let report = null, view = 'agents', pending = null;
  function metric(label, value, hint, tone='') {
    return `<article class="alt-metric ${tone}"><span>${escape(label)}</span><strong>${escape(value)}</strong><small>${escape(hint)}</small></article>`;
  }
  function selectedAgents() {
    const id = $('altAgent').value;
    return (report?.agents || []).filter(agent => !id || agent.user_id === id);
  }
  function render() {
    if (!report) return;
    const agents = selectedAgents();
    const sum = key => agents.reduce((total, agent) => total + (agent[key] || 0), 0);
    const assessed = sum('on_time_days') + sum('late_days');
    const rate = assessed ? `${(sum('on_time_days') / assessed * 100).toFixed(1)}%` : 'N/A';
    const tracked = !!report.settings.tracking_from;
    $('altMetrics').innerHTML = metric('Assigned agents', agents.length, 'Current team assignment') +
      metric('Clock-ins', sum('reported_days'), `${sum('closed_days')} workdays closed`) +
      metric('Late arrivals', sum('late_days'), `${agents.filter(a => a.late_days).length} agents · ${sum('late_minutes')} min late`, 'alt-late') +
      metric('On-time rate', rate, `${assessed} assessed clock-ins`) +
      metric('Missing clock-ins', tracked ? sum('missing_clock_in_days') : 'N/A', tracked ? 'Completed scheduled days' : 'Tracking not enabled') +
      metric('Logged hours', hours(sum('work_minutes')), `${sum('approved_absence_days')} approved leave days`);
    $('altPeriod').textContent = `${date(report.report_from)} – ${date(report.report_to)}`;
    $('altSchedule').textContent = `Current schedule ${report.settings.start_time}–${report.settings.end_time} · ${report.settings.grace_minutes} min grace`;
    const search = $('altSearch').value.trim().toLowerCase(), show = $('altShow').value;
    const matches = agents.filter(agent => `${agent.name} ${agent.phone}`.toLowerCase().includes(search));
    if (view === 'agents') {
      const rows = matches.filter(a => show === 'late' ? a.late_days > 0 : show === 'missing' ? tracked && a.missing_clock_in_days > 0 : true);
      rows.sort((a,b) => b.late_days - a.late_days || a.name.localeCompare(b.name));
      $('altTableCaption').textContent = `${rows.length} agents · Select Details to see daily timestamps and locations.`;
      table(['Agent','Clock-ins','On time','Late','Missing','Logged hours',''], rows.map(a => [
        `<span class="alt-person">${escape(a.name)}</span><span class="alt-person-sub">${escape(a.phone)}${a.active ? '' : ' · Inactive'}</span>`,
        a.reported_days, a.on_time_rate === null ? 'N/A' : `${a.on_time_rate}%`,
        `${pill(a.late_days ? `${a.late_days} late` : '0 late')}<span class="alt-person-sub">${a.late_minutes} min total</span>`,
        tracked ? a.missing_clock_in_days : 'N/A', hours(a.work_minutes),
        `<button class="alt-detail-button" data-agent-id="${escape(a.user_id)}">Details<span class="alt-person-sub">${escape(a.name)}</span></button>`]));
    } else {
      let rows = matches.flatMap(agent => agent.records.map(record => ({...record, agent})));
      if (show === 'late') rows = rows.filter(row => row.punctuality === 'Late');
      if (show === 'missing') rows = tracked ? matches.flatMap(agent => agent.missing_dates.map(day => ({agent, attendance_date:day,punctuality:'Missing',status:'No clock-in'}))) : [];
      rows.sort((a,b) => b.attendance_date.localeCompare(a.attendance_date) || a.agent.name.localeCompare(b.agent.name));
      $('altTableCaption').textContent = `${rows.length} daily records · Lunch and location details are available in the pop-up.`;
      table(['Agent','Date','Clock-in','Clock-out','Punctuality','Status',''], rows.map(row => [
        `<span class="alt-person">${escape(row.agent.name)}</span>`, escape(date(row.attendance_date)),
        escape(time(row.report_to_work_at)), escape(time(row.leave_office_at)),
        `${pill(row.punctuality)}${row.late_minutes ? `<span class="alt-person-sub">${escape(row.late_minutes)} min late</span>` : ''}`,
        pill(row.status), `<button class="alt-detail-button" data-agent-id="${escape(row.agent.user_id)}">Details<span class="alt-person-sub">${escape(row.agent.name)}</span></button>`]));
    }
  }
  function table(headers, rows) {
    $('altTable').innerHTML = rows.length ? `<table class="alt-table"><thead><tr>${headers.map(h=>`<th scope="col">${escape(h || 'Details')}</th>`).join('')}</tr></thead><tbody>${rows.map(row=>`<tr>${row.map((cell,i)=>`<td data-label="${escape(headers[i])}">${cell}</td>`).join('')}</tr>`).join('')}</tbody></table>` : '<div class="alt-empty">No records match these filters.</div>';
  }
  function location(event) {
    const geo = event.location || {};
    if (geo.status === 'granted' && Number.isFinite(geo.latitude) && Number.isFinite(geo.longitude)) {
      const coords = `${geo.latitude},${geo.longitude}`;
      return `<a href="https://www.google.com/maps?q=${encodeURIComponent(coords)}" target="_blank" rel="noopener noreferrer">View location ↗</a> <span>Accuracy ±${escape(geo.accuracy ?? '—')} m</span>`;
    }
    return `Location ${escape(geo.status || 'not recorded')}`;
  }
  function detail(id) {
    const agent = report.agents.find(a=>a.user_id===id);
    if (!agent) return;
    $('altDetailTitle').textContent = agent.name;
    $('altDetailSub').textContent = `${agent.phone} · ${date(report.report_from)} – ${date(report.report_to)}`;
    $('altDetailBody').innerHTML = `<div class="alt-metrics">${metric('Clock-ins',agent.reported_days,'Days reported')}${metric('Late arrivals',agent.late_days,`${agent.late_minutes} minutes total`,'alt-late')}${metric('On-time rate',agent.on_time_rate === null ? 'N/A' : agent.on_time_rate+'%','Assessed clock-ins only')}${metric('Not assessed',agent.unassessed_days,'No saved schedule')}</div>` +
      (agent.records.length ? agent.records.map(row=>`<article class="alt-day"><header><strong>${escape(date(row.attendance_date))}</strong><div>${pill(row.punctuality)} ${pill(row.status)}</div></header><div class="alt-day-times">${[['Clock-in',row.report_to_work_at],['Lunch start',row.lunch_start_at],['Lunch return',row.lunch_return_at],['Clock-out',row.leave_office_at]].map(([label,value])=>`<div><small>${label}</small><strong>${escape(time(value))}</strong></div>`).join('')}</div><p class="alt-muted">${row.late_minutes ? `${escape(row.late_minutes)} minutes late · ` : ''}${row.work_minutes === null ? 'Workday not closed' : `${hours(row.work_minutes)} logged`}${row.schedule?.expected_start_at ? ` · Expected ${escape(time(row.schedule.expected_start_at))} · ${escape(row.schedule.grace_minutes || 0)} min grace` : ''}</p><ul class="alt-events">${(row.events || []).map(event=>`<li><span>${escape(event.label || event.action)} · ${escape(time(event.at))}</span><span>${location(event)}</span></li>`).join('')}</ul></article>`).join('') : '<p class="alt-empty">No clock-ins recorded in this period.</p>') +
      `<div class="alt-notice"><strong>Missing clock-ins</strong><br>${!report.settings.tracking_from ? 'Tracking has not been enabled.' : agent.missing_dates.length ? agent.missing_dates.map(d=>escape(date(d))).join(' · ') : 'No missing clock-ins for completed scheduled days.'}</div>` +
      `<div class="alt-notice"><strong>Approved leave without a clock-in</strong><br>${agent.approved_absence_dates.length ? agent.approved_absence_dates.map(d=>escape(date(d))).join(' · ') : 'None in this period.'}</div>`;
    $('altDetail').showModal();
  }
  async function load() {
    if (!$('altFilters').reportValidity()) return;
    pending?.abort();
    const controller = new AbortController(); pending = controller;
    $('altRefresh').disabled = true;
    root.querySelector('.alt-report').setAttribute('aria-busy','true');
    $('altMessage').className = ''; $('altMessage').textContent = 'Loading attendance…';
    try {
      const params = new URLSearchParams(new FormData($('altFilters')));
      const response = await fetch(`${root.dataset.reportUrl}?${params}`,{signal:controller.signal,headers:{Accept:'application/json'}});
      if (!response.headers.get('content-type')?.includes('application/json')) throw new Error('Unable to load attendance. Check your session and try again.');
      const data = await response.json();
      if (!response.ok || !data.ok) throw new Error(data.message || data.error || 'Unable to load attendance.');
      report = data;
      const selected = $('altAgent').value;
      $('altAgent').replaceChildren(new Option('All my agents',''), ...data.agents.map(agent=>new Option(agent.name,agent.user_id)));
      if (data.agents.some(agent=>agent.user_id === selected)) $('altAgent').value = selected;
      root.querySelector('.alt-report').hidden = false;
      render();
      $('altMessage').textContent = data.agents.length ? '' : 'No agents are currently assigned to you.';
    } catch (error) {
      if (error.name === 'AbortError') return;
      report = null; root.querySelector('.alt-report').hidden = true;
      $('altMessage').className='alt-error'; $('altMessage').textContent=error.message;
    } finally {
      if (pending === controller) { $('altRefresh').disabled=false; root.querySelector('.alt-report').setAttribute('aria-busy','false'); }
    }
  }
  $('altFilters').addEventListener('submit',event=>{event.preventDefault();load();});
  ['altAgent','altShow'].forEach(id=>$(id).addEventListener('change',render));
  $('altSearch').addEventListener('input',render);
  root.querySelectorAll('[data-view]').forEach(button=>button.addEventListener('click',()=>{
    view=button.dataset.view;root.querySelectorAll('[data-view]').forEach(item=>item.setAttribute('aria-pressed',String(item===button)));render();
  }));
  $('altTable').addEventListener('click',event=>{const button=event.target.closest('[data-agent-id]');if(button)detail(button.dataset.agentId);});
  $('altHelp').addEventListener('click',()=>$('altHelpDialog').showModal());
  document.querySelectorAll('.alt-dialog').forEach(dialog=>{
    dialog.querySelector('[data-close-dialog]').addEventListener('click',()=>dialog.close());
    dialog.addEventListener('click',event=>{if(event.target===dialog){const r=dialog.getBoundingClientRect();if(event.clientX<r.left||event.clientX>r.right||event.clientY<r.top||event.clientY>r.bottom)dialog.close();}});
  });
  load();
})();
