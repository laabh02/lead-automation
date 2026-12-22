'use strict';

const paths = {
  search:'M21 21l-4.4-4.4M19 10.5a8.5 8.5 0 1 1-17 0 8.5 8.5 0 0 1 17 0Z',
  mail:'M3 5h18v14H3z M3 5l9 8 9-8',
  clock:'M12 8v5l3 2 M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0Z',
  settings:'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8Z M9 3l-1 3-3 1-2 3 2 3v3l3 2 3-1 3 1 3-2v-3l2-3-2-3-3-1-1-3Z',
  shield:'M12 2l8 4v6c0 5-8 10-8 10S4 17 4 12V6l8-4Z M8 12l3 3 5-6',
  chevron:'M9 5l7 7-7 7',
  flask:'M9 2h6 M10 2v7l-6 10a2 2 0 0 0 2 3h12a2 2 0 0 0 2-3L14 9V2 M7 15h10',
  plus:'M12 5v14 M5 12h14',
  arrow:'M5 12h14 M13 6l6 6-6 6',
  external:'M14 3h7v7 M21 3L10 14 M10 3H3v18h18v-7',
  download:'M12 3v12 M7 10l5 5 5-5 M4 16v5h16v-5',
  upload:'M12 16V4 M7 9l5-5 5 5 M4 16v5h16v-5',
  check:'M5 12l4 4L19 6',
  close:'M6 6l12 12 M18 6L6 18',
  globe:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0Z M2 12h20 M12 2c6 6 6 14 0 20-6-6-6-14 0-20Z',
  list:'M9 5h12 M9 12h12 M9 19h12 M3 5h1 M3 12h1 M3 19h1',
  send:'M22 2L9 15 M22 2l-8 20-5-7-7-5L22 2Z',
  info:'M12 11v6 M12 7h.01 M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0Z',
  spark:'M12 3l3 6 6 3-6 3-3 6-3-6-6-3 6-3 3-6Z',
  browser:'M3 4h18v16H3z M3 9h18 M6 6.5h.01 M9 6.5h.01 M8 15l3 3 5-5',
  refresh:'M20 7v5h-5 M4 17v-5h5 M6.1 6.1A8 8 0 0 1 20 12 M4 12a8 8 0 0 0 13.9 5.9',
  stop:'M8 3h8l5 5v8l-5 5H8l-5-5V8l5-5Z M8 8l8 8 M16 8l-8 8',
};
function icon(name){return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[name]||paths.info}"/></svg>`;}
function esc(value){return String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function link(url,label){try{const u=new URL(url);if(!['http:','https:'].includes(u.protocol))return '';return `<a href="${esc(u.href)}" target="_blank" rel="noopener noreferrer">${esc(label)} ${icon('external')}</a>`;}catch{return '';}}
function initials(name){return String(name).trim().split(/\s+/).slice(0,2).map(x=>x[0]||'').join('').toUpperCase();}
function date(value){if(!value)return '—';return new Intl.DateTimeFormat(undefined,{dateStyle:'medium',timeStyle:'short'}).format(new Date(value));}
function pill(text,tone=''){return `<span class="pill ${tone}">${esc(text)}</span>`;}
function badge(status){const labels={draft:['Needs approval','amber'],approved:['Approved','green'],simulated:['Simulated','violet'],sent:['Sent to Gmail','green'],sending:['Sending','amber'],uncertain:['Check Gmail Sent','red'],cancelled:['Stopped',''],checked:['Checked','green'],sample:['Sample','violet'],limited:['Manual review','amber'],unavailable:['Check unavailable',''],skipped:['Check skipped','']};const [label,tone]=labels[status]||[status||'Not checked',''];return pill(label,tone);}

let state=null;
let view=['leads','outreach','activity','settings'].includes(location.hash.slice(1))?location.hash.slice(1):'leads';
let searchText='', leadFilter='active', selectedLeads=new Set(), selectedDraft=null;
let composerDirty=false, detailId=null, reviewSnapshot=[], reviewKind='approve', reviewMode='simulation';
let toastTimer, polling=false;
const dismissedJobs=new Set(), notifiedJobs=new Set();
const page=document.getElementById('page'), modal=document.getElementById('modal');
let leadsRoot=null, leadMap=null, leadPresentation='map', leadScope='area', discoveryInitialized=false;
const discovery=new LeadDiscovery.DiscoveryController({discover:params=>api('discover',params),changed:()=>refreshLeadArea(),failed:error=>toast(error.message,true)});

function initializeDiscovery(){
  if(discoveryInitialized)return;discoveryInitialized=true;
  discovery.restore(state.latest_search);
}
async function refreshSearch(){
  if(!discovery.search)return;
  const id=discovery.search.id;
  if(String(state.latest_search?.id)===String(id)){discovery.update(state.latest_search);return;}
  const response=await fetch('/api/search/'+encodeURIComponent(id));
  if(response.ok)discovery.update(await response.json());
}
function distance(lead){
  let metres=null;
  if(discovery.point&&Number.isFinite(lead.latitude)&&Number.isFinite(lead.longitude)){
    const rad=n=>n*Math.PI/180, a=rad(lead.latitude-discovery.point[0]),b=rad(lead.longitude-discovery.point[1]);
    metres=6371000*2*Math.asin(Math.min(1,Math.sqrt(Math.sin(a/2)**2+Math.cos(rad(discovery.point[0]))*Math.cos(rad(lead.latitude))*Math.sin(b/2)**2)));
  }
  return Number.isFinite(metres)?(metres<1000?Math.round(metres)+' m':(metres/1000).toFixed(1)+' km')+' from selected point':'';
}
function websiteLabels(lead){return `<div class="website-labels">${lead.website_status==='social_only'?pill('Social only','amber'):lead.website_status==='no_website_listed'?pill('No website listed','amber'):''}${lead.provisional||lead.opportunity?.provisional?pill('Provisional','violet'):''}</div>`;}
function scoreBreakdown(lead){const parts=lead.audit?.score_parts||lead.opportunity?.score_parts||lead.opportunity?.parts||[];return parts.length?`<details class="score-breakdown"><summary>How this estimated opportunity score was calculated</summary>${parts.map(p=>`<div class="score-part"><span>${esc(p.label)}</span><strong>${esc(p.value)}/${esc(p.max)}</strong></div>`).join('')}<p class="review-help">This estimate helps prioritise research. It does not measure buying intent, budget or actual ROI. Chains and independent businesses use the same criteria.</p></details>`:'';}
function renderDiscoveryArea(){return `<section class="area-discovery" aria-label="Discover businesses by area"><div class="area-controls"><label class="category-control" for="map-category">Business category<select id="map-category">${state.categories.map(c=>`<option ${c===discovery.category?'selected':''}>${esc(c)}</option>`).join('')}</select></label><label for="map-radius">Search radius<select id="map-radius">${[1,5,10,25].map(n=>`<option value="${n}" ${n===discovery.radius?'selected':''}>${n} km</option>`).join('')}</select></label><label for="map-limit">Maximum businesses<select id="map-limit">${[10,25,50].map(n=>`<option value="${n}" ${n===discovery.limit?'selected':''}>${n} businesses</option>`).join('')}</select></label><div class="view-switch" aria-label="Results view"><button data-action="lead-view" data-presentation="map" aria-pressed="${leadPresentation==='map'}">Map</button><button data-action="lead-view" data-presentation="list" aria-pressed="${leadPresentation==='list'}">List</button></div></div><div id="map-layout" class="map-layout" ${leadPresentation==='list'?'hidden':''}><div id="lead-map" class="lead-map" role="region" aria-label="Business discovery map. Click a point to search nearby; coordinate controls are available beside the map."></div><aside class="map-side"><h3>Choose your search area</h3><p>Click the map to search nearby. Moving or zooming the map keeps your results.</p><div class="city-shortcuts">${Object.keys(state.city_locations||{}).map(city=>`<button data-action="city-area" data-city="${esc(city)}">${esc(city)}</button>`).join('')}</div><details class="coordinates"><summary>Use latitude & longitude</summary><form id="coordinate-form"><label for="map-latitude">Latitude<input id="map-latitude" name="latitude" type="number" step="any" min="-90" max="90" required placeholder="19.0760"></label><label for="map-longitude">Longitude<input id="map-longitude" name="longitude" type="number" step="any" min="-180" max="180" required placeholder="72.8777"></label><button class="btn compact" type="submit">Search this point</button><p id="coordinate-error" class="coordinates-error" role="alert"></p></form></details></aside></div><div id="tile-notice" class="note amber map-error" role="status" hidden>Map tiles could not load. Use a city shortcut or latitude and longitude to keep searching.</div><p class="map-note">Public map coverage varies. Up to 20 eligible websites are checked first; other scores remain provisional. A missing listing does not prove a business has no website.</p><div class="area-results"><div id="area-status" class="area-status" role="status" aria-live="polite"></div><div class="result-controls"><div class="scope-switch" aria-label="Business scope"><button data-action="lead-scope" data-scope="area" aria-pressed="${leadScope==='area'}">Selected area</button><button data-action="lead-scope" data-scope="all" aria-pressed="${leadScope==='all'}">All saved</button></div><button class="btn compact map-next" id="check-next" data-action="check-next">Check next 20</button></div></div></section>`;}
function refreshLeadArea(){
  if(!leadsRoot)return;
  const root=leadsRoot, status=root.querySelector('#area-status');
  if(discovery.point){const [lat,lon]=discovery.point;status.innerHTML=`<strong>${discovery.radius} km around ${lat.toFixed(4)}, ${lon.toFixed(4)}</strong><p>${esc(discovery.message||'Selected area restored. Choose a new point or change the search options to search again.')}${discovery.search?' · '+discovery.ids().size+' businesses · '+(discovery.search.checked_count||0)+' checked':''}</p>`;leadMap?.area(discovery.point,discovery.radius);}
  else status.innerHTML='<strong>Pick a point to find nearby businesses</strong><p>Choose a city, click the map, or enter coordinates.</p>';
  const next=root.querySelector('#check-next'), search=discovery.search;
  const eligible=(search?.lead_ids||[]).some(id=>{const lead=state.leads.find(l=>l.id===id);return lead?.website&&lead.website_status==='website'&&!lead.demo&&!lead.blocked&&!lead.replied&&!(Date.parse(lead.audit?.checked_at)>Date.now()-24*60*60*1000);});
  next.disabled=discovery.pending||!search||['queued','running'].includes(search.status)||!eligible;
  root.querySelectorAll('[data-action="lead-scope"]').forEach(el=>el.setAttribute('aria-pressed',String(el.dataset.scope===leadScope)));
  root.querySelectorAll('[data-action="lead-view"]').forEach(el=>el.setAttribute('aria-pressed',String(el.dataset.presentation===leadPresentation)));
  root.querySelector('#map-layout').hidden=leadPresentation==='list';
  refreshTable();
}
function mountLeads(){
  if(leadsRoot)return;
  leadsRoot=document.createElement('div');leadsRoot.innerHTML=renderLeads();page.replaceChildren(leadsRoot);
  leadMap=new LeadDiscovery.LeadMap(leadsRoot.querySelector('#lead-map'),{select:(lat,lon)=>{leadScope='area';discovery.select(lat,lon);},open:detailModal,unavailable:()=>{leadsRoot.querySelector('#tile-notice').hidden=false;leadsRoot.querySelector('.coordinates').open=true;}});
  if(discovery.point)leadMap.move(discovery.point,discovery.radius);
}

async function api(action,data){
  const response=await fetch('/api/'+action,{method:'POST',headers:{'Content-Type':'application/json','X-LeadDesk-Token':state.token},body:JSON.stringify(data||{})});
  const body=await response.json();
  if(!response.ok)throw new Error(body.error||'This action could not finish.');
  return body;
}
function toast(message,error=false){const box=document.getElementById('toast');box.textContent=message;box.classList.toggle('error',error);box.hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>box.hidden=true,error?7000:4200);}
function wireIcons(root=document){root.querySelectorAll('[data-icon]').forEach(el=>el.innerHTML=icon(el.dataset.icon));}
async function refresh(renderPage=true){
  const response=await fetch('/api/state');
  if(!response.ok)throw new Error('Could not open the local workspace. Reload the app.');
  state=await response.json();
  initializeDiscovery();
  await refreshSearch().catch(()=>{});
  document.getElementById('nav-leads').textContent=state.leads.filter(l=>!l.blocked&&!l.demo).length;
  document.getElementById('nav-outreach').textContent=state.drafts.filter(d=>['draft','approved'].includes(d.status)).length;
  document.getElementById('sidebar-email').textContent=state.settings.sender;
  document.getElementById('connection-label').textContent=state.connected?'Gmail connected':'Gmail not connected';
  document.getElementById('connection-dot').classList.toggle('green',state.connected);
  document.getElementById('mode-label').textContent=state.settings.mode==='live'?'Live sending mode':'Simulation mode';
  document.getElementById('mode-button').classList.toggle('live',state.settings.mode==='live');
  renderJobs();
  if(renderPage)render();else if(view==='leads')refreshLeadArea();
}
function navigate(next){if(composerDirty&&!window.confirm('Leave this email without saving your edits?'))return;composerDirty=false;view=next;location.hash=next;render();}
function render(){
  if(!state)return;
  document.querySelectorAll('.nav').forEach(el=>el.classList.toggle('active',el.dataset.view===view));
  document.getElementById('breadcrumb-current').textContent=({leads:'Potential clients',outreach:'Outreach',activity:'Activity',settings:'Settings'})[view];
  if(view==='leads'){
    mountLeads();if(page.firstElementChild!==leadsRoot)page.replaceChildren(leadsRoot);
    const counts=[state.leads.filter(l=>!l.demo&&!l.blocked).length,state.drafts.filter(d=>['draft','approved'].includes(d.status)&&!d.demo).length,state.drafts.filter(d=>d.status==='sent').length];
    leadsRoot.querySelectorAll('.pipeline-number').forEach((el,i)=>el.textContent=counts[i]);
    refreshLeadArea();requestAnimationFrame(()=>leadMap?.resize());
  }else page.innerHTML=({outreach:renderOutreach,activity:renderActivity,settings:renderSettings})[view]();
  wireIcons(page);
}
function heading(title,description,actions=''){return `<div class="page-heading"><div><h1>${title}</h1><p>${description}</p></div>${actions?`<div class="heading-actions">${actions}</div>`:''}</div>`;}
function empty(title,description,actions='',symbol='browser'){return `<div class="empty"><div class="empty-art">${icon(symbol)}</div><h2>${title}</h2><p>${description}</p><div class="empty-actions">${actions}</div></div>`;}
function renderLeads(){
  const real=state.leads.filter(l=>!l.demo&&!l.blocked);
  const pending=state.drafts.filter(d=>['draft','approved'].includes(d.status)&&!d.demo).length;
  const sent=state.drafts.filter(d=>d.status==='sent').length;
  const actions=`<button class="btn" data-action="add">${icon('plus')}Add a website</button><button class="btn primary" data-action="find">${icon('search')}Find leads</button>`;
  return heading('Find your next good-fit client.','Discover businesses, spot useful website improvements, and reach out on your terms.',actions)+`
  <div class="pipeline"><div class="pipeline-item"><div class="pipeline-icon">${icon('globe')}</div><div><div class="pipeline-number">${real.length}</div><div class="pipeline-label">Businesses to explore</div></div></div><div class="pipeline-item"><div class="pipeline-icon">${icon('mail')}</div><div><div class="pipeline-number">${pending}</div><div class="pipeline-label">Messages to review</div></div></div><div class="pipeline-item"><div class="pipeline-icon">${icon('send')}</div><div><div class="pipeline-number">${sent}</div><div class="pipeline-label">Approved emails sent</div></div></div></div>
  <section class="panel"><div class="panel-header"><div><h2>Your potential clients</h2><p>Ranked for research. Every opportunity comes with its evidence.</p></div><button class="btn quiet compact" data-action="import">${icon('upload')}Import CSV</button></div>
  ${renderDiscoveryArea()}<div class="toolbar"><label class="search"><span class="hidden">Search businesses</span>${icon('search')}<input id="lead-search" type="search" placeholder="Search businesses or cities" value="${esc(searchText)}" aria-label="Search businesses or cities"></label><select id="lead-filter" aria-label="Filter businesses"><option value="active" ${leadFilter==='active'?'selected':''}>Active businesses</option><option value="all" ${leadFilter==='all'?'selected':''}>All businesses</option><option value="contact" ${leadFilter==='contact'?'selected':''}>With email</option><option value="sample" ${leadFilter==='sample'?'selected':''}>Sample leads</option><option value="stopped" ${leadFilter==='stopped'?'selected':''}>Stopped outreach</option></select><div class="toolbar-right"><button class="btn compact" id="check-selected" data-action="check" ${!selectedLeads.size?'disabled':''}>${icon('refresh')}Check selected</button><a class="btn compact" href="/api/export" download>${icon('download')}Export</a></div></div>
  <div id="lead-table">${renderLeadTable()}</div></section>
  <div class="welcome-note">${icon('shield')}<div><strong>A useful introduction beats a hundred generic emails.</strong><p>Review the business, verify the finding, then approve the exact message.</p></div><button class="btn compact" data-action="sample">Try sample leads</button></div>`;
}
function filteredLeads(){return state.leads.filter(l=>{
  if(leadScope==='area'&&!discovery.ids().has(l.id))return false;
  if(leadFilter==='active'&&(l.blocked||l.replied))return false;
  if(leadFilter==='contact'&&(!l.email||l.blocked||l.replied))return false;
  if(leadFilter==='sample'&&!l.demo)return false;
  if(leadFilter==='stopped'&&!l.blocked&&!l.replied)return false;
  return [l.name,l.city,l.category,l.domain].join(' ').toLowerCase().includes(searchText.toLowerCase());
}).sort((a,b)=>leadScope==='area'?(discovery.search?.lead_ids||[]).indexOf(a.id)-(discovery.search?.lead_ids||[]).indexOf(b.id):0);}
function renderLeadTable(){
  if(leadScope==='area'&&!discovery.search)return '<div class="no-results">'+(discovery.pending?'Searching your selected area…':'Choose a point to discover nearby businesses, or open All saved.')+'</div>';
  if(!state.leads.length)return empty('A little research. Your next opportunity.','Choose your search area above, or add a business website you already have in mind.',`<button class="btn" data-action="sample">Try sample leads</button>`);
  const leads=filteredLeads();
  if(!leads.length)return '<div class="no-results">No businesses match these filters. Try another search or filter.</div>';
  return `<div class="table-scroll"><table><thead><tr><th><input type="checkbox" id="select-all-leads" aria-label="Select visible businesses" ${leads.length&&leads.every(l=>selectedLeads.has(l.id))?'checked':''}></th><th>Business</th><th>Estimated opportunity</th><th>Website finding</th><th>Contact</th><th><span class="hidden">View business</span></th></tr></thead><tbody>${leads.map(l=>{
    const issue=l.audit.issues?.[0];
    const status=l.blocked?pill('Stopped','red'):l.replied?pill('Replied','green'):badge(l.audit.status);
    return `<tr><td><input type="checkbox" data-lead-check="${l.id}" aria-label="Select ${esc(l.name)}" ${selectedLeads.has(l.id)?'checked':''}></td><td><button class="business-button" data-action="detail" data-id="${l.id}"><span class="business-initials">${esc(initials(l.name))}</span><span><strong>${esc(l.name)}</strong><small>${esc(l.city||l.domain)}${l.category?' · '+esc(l.category):''}</small>${distance(l)?'<small class="distance-label">'+esc(distance(l))+'</small>':''}${websiteLabels(l)}</span></button></td><td><span class="score ${l.score>=75?'high':l.score>=50?'medium':''}"><span class="score-mark"></span>${Number.isFinite(l.score)?l.score:'—'}${Number.isFinite(l.score)?'<small>/100</small>':''}</span><div>${l.demo?pill('Sample','violet'):''}</div></td><td><span>${esc(!l.website?'Review the business listing':issue?issue.title:l.audit.status==='checked'?'No basic issue detected':l.audit.status==='limited'?'Rendered page needs review':'Not yet verified')}</span><div>${status}</div></td><td>${l.email?pill('Email available','green'):pill('Email needed')}</td><td><button class="row-link" data-action="detail" data-id="${l.id}" aria-label="View ${esc(l.name)}">${icon('chevron')}</button></td></tr>`;
  }).join('')}</tbody></table></div><div class="table-bottom"><span>${leads.length} business${leads.length===1?'':'es'}${selectedLeads.size?' · '+selectedLeads.size+' selected':''}</span><span>Buying intent, budget and actual ROI are unknown.</span></div>`;
}
function refreshTable(){if(!leadsRoot)return;leadsRoot.querySelector('#lead-table').innerHTML=renderLeadTable();leadsRoot.querySelector('#check-selected').disabled=![...selectedLeads].some(id=>state.leads.find(l=>l.id===id)?.website);leadMap?.leads(filteredLeads());}
function renderOutreach(){
  const drafts=state.drafts;
  const pending=drafts.filter(d=>d.status==='draft');
  const approved=drafts.filter(d=>d.status==='approved');
  let actions=`<button class="btn" data-action="batch-review" ${!pending.length?'disabled':''}>${icon('list')}Review pending (${pending.length})</button><button class="btn primary" data-action="batch-send" ${!approved.length?'disabled':''}>${icon(state.settings.mode==='live'?'send':'flask')}${state.settings.mode==='live'?'Send approved':'Simulate approved'} (${approved.length})</button>`;
  let out=heading('Good conversations start here.','Personalised drafts, your final say. Nothing leaves this workspace without approval.',actions);
  if(state.settings.mode==='simulation')out+='<div class="note sample-banner">Simulation mode is on. You can review and approve messages, but no email will be sent.</div>';
  if(!drafts.length)return out+`<section class="panel">${empty('Your first introduction is waiting.','Open a potential client, review their website findings, and choose “Prepare email”.',`<button class="btn primary" data-view="leads">Explore potential clients</button>`,'mail')}</section>`;
  let d=drafts.find(x=>x.id===selectedDraft)||drafts.find(x=>['draft','approved'].includes(x.status))||drafts[0];
  selectedDraft=d.id;
  const editable=['draft','approved'].includes(d.status);
  out+=`<div class="split-layout"><section class="panel"><div class="panel-header"><h2>Messages <span class="muted small-text">${drafts.length}</span></h2></div><div class="draft-list">${drafts.map(x=>`<button class="draft-item ${x.id===d.id?'active':''}" data-action="select-draft" data-id="${x.id}"><div class="item-line">${badge(x.status)}${x.demo?pill('Sample','violet'):''}</div><strong>${esc(x.business)}</strong><p>${esc(x.subject)}</p></button>`).join('')}</div></section>
  <section class="panel"><div class="panel-header"><div><h2>${esc(d.business)}</h2><p>${d.parent_id?'Follow-up':'First introduction'}${d.demo?' · Fictional sample':''}</p></div><button class="btn quiet compact" data-action="detail" data-id="${d.lead_id}">View business ${icon('external')}</button></div><form id="composer" class="composer"><input type="hidden" name="id" value="${d.id}"><div class="helper-note">${icon('mail')}From ${esc(state.settings.sender_name)} &lt;${esc(state.settings.sender)}&gt;</div><div class="field"><label for="recipient">To</label><input id="recipient" name="recipient" type="email" value="${esc(d.recipient)}" placeholder="Published business email" ${editable?'':'readonly'}></div><div class="field"><label for="subject">Subject</label><input id="subject" name="subject" maxlength="200" required value="${esc(d.subject)}" ${editable?'':'readonly'}></div><div class="field"><label for="body">Message</label><textarea class="message-body" id="body" name="body" required ${editable?'':'readonly'}>${esc(d.body)}</textarea></div><div class="dirty-label" id="dirty-label"></div>${d.error?`<div class="note error">${esc(d.error)}</div>`:''}<div class="form-actions">${editable?`<button class="btn" type="submit" id="save-draft">Save changes</button>${d.status==='draft'?`<button type="button" class="btn primary" id="review-current" data-action="review-current" data-id="${d.id}">${icon('check')}Review & approve</button>`:`<button type="button" class="btn primary" data-action="send-current" data-id="${d.id}">${icon(state.settings.mode==='live'?'send':'flask')}${state.settings.mode==='live'?'Send approved email':'Simulate approved email'}</button><button type="button" class="btn quiet" data-action="revoke" data-id="${d.id}">Cancel approval</button>`}`:''}${d.status==='sent'?`<button type="button" class="btn" data-action="followup" data-id="${d.id}">Prepare follow-up</button><button type="button" class="btn" data-action="reply" data-id="${d.lead_id}">Mark replied</button>`:''}${d.status==='simulated'?`<button type="button" class="btn" data-action="prepare" data-id="${d.lead_id}">Prepare another draft</button>`:''}</div><p class="review-help">${editable?'Editing the recipient, subject or message cancels its approval. Verify every website finding before outreach.':d.status==='sent'?'Gmail accepted this message; inbox delivery is not confirmed. Follow-ups can be prepared after three days and require fresh approval.':'This message is saved in your activity history.'}</p></form></section></div>`;
  return out;
}
function renderActivity(){return heading('A clear record of every step.','Research, approvals and sending outcomes, saved on your laptop.',`<a class="btn" href="/api/export" download>${icon('download')}Export leads</a>`)+`<section class="panel"><div class="panel-header"><h2>Recent activity</h2><button class="btn quiet compact" data-action="refresh">${icon('refresh')}Refresh</button></div>${state.events.length?`<ul class="activity-list">${state.events.map(e=>`<li class="activity-item"><span class="activity-symbol">${icon(({approval:'check',sent:'send',simulation:'flask',lead:'globe',audit:'search',blocked:'stop',reply:'mail'})[e.kind]||'clock')}</span><div class="activity-copy">${esc(e.message)}<small>${date(e.created)}</small></div></li>`).join('')}</ul>`:empty('Your workspace has a clean slate.','Find a business or try the sample leads. Your research and approval history will appear here.','','clock')}</section>`;}
function renderDiscoverySettings(){
  const d=state.discovery||{provider:'nextgis',connected:false,health:{}};
  const verified=d.connected&&d.health?.status==='ok';
  return `<section class="panel settings-card" id="discovery-settings"><h2>Lead discovery ${verified?pill('Connected','green'):pill('Setup needed','amber')}</h2><p>The public community server is not responding reliably. Connect the free NextGIS Overpass service to search for businesses.</p><ol class="steps"><li>Create a free <a href="https://my.nextgis.com/" target="_blank" rel="noopener noreferrer">NextGIS account</a>.</li><li>Open <strong>Software and services</strong>, find <strong>Overpass API</strong>, and choose <strong>Create API key</strong>.</li><li>Paste the API key or full Overpass link below. This is separate from your Gmail connection.</li></ol><form id="discovery-form"><div class="field"><label for="discovery-key">NextGIS API key or Overpass link</label><input id="discovery-key" name="connection" type="password" autocomplete="off" spellcheck="false" placeholder="Paste the key or https://overpass.nextgis.com/…/api/interpreter"><small>The key stays encrypted on this laptop. Enter it here, not in chat.</small></div><div class="form-actions"><button class="btn primary" type="submit">${d.connected?'Test / update discovery':'Connect free discovery'}</button>${d.connected?'<button class="btn" type="button" data-action="discovery-disconnect">Remove key</button>':''}</div></form>${d.health?.message?`<div class="note ${d.health.status==='ok'?'green':'amber'}">${esc(d.health.message)}</div>`:''}${d.cooldown_seconds?`<p class="small-text muted">Provider cooldown: ${d.cooldown_seconds} seconds remaining.</p>`:''}<p class="review-help">The app tests a small map query before saving the key. It distinguishes invalid keys, request limits, certificate errors and timeouts. No paid plan is required for the listed free Overpass access.</p><a class="small-text" href="https://docs.nextgis.com/docs_ngcom/source/services.html#overpass" target="_blank" rel="noopener noreferrer">NextGIS key setup instructions</a></section>`;
}
function renderSettings(){const s=state.settings;return heading('Your workspace, your rules.','Connect Gmail when you’re ready. Research and simulations work without it.')+`<div class="settings-grid"><div>${renderDiscoverySettings()}<section class="panel settings-card"><h2>Sender & sending preferences</h2><p>Your details appear in email reviews before you approve anything.</p><form id="settings-form"><div class="form-grid"><div class="field"><label for="sender-name">Your name</label><input id="sender-name" name="sender_name" value="${esc(s.sender_name)}" maxlength="100" required></div><div class="field"><label for="sender">Gmail address</label><input id="sender" name="sender" type="email" value="${esc(s.sender)}" required></div><div class="field wide"><label for="portfolio">Portfolio website</label><input id="portfolio" name="portfolio" type="url" value="${esc(s.portfolio)}" required></div><div class="field"><label for="mode">Sending mode</label><select id="mode" name="mode"><option value="simulation" ${s.mode==='simulation'?'selected':''}>Simulation — sends nothing</option><option value="live" ${s.mode==='live'?'selected':''}>Live — approved emails only</option></select></div><div class="field"><label for="daily-limit">Daily live-email limit</label><input id="daily-limit" name="daily_limit" type="number" min="1" max="20" value="${s.daily_limit}" required><small>App limit per UTC day; Gmail may impose other limits.</small></div></div><div class="note neutral">Changing your sender, portfolio or sending mode cancels pending approvals. Existing drafts keep their text; update them as needed.</div><button class="btn primary" type="submit">Save preferences</button></form></section>
  <section class="panel settings-card"><h2>Gmail connection ${state.connected?pill('Connected','green'):pill('Not connected')}</h2><p>Connect once using a Google app password. It is encrypted for your Windows account and never shown again.</p><form id="connect-form"><div class="field"><label for="gmail-password">Google app password</label><input id="gmail-password" name="password" type="password" autocomplete="off" placeholder="16-letter app password" maxlength="24"><small>Enter it here in the local app. Never paste your normal Gmail password.</small></div><div class="form-actions"><button type="submit" class="btn primary">${state.connected?'Test / update connection':'Connect Gmail'}</button>${state.connected?'<button type="button" class="btn" data-action="sync">Check replies</button><button type="button" class="btn danger" data-action="disconnect">Disconnect</button>':''}</div></form><p class="review-help">Testing the connection signs in to Gmail; it does not send an email. Reply sync reads recent inbox headers and leaves messages unread.</p></section></div>
  <div><section class="panel settings-card"><h2>Connect Gmail in three steps</h2><ol class="steps"><li>Turn on <a href="https://myaccount.google.com/security" target="_blank" rel="noopener noreferrer">Google two-step verification</a> for your account.</li><li>Open <a href="https://myaccount.google.com/apppasswords" target="_blank" rel="noopener noreferrer">Google app passwords</a> and create one for “Lead Desk”. Some Google accounts do not offer this option.</li><li>Enter the 16-letter password here, connect, then switch to live mode when you are ready.</li></ol><div class="note">Your approval always comes first—even when live mode is on.</div></section><section class="panel settings-card"><h2>What the free version checks</h2><ul class="checklist"><li>Publicly listed business websites and emails</li><li>Basic HTML contact and mobile-readiness signals</li><li>Source links for website observations</li><li>Duplicate contacts, replies and stopped outreach</li></ul><p>No paid AI or lead databases. It does not measure visual quality, buying intent, traffic, revenue or actual ROI. Some sites need manual review.</p><div class="source-links"><a href="https://support.google.com/accounts/answer/185833" target="_blank" rel="noopener noreferrer">Google connection help</a><a href="https://dev.overpass-api.de/overpass-doc/en/preface/commons.html" target="_blank" rel="noopener noreferrer">Free source limits</a></div></section></div></div>`;}

