'use strict';
let state={items:[],stages:[],sources:[],jobs:[]},current=null,busy=false;
const $=id=>document.getElementById(id);
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const assessmentKeys=['budget_amount','currency','budget_unit','fee_percent','effort_min','effort_max','inr_rate','deadline'];
function assessmentValues(form){
 const overrides={...(state.items.find(x=>x.id===current)?.assessment||{})};
 for(const k of assessmentKeys){const input=form.elements[k];if(input.value===input.dataset.initial)continue;if(input.value==='')delete overrides[k];else overrides[k]=input.value;}
 return overrides;
}
function rankingEligible(x){
 const r=x.ranking;
 for(const [id,value,minimum] of [['min-budget',r.gross_project_inr,true],['max-hours',r.effort_max,false],['max-age',r.age_days,false],['min-hourly',r.net_hourly_inr,true]]){
  const raw=$(id).value;if(raw==='')continue;const threshold=Number(raw);
  if(value===null||value===undefined||(minimum?value<threshold:value>threshold))return false;
 }
 return true;
}
function initializePreferences(){const form=$('ranking-preferences');if(form.dataset.ready)return;for(const [k,v] of Object.entries(state.preferences||{}))if(form.elements[k])form.elements[k].value=v;form.dataset.ready='yes';}
function mountRanking(x){
 const r=x.ranking,a=r.inputs,form=$('edit-form');
 const input=(key,label,type='number',extra='')=>`<label>${label}<input name="${key}" type="${type}" value="${esc(a[key]??'')}" ${extra}></label>`;
 form.insertAdjacentHTML('afterbegin',`<fieldset><legend>Editable ranking inputs</legend><p>${r.provisional?'Provisional: '+esc(r.uncertainties.join('; ')):'All ranking inputs supplied; actual effort and return remain unverified.'}</p><p>Planning range: ${r.effort_min}–${r.effort_max} hours · about ${r.weeks_needed} weeks at your capacity. After entered fees: ${r.net_hourly_inr===null?'Unknown':'₹'+r.net_hourly_inr+'/hour'}; target ₹${r.target_hourly}/hour.</p>${input('budget_amount','Conservative budget amount (use lower bound)','number','min="0" step="any"')}${input('currency','Currency code, e.g. INR or USD','text','maxlength="3"')}<label>Budget unit<select name="budget_unit"><option value="project" ${a.budget_unit!=='hour'?'selected':''}>Whole project</option><option value="hour" ${a.budget_unit==='hour'?'selected':''}>Per hour</option></select></label>${input('fee_percent','Total effective platform fee (%) — include fixed fees; blank if unknown','number','min="0" max="100" step="any"')}${input('inr_rate','INR per 1 currency unit (manual estimate; INR uses 1)','number','min="0.000001" step="any"')}${input('effort_min','Minimum estimated hours (suggested '+r.effort_min+')','number','min="0.1" step="any"')}${input('effort_max','Maximum estimated hours (suggested '+r.effort_max+')','number','min="0.1" step="any"')}${input('deadline','Confirmed delivery deadline','date')}<p>Save changes to recalculate. Estimates are local planning inputs, not verified listing facts or live exchange rates.</p></fieldset>`);
 for(const k of assessmentKeys)form.elements[k].dataset.initial=form.elements[k].value;
 const flags=document.createElement('p');flags.textContent='Client review: '+r.client_flags.join('; ');form.before(flags);
}
async function api(action,data){const r=await fetch('/api/'+action,{method:'POST',headers:{'Content-Type':'application/json','X-LeadDesk-Token':state.token},body:JSON.stringify(data)});const result=await r.json();if(!r.ok)throw Error(result.error||'Request failed');return result;}
function render(){
 const term=$('search').value.toLowerCase(),category=$('category').value,stage=$('stage').value;
 const items=state.items.filter(x=>rankingEligible(x)&&(!category||x.ranking.category===category)&&(!stage||x.status===stage)&&[x.title,x.skills,x.client,x.description].join(' ').toLowerCase().includes(term));
 $('count').textContent=items.length+' matching opportunities · '+state.items.length+' saved';
 $('results').innerHTML=items.map(x=>`<article><h2>${esc(x.title)}</h2><p>${esc(x.source)} · ${esc(x.kind)} · ${esc(x.ranking.category)} · ${esc(x.status)}</p><p>Budget: ${esc(x.budget)} | Location: ${esc(x.location)}</p><p>Posted: ${esc(x.published||'Unknown')} | Priority estimate: ${x.ranking.score}/100${x.ranking.provisional?' · Provisional':''} | After platform fees: ${x.ranking.net_hourly_inr===null?'Unknown':'₹'+x.ranking.net_hourly_inr+'/hour'}</p><p>${esc(x.description.slice(0,220))}${x.description.length>220?'…':''}</p><button data-open="${x.id}">Review opportunity</button> <a href="${esc(x.url)}" target="_blank" rel="noopener noreferrer">Open on ${esc(x.source)}</a></article>`).join('')||'<p>No matching opportunities. Click Find opportunities or add a listing you found.</p>';
 $('sources').innerHTML=state.sources.map(x=>`<p><strong>${esc(x.source)}</strong>: ${esc(x.status)}${x.count!==undefined?' · '+x.count+' relevant listings':''} — ${esc(x.message)}</p>`).join('')||'<p>No sources checked yet.</p>';
 const running=state.jobs.find(x=>x.title==='Find website and app work'&&['queued','running'].includes(x.status));
 $('refresh').disabled=!!running||busy;
 if(running)$('message').textContent=running.message;
}
async function load(){const r=await fetch('/api/opportunity-state');if(!r.ok)throw Error('Could not load saved opportunities.');state=await r.json();initializePreferences();if(!$('stage').dataset.ready){$('stage').innerHTML+='<option>'+state.stages.map(esc).join('</option><option>')+'</option>';$('stage').dataset.ready='yes';}render();}
function details(id){current=Number(id);const x=state.items.find(x=>x.id===current);if(!x)return;
 $('detail-body').innerHTML=`<h2>${esc(x.title)}</h2><p>Source: <a href="${esc(x.url)}" target="_blank" rel="noopener noreferrer">${esc(x.source)} original listing</a> · ${esc(x.kind)}</p><p>Client: ${esc(x.client)} | Budget: ${esc(x.budget)}</p><p>Location: ${esc(x.location)} | Deadline: unknown — check original listing</p><p>Requested skills: ${esc(x.skills||'Not stated')}</p><h3>Why this is ranked ${x.ranking.score}/100</h3><ul>${x.ranking.parts.map(p=>`<li>${esc(p.label)}: ${p.value}/${p.max}</li>`).join('')}</ul><h3>Check before applying</h3><ul>${x.ranking.questions.map(q=>`<li>${esc(q)}</li>`).join('')}</ul><div class="description">${esc(x.description||'No description supplied. Read the original listing.')}</div><form id="edit-form"><label>Status<select name="status">${state.stages.map(s=>`<option ${s===x.status?'selected':''}>${esc(s)}</option>`).join('')}</select></label><label>Your notes<textarea name="notes" rows="3">${esc(x.notes)}</textarea></label><label>Proposal draft — edit and verify before using<textarea name="proposal" rows="9">${esc(x.proposal)}</textarea></label><button id="draft" type="button">${x.proposal?'Replace with starter draft':'Prepare starter draft'}</button> <button type="submit">Save changes</button><p id="edit-message" role="status"></p></form>`;
 mountRanking(x);
 if(!$('detail').open)$('detail').showModal();
}
$('refresh').onclick=async()=>{busy=true;render();try{await api('opportunity-refresh',{});$('message').textContent='Finding posted projects…';await load();}catch(e){$('message').textContent=e.message;}finally{busy=false;render();}};
$('add').onclick=()=>{$('add-error').textContent='';$('add-dialog').showModal();};
$('cancel').onclick=()=>$('add-dialog').close();$('close').onclick=()=>$('detail').close();
for(const id of ['search','category','stage'])$(id).addEventListener('input',render);
for(const id of ['min-budget','max-hours','max-age','min-hourly'])$(id).addEventListener('input',render);
$('ranking-preferences').onsubmit=async e=>{e.preventDefault();try{await api('opportunity-preferences',Object.fromEntries(new FormData(e.target)));await load();$('message').textContent='Ranking preferences saved. All opportunities recalculated.';}catch(err){$('message').textContent=err.message;}};
$('results').onclick=e=>{const b=e.target.closest('[data-open]');if(b)details(b.dataset.open);};
$('detail-body').addEventListener('click',async e=>{if(e.target.id!=='draft')return;try{const draft=await api('opportunity-proposal',{id:current});$('edit-form').elements.proposal.value=draft.proposal;$('edit-message').textContent='Starter draft prepared. Edit it, then save. Nothing has been submitted.';}catch(err){$('edit-message').textContent=err.message;}});
$('detail-body').addEventListener('submit',async e=>{e.preventDefault();try{await api('opportunity-edit',{id:current,...Object.fromEntries(new FormData(e.target)),assessment:assessmentValues(e.target)});await load();details(current);$('edit-message').textContent='Saved locally. Ranking recalculated. Apply on the original source when ready.';}catch(err){$('edit-message').textContent=err.message;}});
$('add-form').onsubmit=async e=>{e.preventDefault();try{const result=await api('opportunity-add',Object.fromEntries(new FormData(e.target)));await load();$('add-dialog').close();e.target.reset();details(result.opportunity.id);}catch(err){$('add-error').textContent=err.message;}};
load().then(()=>$('message').textContent='Saved opportunities loaded. Sources refresh only when you click Find opportunities.').catch(e=>$('message').textContent=e.message);
setInterval(async()=>{try{const active=state.jobs.some(x=>x.title==='Find website and app work'&&['queued','running'].includes(x.status));if(active){await load();if(!state.jobs.some(x=>x.title==='Find website and app work'&&['queued','running'].includes(x.status)))$('message').textContent='Refresh finished. Review source status and listing availability.';}}catch(e){$('message').textContent=e.message;}},2000);
