(function () {
  'use strict';
  const $=id=>document.getElementById(id);
  const config=JSON.parse($('printerDevicesConfig').textContent);
  const devices=new Map();let nextCursor=null,listController=null,listVersion=0,deletedView=false;
  let editing=null,saving=false,agentController=null,agentVersion=0,historyVersion=0;
  let detectedName=null,detecting=false;
  const agentCursors=new Map();
  let excludedNames=config.bluetooth_exclusions||[];
  async function refreshExclusions(){const data=await api(`${config.api}/bluetooth-exclusions`);excludedNames=data.names;}
  function bluetoothOptions(){
    const names=[...new Set(excludedNames)].filter(name=>new TextEncoder().encode(name).length<=248);
    if(!names.length)return {acceptAllDevices:true};
    // Web Bluetooth requires positive filters with exclusionFilters. Match every
    // printable ASCII starting character, rather than narrowing by printer model
    // or GATT services. Also retain known non-ASCII name prefixes in this fleet.
    const prefixes=new Set(Array.from({length:95},(_,index)=>String.fromCharCode(32+index)));
    for(const name of names)prefixes.add(Array.from(name)[0]);
    return {filters:[...prefixes].map(namePrefix=>({namePrefix})),exclusionFilters:names.map(name=>({name}))};
  }
  const conditionNames={working:'Working',faulty:'Faulty'};
  const identifierNames={bluetooth_name:'Bluetooth',mac_address:'MAC',serial_number:'Serial',asset_tag:'Asset ID'};
  const fieldNames={display_name:'Name',...identifierNames,model:'Model',notes:'Notes',state:'Condition',printer_status:'Printer status',agent_id:'Agent ID',bluetooth_name_source:'Bluetooth name source'};
  const compact=matchMedia('(max-width:768px)');
  const collapse=()=>{if(compact.matches)document.querySelector('.sidebar')?.classList.add('collapsed');};
  collapse();compact.addEventListener('change',collapse);
  const message=(text,error=false)=>{const target=$('registryMessage');target.textContent=text;target.className=`my-3 ${error?'text-danger':'text-success'}`;};
  const date=value=>value?new Intl.DateTimeFormat('en-GH',{dateStyle:'medium',timeStyle:'short',timeZone:'Africa/Accra'}).format(new Date(value)):'—';
  async function api(url,options={}) {
    const response=await fetch(url,{...options,headers:{'Accept':'application/json',...(options.body?{'Content-Type':'application/json','X-Printer-Devices-CSRF':config.csrf}:{}),...options.headers}});
    if(!(response.headers.get('content-type')||'').includes('application/json'))throw new Error('Your session may have ended. Refresh and sign in again.');
    const data=await response.json();
    if(!response.ok||!data.ok)throw new Error(data.message||data.error||'Unable to complete this request.');
    return data;
  }
  const node=(tag,text,className)=>{const item=document.createElement(tag);if(text!==undefined)item.textContent=text;if(className)item.className=className;return item;};
  const cell=row=>{const td=node('td');td.dataset.label=['Printer','Identifiers',deletedView?'Deleted by':'Assigned agent','Printer status','Manage'][row.children.length];row.append(td);return td;};
  function renderRows() {
    const tbody=$('deviceRows');tbody.replaceChildren();
    if(!devices.size){const row=node('tr');const td=cell(row);td.colSpan=5;td.className='empty-row';td.textContent=deletedView?'No recently deleted printers.':'No printers found. Register a printer or adjust your filters.';tbody.append(row);return;}
    for(const device of devices.values()) {
      const row=node('tr');row.dataset.device=device.id;
      const name=cell(row),identity=node('div',undefined,'printer-identity'),icon=node('span',undefined,'printer-avatar');let colorHash=2166136261;for(const char of device.id)colorHash=Math.imul(colorHash^char.charCodeAt(0),16777619);
      colorHash=Math.imul(colorHash^(colorHash>>>16),0x85ebca6b);colorHash=Math.imul(colorHash^(colorHash>>>13),0xc2b2ae35);colorHash^=colorHash>>>16;
      const hue=((colorHash>>>0)/4294967296*360).toFixed(5);icon.style.setProperty('--printer-hue',hue);
      const photo=node('img');photo.src=config.image;photo.alt='';photo.width=72;photo.height=72;photo.loading='lazy';icon.append(photo);const title=node('div');title.append(node('strong',device.display_name),node('small',device.model||'Bluetooth printer'));identity.append(icon,title);name.append(identity);
      const ids=cell(row);
      for(const [key,label] of Object.entries(identifierNames))if(device[key]){
        ids.append(node('span',`${label}: ${device[key]}`,'identifier'));
        ids.append(node('small',key==='bluetooth_name'?(device.bluetooth_name_source||'Manually provided'):'Manually provided'));
      }
      const agent=cell(row);
      if(deletedView){agent.append(node('strong',device.deleted_by?.name||device.deleted_by?.id||'Unknown user'),node('small',device.deleted_by?.role||''),node('small',`Deleted ${date(device.deleted_at)}`));if(device.deleted_assignment?.agent)agent.append(node('small',`Previously assigned to ${device.deleted_assignment.agent.name}`));}
      else if(device.assigned_agent){agent.append(node('strong',device.assigned_agent.name),node('small',device.assigned_agent.branch||'Branch not recorded'),node('small',`Assigned ${date(device.assigned_at)}`));}
      else agent.append(node('span',device.state==='active'?'Available / unassigned':'Unassigned','unassigned-label'));
      const state=cell(row);state.append(node('span',conditionNames[device.printer_status],`condition ${device.printer_status}`),node('small',`Updated ${date(device.updated_at)}`));
      const actions=cell(row),buttons=node('div',undefined,'device-actions');
      const edit=node('button',device.agent_id?'Manage assignment':'Assign agent','btn btn-sm btn-outline-primary');edit.type='button';edit.onclick=()=>openForm(device);
      edit.setAttribute('aria-label',`${device.agent_id?'Manage assignment':'Assign agent'}: ${device.display_name}`);
      const history=node('button','History','btn btn-sm btn-outline-secondary');history.type='button';history.onclick=()=>openHistory(device);
      if(deletedView){const restore=node('button','Restore','btn btn-sm btn-outline-primary');restore.type='button';restore.setAttribute('aria-label',`Restore: ${device.display_name}`);restore.onclick=()=>changeDeletion(device,restore,true);buttons.append(restore,history);}
      else {buttons.append(edit,history);
        if(device.agent_id){const back=node('button','Return','btn btn-sm btn-outline-secondary');back.type='button';back.onclick=()=>returnPrinter(device,back);buttons.append(back);}
        const remove=node('button','Delete','btn btn-sm btn-outline-danger');remove.type='button';remove.setAttribute('aria-label',`Delete: ${device.display_name}`);remove.onclick=()=>changeDeletion(device,remove,false);buttons.append(remove);
      }
      actions.append(buttons);tbody.append(row);
    }
  }
  async function loadDevices(more=false) {
    listController?.abort();const controller=new AbortController();listController=controller;const version=++listVersion;
    $('registryLoading').textContent='Loading printers…';$('loadMoreDevices').disabled=true;
    try {
      const query=new URLSearchParams({q:$('deviceSearch').value.trim(),printer_status:$('conditionFilter').value,custody:deletedView?'':$('custodyFilter').value,view:deletedView?'deleted':'active'});
      if(more&&nextCursor)query.set('after',nextCursor);
      const data=await api(`${config.api}?${query}`,{signal:controller.signal});if(version!==listVersion)return;
      if(!more)devices.clear();for(const row of data.devices)devices.set(row.id,row);
      nextCursor=data.next_cursor;renderRows();
      for(const [key,value] of Object.entries(data.summary)){const metric=$('metric-'+key);if(metric)metric.textContent=value;}
      $('registryLoading').textContent=`${devices.size} ${deletedView?'deleted ':''}printer${devices.size===1?'':'s'} shown. Fleet totals exclude deleted printers.`;
      $('loadMoreDevices').hidden=!nextCursor;
    }catch(error){if(error.name!=='AbortError'){message(error.message,true);$('registryLoading').textContent='Could not load printers. Use Refresh to retry.';}}
    finally{if(version===listVersion)$('loadMoreDevices').disabled=false;}
  }
  // Registration must remain usable even if the optional search widget fails.
  const agentSelect=window.jQuery?.fn?.select2?window.jQuery('#assignedAgent'):null;
  let agentSearchReady=false;
  try {agentSelect?.select2({
    dropdownParent:window.jQuery('#deviceDialog'),width:'100%',allowClear:true,
    placeholder:'Type to find an agent',minimumInputLength:1,
    language:{inputTooShort:()=> 'Start typing an agent name, phone or branch.',noResults:()=> 'No matching agents found.'},
    ajax:{delay:250,
      data:params=>({q:params.term||'',page:params.page||1,after:agentCursors.get(`${params.term||''}:${params.page||1}`)||''}),
      transport:(params,success,failure)=>{
        agentController?.abort();const controller=new AbortController();agentController=controller;const version=++agentVersion;
        const term=params.data.q,page=params.data.page;
        const query=new URLSearchParams({q:term});if(params.data.after)query.set('after',params.data.after);
        api(`${config.agents}?${query}`,{signal:controller.signal}).then(data=>{
          if(version!==agentVersion)return;
          agentCursors.set(`${term}:${page+1}`,data.next_cursor);
          $('agentSearchMessage').textContent='Select an agent, or clear the field to leave the printer unassigned.';
          success({results:data.agents.map(agent=>({id:agent.id,
            text:[agent.name,agent.phone,agent.branch].filter(Boolean).join(' | ')+(agent.printer_id&&agent.printer_id!==editing?.id?' - already has '+agent.printer_name:''),
            disabled:!!(agent.printer_id&&agent.printer_id!==editing?.id)})),pagination:{more:!!data.next_cursor}});
        }).catch(error=>{if(error.name!=='AbortError'){$('agentSearchMessage').textContent=error.message;failure('error');}});
        return {abort:()=>controller.abort()};
      }
    }
  });agentSearchReady=!!agentSelect;}catch(error){console.error('Printer agent search could not initialize',error);}
  if(agentSearchReady)agentSelect.on('select2:open',()=>requestAnimationFrame(()=>$('deviceDialog').querySelector('.select2-search__field')?.focus()));
  function openForm(device=null) {
    detectedName=null;$('detectedPrinterInfo').hidden=true;$('detectedPrinterInfo').textContent='';
    editing=device;$('deviceForm').reset();$('deviceFormMessage').textContent='';agentController?.abort();agentVersion++;agentCursors.clear();
    $('assignedAgent').replaceChildren(new Option('Unassigned',''));if(agentSearchReady)agentSelect.val(null).trigger('change');
    $('agentSearchMessage').textContent=agentSearchReady?'Start typing a name, phone number or branch. Leave empty to keep this printer unassigned.':'Agent search did not load. Reload the page to select an agent, or save this printer unassigned.';
    if(device){
      for(const control of $('deviceForm').elements)if(control.name&&device[control.name]!==undefined&&control.name!=='agent_id')control.value=device[control.name];
      if(device.assigned_agent){$('assignedAgent').append(new Option(device.assigned_agent.name,device.agent_id));$('assignedAgent').value=device.agent_id;}
    }
    if(agentSearchReady)agentSelect.trigger('change');
    $('deviceDialogTitle').textContent=device?'Manage Printer':'Add Printer';$('savePrinter').textContent=device?'Save Changes':'Add Printer';
    $('deviceDialog').showModal();
  }
  function detectionSupport() {
    let text;
    if(!window.isSecureContext)text='Name detection requires HTTPS on the phone. Use your secure SmartLiving website.';
    else if(!navigator.bluetooth?.requestDevice)text='This browser does not provide Web Bluetooth. Try Chrome on Android over HTTPS; Classic-only printers still cannot expose their names.';
    else text='Bluetooth discovery requires a discoverable BLE printer. Classic-only printers may not appear; use Add manually with the name on the printer or self-test receipt.';
    $('bluetoothDetectionSupport').textContent=text;
    $('detectPrinterName').disabled=detecting;
  }
  async function detectPrinterName() {
    if(detecting)return;
    if(!window.isSecureContext||!navigator.bluetooth?.requestDevice){
      openForm();$('detectedPrinterInfo').textContent=$('bluetoothDetectionSupport').textContent+' You can enter the printer name here to register it manually.';$('detectedPrinterInfo').hidden=false;return;
    }
    detecting=true;detectionSupport();
    try {
      // Call the chooser directly in the user's gesture. Web Serial has no name
      // property. Web Bluetooth discovers BLE devices only; never invent a name.
      const device=await navigator.bluetooth.requestDevice(bluetoothOptions());
      const name=typeof device.name==='string'?device.name.trim():'';
      if(!name)throw new Error('The selected device did not expose a Bluetooth name. It cannot be registered automatically by name.');
      if(name.length>100)throw new Error('The selected Bluetooth name exceeds the register\'s 100-character limit.');
      await refreshExclusions();
      if(excludedNames.some(registered=>registered.toLowerCase()===name.toLowerCase())){message(`${name} is already added to SmartLiving. Select a different printer, or manage this printer in the register or Recently deleted.`,true);return;}
      openForm();detectedName=name;$('displayName').value=name;$('bluetoothName').value=name;
      $('detectedPrinterInfo').textContent=`Bluetooth printer selected: ${name}. Its name is ready. Choose an agent below and save.`;
      $('detectedPrinterInfo').hidden=false;message('Bluetooth name filled automatically. Review and save the printer record.');
    }catch(error){
      message(error.name==='NotFoundError'?'No Bluetooth printer selected. Only discoverable BLE devices appear; the browser cannot retrieve names from Classic-only serial printers.':error.message,true);
    }finally{detecting=false;detectionSupport();}
  }
  $('deviceForm').addEventListener('submit',async event=>{
    event.preventDefault();if(saving)return;
    const body=Object.fromEntries(new FormData(event.currentTarget));
    if(!Object.keys(identifierNames).some(key=>(body[key]??editing?.[key]??'').trim())){$('deviceFormMessage').textContent='Enter the printer Bluetooth name before saving.';return;}
    if(editing)body.revision=editing.revision;
    if(detectedName&&body.bluetooth_name.trim()===detectedName)body.bluetooth_detection={name:detectedName};
    saving=true;$('savePrinter').disabled=true;$('deviceDialog').querySelectorAll('[data-close]').forEach(b=>b.disabled=true);$('deviceFormMessage').textContent='Saving…';
    try {
      const data=await api(editing?`${config.api}/${editing.id}`:config.api,{method:editing?'PATCH':'POST',body:JSON.stringify(body)});
      $('deviceDialog').close();message(`${data.device.display_name} saved successfully.`);await refreshExclusions();await loadDevices();
    }catch(error){$('deviceFormMessage').textContent=error.message;}
    finally{saving=false;$('savePrinter').disabled=false;$('deviceDialog').querySelectorAll('[data-close]').forEach(b=>b.disabled=false);}
  });
  $('deviceDialog').addEventListener('cancel',event=>{if(saving)event.preventDefault();});
  $('deviceDialog').addEventListener('close',()=>{if(agentSearchReady)agentSelect.select2('close');agentController?.abort();agentVersion++;});
  $('bluetoothName').addEventListener('input',()=>{
    if(detectedName&&$('bluetoothName').value.trim()!==detectedName){detectedName=null;$('detectedPrinterInfo').textContent='Bluetooth name was edited; it will be saved as manually provided.';}
  });
  async function returnPrinter(device,button) {
    if(!confirm(`Record ${device.display_name} as returned by ${device.assigned_agent.name}? This releases the agent's current printer assignment.`))return;
    button.disabled=true;
    try{await api(`${config.api}/${device.id}`,{method:'PATCH',body:JSON.stringify({revision:device.revision,agent_id:'',handover_note:'Recorded as returned from the register.'})});message(`${device.display_name} returned and available for reassignment.`);await loadDevices();}
    catch(error){message(error.message,true);button.disabled=false;}
  }
  async function changeDeletion(device,button,restore) {
    if(!restore&&!confirm(`Move ${device.display_name} to Recently deleted? Its agent assignment will be released. You can restore the printer later.`))return;
    button.disabled=true;
    try {await api(`${config.api}/${device.id}${restore?'/restore':''}`,{method:restore?'POST':'DELETE',body:JSON.stringify({revision:device.revision})});message(restore?`${device.display_name} restored. Select an agent to assign it again.`:`${device.display_name} moved to Recently deleted.`);await refreshExclusions();await loadDevices();}
    catch(error){message(error.message,true);button.disabled=false;}
  }
  function setView(deleted) {
    deletedView=deleted;nextCursor=null;
    for(const [id,selected] of [['activePrinters',!deleted],['deletedPrinters',deleted]]){$(id).classList.toggle('selected',selected);$(id).setAttribute('aria-pressed',String(selected));}
    $('agentColumnHeading').textContent=deleted?'Deleted by':'Assigned agent';$('custodyFilter').disabled=deleted;
    loadDevices();
  }
  async function openHistory(device) {
    const version=++historyVersion;
    $('historyTitle').textContent=`History · ${device.display_name}`;$('printerHistory').replaceChildren();$('historyMessage').textContent='Loading history…';$('historyDialog').showModal();
    try {
      const data=await api(`${config.api}/${device.id}/history`);
      if(!$('historyDialog').open||version!==historyVersion)return;
      $('historyMessage').textContent=`Latest ${data.history.length} of ${data.total} recorded changes. Times shown in Ghana time.`;
      for(const event of data.history){
        const item=node('article',undefined,'history-event');item.append(node('strong',event.action.charAt(0).toUpperCase()+event.action.slice(1)),node('p',`${date(event.at)} · ${event.actor.name||event.actor.id}`));
        if(event.from_agent?.id!==event.to_agent?.id)item.append(node('p',`${event.from_agent?.name||'Unassigned'} → ${event.to_agent?.name||'Unassigned'}`));
        for(const [field,change] of Object.entries(event.changes))if(field!=='agent_id')item.append(node('p',`${fieldNames[field]||field}: ${change.from||'—'} → ${change.to||'—'}`));
        if(event.note)item.append(node('p',event.note));$('printerHistory').append(item);
      }
    }catch(error){if(version===historyVersion)$('historyMessage').textContent=error.message;}
  }
  document.querySelectorAll('[data-close]').forEach(button=>button.onclick=()=>$(button.dataset.close).close());
  $('registerPrinter').onclick=()=>openForm();$('refreshDevices').onclick=()=>{refreshExclusions().catch(error=>message(error.message,true));loadDevices();};$('loadMoreDevices').onclick=()=>loadDevices(true);
  $('detectPrinterName').onclick=detectPrinterName;detectionSupport();
  $('activePrinters').onclick=()=>setView(false);$('deletedPrinters').onclick=()=>setView(true);
  let searchTimer;
  $('deviceSearch').oninput=()=>{clearTimeout(searchTimer);searchTimer=setTimeout(()=>loadDevices(),250);};
  $('conditionFilter').onchange=()=>loadDevices();$('custodyFilter').onchange=()=>loadDevices();$('registryFilters').onsubmit=event=>{event.preventDefault();loadDevices();};
  loadDevices();
})();