function openModal(title,description,body,foot=''){
  document.getElementById('modal-content').innerHTML=`<div class="modal-head"><div><h2 id="modal-title">${title}</h2>${description?`<p>${description}</p>`:''}</div><button class="modal-close" data-action="close" aria-label="Close dialog">${icon('close')}</button></div><div class="modal-body">${body}</div>${foot?`<div class="modal-foot">${foot}</div>`:''}`;
  if(!modal.open)modal.showModal();
}
function closeModal(){modal.close();detailId=null;reviewSnapshot=[];}
function addModal(){detailId=null;openModal('Add a business website','Have a promising business in mind? Start here.',`<form id="add-form"><div class="field"><label for="add-website">Business website</label><input id="add-website" name="website" placeholder="https://business.com" required></div><div class="form-grid"><div class="field"><label for="add-name">Business name <span class="muted">(optional)</span></label><input id="add-name" name="name" maxlength="200"></div><div class="field"><label for="add-email">Business email <span class="muted">(optional)</span></label><input id="add-email" name="email" type="email" placeholder="Public or verified email"></div><div class="field"><label for="add-category">Category</label><select id="add-category" name="category"><option value="">Other / unknown</option>${state.categories.filter(c=>c!=='All categories').map(c=>`<option>${esc(c)}</option>`).join('')}</select></div><div class="field"><label for="add-city">City <span class="muted">(optional)</span></label><input id="add-city" name="city"></div></div><label class="inline-check"><input type="checkbox" name="audit" checked>Check the website after adding it</label><div class="form-actions"><button class="btn primary" type="submit">Add business</button><button class="btn" type="button" data-action="close">Cancel</button></div></form>`);}
function importModal(){detailId=null;openModal('Bring your own business list','Import up to 200 rows. Existing business domains are kept once.',`<form id="import-form"><div class="field"><label for="csv-file">Choose a CSV file</label><input id="csv-file" type="file" accept=".csv,text/csv"></div><div class="field"><label for="csv-text">Or paste CSV text</label><textarea id="csv-text" name="csv" rows="7" placeholder="name,website,email,city,category" required></textarea><small>Required column: website. Optional: name, email, city, category.</small></div><div class="note neutral">Imported contacts are not treated as verified. Select businesses and choose “Check selected” to research their websites.</div><div class="form-actions"><button class="btn primary" type="submit">Import businesses</button><button class="btn" type="button" data-action="close">Cancel</button></div></form>`);}
function detailModal(id){
  detailId=Number(id);
  const l=state.leads.find(x=>x.id===detailId);if(!l)return;
  const audit=l.audit;
  const findings=(audit.issues||[]).map(i=>`<div class="finding"><strong>${icon('info')}${esc(i.title)}</strong><p>${esc(i.detail)}</p>${i.source?link(i.source,'Finding source'):''}</div>`).join('');
  const notes=(audit.notes||[]).map(n=>`<p class="small-text muted">${esc(n)}</p>`).join('');
  const body=`<div class="detail-heading"><span class="business-initials">${esc(initials(l.name))}</span><div><h3>${esc(l.name)}</h3><p>${esc([l.category,l.city].filter(Boolean).join(' · ')||l.domain)}</p></div></div>${l.demo?'<div class="note">Fictional sample. Contacts, scores and findings are for practice only. Live sending is blocked.</div>':''}<div class="source-links">${l.website?link(l.website,'Open website'):''}${l.social_url?link(l.social_url,'Social page'):''}${l.source_url?link(l.source_url,'Business source'):''}</div>${websiteLabels(l)}${distance(l)?'<p class="distance-label">'+esc(distance(l))+'</p>':''}${!l.website?'<div class="note neutral">No business website is listed in this source. Verify the business manually before making any website claim in outreach.</div>':''}<div class="detail-metrics"><div><small>Estimated opportunity</small><strong>${Number.isFinite(l.score)?l.score+'/100':'Not scored'}</strong></div><div><small>Business budget</small><strong>Unknown</strong></div><div><small>Actual ROI</small><strong>Not measured</strong></div></div><h3>Website observations</h3>${findings||`<p class="small-text muted">${audit.status==='checked'?'No issue was found by the basic HTML checks. Review the live site before deciding to approach this business.':'No verified findings yet. Run a website check or review the site manually.'}</p>`}${notes}${audit.checked_at?`<p class="helper-note">Last check: ${date(audit.checked_at)}</p>`:''}${scoreBreakdown(l)}<div class="detail-section"><h3>Business contact</h3>${l.phone?'<p class="small-text"><strong>Published phone:</strong> '+esc(l.phone)+'</p><p class="helper-note">'+(link(l.phone_source,'Phone source')||esc(l.phone_source||'Business listing'))+'</p>':''}<form id="contact-form"><input name="lead_id" type="hidden" value="${l.id}"><div class="contact-edit"><input name="email" type="email" value="${esc(l.email)}" placeholder="Published or verified business email" aria-label="Business email"><button class="btn" type="submit">Save email</button></div></form><p class="helper-note">${l.contact_source?esc(l.contact_source):'No email has been found. Addresses are never guessed.'}</p>${audit.contacts?.length?`<p class="small-text muted">Published contacts: ${audit.contacts.map(c=>esc(c.email)+' '+link(c.source,'source')).join(' · ')}</p>`:''}</div>${l.blocked||l.replied?`<div class="note ${l.replied?'green':'amber'}">${l.replied?'Reply recorded. Automated follow-ups are stopped.':'Outreach is stopped for this business.'}</div>`:''}`;
  const foot=`${!l.blocked&&!l.replied?`<button class="btn danger" data-action="block" data-id="${l.id}">Stop outreach</button><button class="btn" data-action="reply" data-id="${l.id}">Mark replied</button>`:''}<button class="btn" data-action="check-one" data-id="${l.id}" ${l.demo||!l.website?'disabled':''}>${icon('refresh')}Check website</button><button class="btn primary" data-action="prepare" data-id="${l.id}" ${l.blocked||l.replied?'disabled':''}>${icon('mail')}Prepare email</button>`;
  openModal('Business details','Review the evidence before starting a conversation.',body,foot);
}
async function reviewModal(ids,kind='approve'){
  if(composerDirty)throw new Error('Save your email changes before reviewing or sending.');
  await refresh(false);
  const expected=kind==='approve'?'draft':'approved';
  const drafts=ids.map(id=>state.drafts.find(d=>d.id===Number(id)));
  if(!drafts.length||drafts.some(d=>!d||d.status!==expected))throw new Error('A message changed. Refresh the queue and review the latest version.');
  reviewSnapshot=drafts.map(d=>({id:d.id,revision:d.revision,send_token:d.send_token}));reviewKind=kind;reviewMode=state.settings.mode;detailId=null;
  const live=state.settings.mode==='live';
  const title=kind==='approve'?'Review your outreach':live?'Send approved emails':'Run an email simulation';
  const description=kind==='approve'?'Approval applies only to the exact recipients and messages below.':live?'These exact approved messages will be sent through your Gmail account.':'This records a test outcome. It does not contact Gmail or any recipient.';
  const body=`<div class="note ${live?'amber':''}">${live?'Live mode: real emails can be sent after approval.':'Simulation mode: nothing will be sent.'} ${drafts.length} message${drafts.length===1?'':'s'} in this review.</div>${drafts.map(d=>`<article class="review-message"><header><strong>${esc(d.business)}</strong>${d.demo?pill('Fictional sample','violet'):''}</header><dl><dt>From</dt><dd>${esc(state.settings.sender_name)} &lt;${esc(state.settings.sender)}&gt;</dd><dt>To</dt><dd>${esc(d.recipient||'Missing email — add one before approval')}</dd><dt>Subject</dt><dd>${esc(d.subject)}</dd></dl><pre>${esc(d.body)}</pre></article>`).join('')}<p class="review-help">${kind==='approve'?'Check the recipient and every claim. Changes after approval require a new review. Follow-ups are never approved automatically.':'Sending stops if an approval changed, a recipient is blocked, or delivery becomes uncertain.'}</p>`;
  openModal(title,description,body,`<button class="btn" data-action="close">Back</button><button class="btn primary" data-action="confirm-review">${icon(kind==='approve'?'check':live?'send':'flask')}${kind==='approve'?'Approve':live?'Send':'Simulate'} ${drafts.length} email${drafts.length===1?'':'s'}</button>`);
}
function renderJobs(){
  const jobs=state.jobs.filter(j=>!dismissedJobs.has(j.id)).slice(0,3);
  document.getElementById('job-dock').innerHTML=jobs.map(j=>`<div class="job-card"><div class="job-card-head"><span>${esc(j.title)} ${j.status==='done'?'✓':j.status==='error'?'—':''}</span><button class="job-dismiss" data-action="dismiss-job" data-job="${j.id}" aria-label="Hide task notification">${icon('close')}</button></div><p>${esc(j.message)}</p>${['queued','running'].includes(j.status)?`<progress class="job-progress" value="${j.progress}" max="${j.total||1}" aria-label="Task progress"></progress>`:''}</div>`).join('');
}

