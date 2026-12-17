(() => {
  'use strict';
  const root=document.querySelector('.at-page[data-token]');if(!root)return;
  const $=id=>document.getElementById(id);
  const rows=[...document.querySelectorAll('[data-audit-row]')];
  const cash=cents=>(cents/100).toLocaleString('en-GH',{minimumFractionDigits:2,maximumFractionDigits:2});
  let dirty=false,saving=false,tab='ongoing',timer=null,revision=0,editVersion=0;
  const cents=value=>{if(!/^\d+(?:\.\d{1,2})?$/.test(value))return null;const [whole,fraction='']=value.split('.');return Number(whole)*100+Number(fraction.padEnd(2,'0'));};
  function totals(){
    let count=0,total=0;
    rows.forEach(row=>{
      const input=row.querySelector('.at-card-amount'),cell=row.querySelector('.at-row-difference');
      const amount=cents(input.value),valid=amount!==null&&input.validity.valid;
      if(input.value&&!valid)input.setAttribute('aria-invalid','true');else input.removeAttribute('aria-invalid');
      cell.textContent=valid?cash(amount-Number(row.dataset.appCents)):'—';
      cell.className='at-money at-row-difference'+(valid?(amount>Number(row.dataset.appCents)?' at-positive':amount<Number(row.dataset.appCents)?' at-negative':' at-zero'):'');
      if(valid){count++;total+=amount-Number(row.dataset.appCents);}
    });
    $('atReviewedCount').textContent=count.toLocaleString();$('atDifference').textContent='GHS '+cash(total);
  }
  function filter(){
    const q=$('atSearch').value.trim().toLowerCase();
    const panel=document.querySelector(`[data-panel="${tab}"]`);
    let count=0;
    panel.querySelectorAll('tbody tr').forEach(row=>{row.hidden=!!q&&!row.textContent.toLowerCase().includes(q);if(!row.hidden)count++;});
    $('atSearchEmpty').hidden=count>0;
  }
  document.querySelector('.at-tabs').addEventListener('click',event=>{
    const button=event.target.closest('[data-tab]');if(!button)return;
    tab=button.dataset.tab;
    document.querySelectorAll('[data-tab]').forEach(el=>el.setAttribute('aria-pressed',String(el===button)));
    document.querySelectorAll('[data-panel]').forEach(el=>el.hidden=el.dataset.panel!==tab);
    $('atTableTitle').textContent=button.childNodes[0].textContent.trim();filter();
  });
  $('atSearch').addEventListener('input',filter);
  root.addEventListener('input',event=>{if(event.target.matches('.at-card-amount,.at-remarks')){
    dirty=true;editVersion++;totals();clearTimeout(timer);
    $('atSave').textContent='Unsaved changes';
    timer=setTimeout(()=>saveEntries(true),900);
  }});
  root.addEventListener('focusout',event=>{if(event.target.matches('.at-card-amount,.at-remarks')&&dirty){clearTimeout(timer);timer=setTimeout(()=>saveEntries(true),100);}});
  window.addEventListener('beforeunload',event=>{if(dirty){event.preventDefault();event.returnValue='';}});
  async function saveEntries(automatic=false){
    if(saving||!dirty)return;
    const version=editVersion;
    const entered=[];
    for(const row of rows){
      const input=row.querySelector('.at-card-amount'),remarks=row.querySelector('.at-remarks');
      if(input.value&&(cents(input.value)===null||!input.validity.valid)){
        if(automatic){$('atMessage').className='at-error';$('atMessage').textContent='Enter a valid amount to save automatically.';return;}
        const panel=row.closest('[data-panel]');document.querySelector(`[data-tab="${panel.dataset.panel}"]`).click();
        $('atSearch').value='';filter();input.focus();$('atMessage').className='at-error';$('atMessage').textContent='Enter a valid card amount with at most two decimal places.';return;
      }
      if(input.value||remarks.value.trim())entered.push({customer_id:row.dataset.customer,product_index:Number(row.dataset.productIndex),card_amount:input.value,remarks:remarks.value.trim()});
    }
    if(!entered.length){$('atMessage').className='at-error';$('atMessage').textContent='Enter at least one physical card amount or remark before saving.';return;}
    saving=true;$('atSave').disabled=true;$('atSave').textContent='Saving audit log...';$('atMessage').textContent='';
    try{
      const response=await fetch(root.dataset.saveUrl,{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-Agent-Audit-CSRF':root.dataset.csrf},body:JSON.stringify({token:root.dataset.token,rows:entered,autosave:true,revision})});
      const data=await response.json().catch(()=>null);if(!response.ok||!data?.ok)throw new Error(data?.message||'The audit log could not be confirmed. Keep this table open and try saving again.');
      revision=data.revision;dirty=editVersion!==version;$('atMessage').className='';$('atMessage').textContent=data.message+' ';
      try{localStorage.setItem('agentAuditLogSaved',String(Date.now()));}catch(error){/* Saving works when browser storage is unavailable. */}
      const link=document.createElement('a');link.href=data.url;link.textContent='View saved audit log';$('atMessage').append(link);
      $('atSave').textContent=dirty?'Saving latest changes...':'All changes saved';
    }catch(error){$('atMessage').className='at-error';$('atMessage').textContent=error.message||'Check your connection and try again.';$('atSave').disabled=false;$('atSave').textContent='Save audit log';}
    finally{saving=false;$('atSave').disabled=false;if(dirty&&editVersion!==version){clearTimeout(timer);timer=setTimeout(()=>saveEntries(true),250);}}
  }
  $('atSave').addEventListener('click',()=>{clearTimeout(timer);saveEntries(false);});
})();