document.addEventListener('click',async event=>{
  const button=event.target.closest('[data-action],[data-view]');if(!button||button.disabled)return;
  if(button.dataset.view){navigate(button.dataset.view);return;}
  const action=button.dataset.action,id=Number(button.dataset.id);
  try{
    if(action==='close'){closeModal();return;}
    if(action==='find'){navigate('leads');leadPresentation='map';refreshLeadArea();leadMap?.resize();leadsRoot.querySelector('#map-category').focus();return;}
    if(action==='lead-view'){leadPresentation=button.dataset.presentation;refreshLeadArea();leadMap?.resize();return;}
    if(action==='lead-scope'){leadScope=button.dataset.scope;refreshLeadArea();return;}
    if(action==='city-area'){const point=state.city_locations?.[button.dataset.city];if(point){leadScope='area';leadPresentation='map';discovery.select(...point);leadMap?.resize();leadMap?.move(point,discovery.radius);}return;}
    if(action==='check-next'){const id=discovery.search?.id;if(!id)return;button.disabled=true;await api('search-next',{search_id:id});await refresh();toast('Checking the next eligible websites.');return;}
    if(action==='add'){addModal();return;}
    if(action==='import'){importModal();return;}
    if(action==='discovery-setup'){closeModal();navigate('settings');document.getElementById('discovery-settings')?.scrollIntoView({block:'start'});return;}
    if(action==='detail'){detailModal(id);return;}
    if(action==='dismiss-job'){dismissedJobs.add(button.dataset.job);renderJobs();return;}
    if(action==='select-draft'){if(composerDirty&&!window.confirm('Discard unsaved email changes?'))return;composerDirty=false;selectedDraft=id;render();return;}
    if(action==='review-current'){await reviewModal([id]);return;}
    if(action==='batch-review'){await reviewModal(state.drafts.filter(d=>d.status==='draft').slice(0,20).map(d=>d.id));return;}
    if(action==='send-current'){await reviewModal([id],'send');return;}
    if(action==='batch-send'){await reviewModal(state.drafts.filter(d=>d.status==='approved').slice(0,20).map(d=>d.id),'send');return;}
    button.disabled=true;
    if(action==='sample'){await api('sample');leadScope='all';await refresh();toast('Three fictional sample leads added. Live sending to samples is blocked.');}
    if(action==='refresh')await refresh();
    if(action==='check'||action==='check-one'){const ids=(action==='check-one'?[id]:[...selectedLeads]).filter(value=>state.leads.find(l=>l.id===value)?.website);if(!ids.length)throw new Error('Select a business with a website to check.');await api('audit',{ids});closeModal();await refresh();toast('Website checks started. You can keep using the workspace.');}
    if(action==='prepare'){const r=await api('draft',{lead_id:id});selectedDraft=r.draft.id;composerDirty=false;closeModal();await refresh(false);navigate('outreach');}
    if(action==='followup'){const d=state.drafts.find(x=>x.id===id);const r=await api('draft',{lead_id:d.lead_id,parent_id:id});selectedDraft=r.draft.id;await refresh();toast('Follow-up prepared. Review recent replies before approving it.');}
    if(action==='confirm-review'){
      if(reviewKind==='approve'){await api('approve',{items:reviewSnapshot});closeModal();await refresh();toast('Approved. Use the sending button when you are ready.');}
      else{await api('send',{items:reviewSnapshot,mode:reviewMode});closeModal();await refresh();}
    }
    if(action==='revoke'){await api('revoke',{id});await refresh();toast('Approval cancelled. The email is editable again.');}
    if(action==='block'){if(!window.confirm('Stop all outreach to this business and cancel its pending messages?'))return;await api('block',{lead_id:id});closeModal();await refresh();toast('Outreach stopped.');}
    if(action==='reply'){await api('reply',{lead_id:id});closeModal();await refresh();toast('Reply recorded. Follow-ups stopped.');}
    if(action==='disconnect'){await api('disconnect');await refresh();toast('Gmail disconnected. Simulation mode is on.');}
    if(action==='discovery-disconnect'){await api('discovery-disconnect');await refresh();toast('Saved discovery key removed. Public-source mode is active.');}
    if(action==='sync'){await api('sync');await refresh(false);toast('Checking recent inbox headers for replies.');}
  }catch(error){toast(error.message,true);}finally{if(button.isConnected)button.disabled=false;if(action==='check-next')refreshLeadArea();}
});
document.addEventListener('input',event=>{
  if(event.target.id==='lead-search'){searchText=event.target.value;refreshTable();}
  if(event.target.closest('#composer')&&event.target.name!=='id'){
    composerDirty=true;document.getElementById('dirty-label').textContent='Unsaved changes — save before reviewing or sending.';
    document.querySelectorAll('#composer [data-action="review-current"],#composer [data-action="send-current"]').forEach(b=>b.disabled=true);
  }
});
document.addEventListener('change',async event=>{
  if(event.target.id==='map-category')discovery.configure({category:event.target.value});
  if(event.target.id==='map-radius')discovery.configure({radius:Number(event.target.value)});
  if(event.target.id==='map-limit')discovery.configure({limit:Number(event.target.value)});
  if(event.target.id==='lead-filter'){leadFilter=event.target.value;refreshTable();}
  if(event.target.dataset.leadCheck){const id=Number(event.target.dataset.leadCheck);event.target.checked?selectedLeads.add(id):selectedLeads.delete(id);refreshTable();}
  if(event.target.id==='select-all-leads'){filteredLeads().forEach(l=>event.target.checked?selectedLeads.add(l.id):selectedLeads.delete(l.id));refreshTable();}
  if(event.target.id==='csv-file'){
    const file=event.target.files[0];if(!file)return;
    if(file.size>500000){toast('Choose a CSV smaller than 500 KB.',true);return;}
    document.getElementById('csv-text').value=await file.text();
  }
});
document.addEventListener('submit',async event=>{
  event.preventDefault();const form=event.target,formId=form.getAttribute('id'),values=Object.fromEntries(new FormData(form));const button=form.querySelector('[type="submit"]');if(button)button.disabled=true;
  try{
    if(formId==='coordinate-form'){const point=[Number(values.latitude),Number(values.longitude)];leadScope='area';discovery.select(...point);leadMap?.move(point,discovery.radius);document.getElementById('coordinate-error').textContent='';}
    if(formId==='add-form'){values.audit=form.querySelector('[name="audit"]').checked;await api('add',values);closeModal();await refresh();toast('Business added.');}
    if(formId==='import-form'){const r=await api('import',values);closeModal();await refresh();toast(`${r.added} new business(es) imported.${r.errors.length?' '+r.errors.join(' '):''}`,!!r.errors.length);}
    if(formId==='contact-form'){await api('contact',values);await refresh();detailModal(Number(values.lead_id));toast('Business email saved. Pending approvals were cancelled if it changed.');}
    if(formId==='composer'){await api('edit',values);composerDirty=false;await refresh();toast('Changes saved. Review this version before sending.');}
    if(formId==='settings-form'){await api('settings',values);await refresh();toast('Preferences saved. Changed sending details cancel pending approvals.');}
    if(formId==='connect-form'){const r=await api('connect',values);form.reset();await refresh();toast(r.message);}
    if(formId==='discovery-form'){const r=await api('discovery-connect',values);form.reset();await refresh();toast(r.message);}
  }catch(error){if(formId==='discovery-form'){
      const input=form.querySelector('[name="connection"]');
      const entered=input?.value||'';
      await refresh(false).catch(()=>{});
      const previous=form.parentElement.querySelector('.discovery-result');
      if(previous)previous.remove();
      const result=document.createElement('div');result.className='note error discovery-result';result.setAttribute('role','alert');result.textContent=error.message;form.after(result);
      if(input)input.value=entered;
    }toast(error.message,true);}finally{if(button?.isConnected)button.disabled=false;}
});
modal.addEventListener('click',event=>{if(event.target===modal)closeModal();});
modal.addEventListener('close',()=>{detailId=null;});
window.addEventListener('hashchange',()=>{const next=location.hash.slice(1);if(['leads','outreach','activity','settings'].includes(next)&&next!==view){view=next;composerDirty=false;render();}});
window.addEventListener('beforeunload',event=>{if(composerDirty){event.preventDefault();event.returnValue='';}});
wireIcons();
refresh().then(()=>state.jobs.forEach(j=>notifiedJobs.add(j.id))).catch(e=>{page.innerHTML=empty('The workspace could not open.',esc(e.message),'<button class="btn primary" data-action="refresh">Try again</button>');});
setInterval(async()=>{
  if(polling||!state||document.hidden)return;polling=true;
  try{
    await refresh(false);
    let finished=false;
    for(const j of state.jobs){if(['done','error'].includes(j.status)&&!notifiedJobs.has(j.id)){notifiedJobs.add(j.id);finished=true;toast(j.message,j.status==='error');}}
    if(finished&&!composerDirty&&!modal.open&&view!=='settings')render();
  }catch{}finally{polling=false;}
},3000);
