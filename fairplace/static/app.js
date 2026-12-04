'use strict';
const $ = (id) => document.getElementById(id);
const contextLegend=document.createElement('span');
contextLegend.id='context-legend';contextLegend.hidden=true;
contextLegend.innerHTML='<i class="legend-context"></i> Other listed service';
document.querySelector('.map-legend').append(contextLegend);
const state = {area:null, exampleArea:null, result:null, model:'equity', job:null, polling:null, map:null, layers:null, mapReady:false,prepJob:null,prepMode:null,prepPolling:null};
const escapeHTML = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const number = (n) => Math.round(n).toLocaleString();
const timeText = (n) => n == null ? 'Not available' : `${n.toFixed(1)} min`;
const shortName = (area) => area.name.split(',').slice(0,2).join(',');

async function api(path, options={}) {
  const response = await fetch(path, {...options,headers:{'Content-Type':'application/json',...options.headers}});
  let data;
  try { data = await response.json(); }
  catch (_) { throw new Error(`The server returned an unreadable response (HTTP ${response.status}). Please retry.`); }
  if (!response.ok) throw new Error(data.error || 'The request could not be completed.');
  return data;
}

function showView(name) {
  for (const view of ['search','setup','progress','results']) $(`${view}-view`).hidden = view !== name;
  const results = name === 'results';
  $('metrics').hidden = $('result-heading').hidden = $('details-section').hidden = !results;
  $('how-strip').hidden = results;
  $('workspace').classList.toggle('is-results',results);
  requestAnimationFrame(() => state.map?.invalidateSize());
}

function setMessage(id, message, error=false) {
  $(id).textContent = message;
  $(id).classList.toggle('error',error);
}

async function chooseExample() {
  try {
    if (!state.exampleArea) state.exampleArea = (await api('/api/areas/example')).area;
    chooseArea(state.exampleArea);
  } catch (error) { setMessage('search-status',error.message,true); }
}

function chooseArea(area) {
  clearTimeout(state.polling);
  state.job = null;
  state.area = area;
  state.result = null;
  $('selected-name').textContent = shortName(area);
  $('selected-description').textContent = `${number(area.area_km2)} km² bounding box · confirm the highlighted boundary`;
  const example = area.token === 'example';
  const international = area.country_code && area.country_code!=='us';
  $('source-tag').textContent = example ? 'SYNTHETIC EXAMPLE' : international ? 'INTERNATIONAL PILOT' : 'LIVE PUBLIC DATA';
  $('source-tag').className = `tag ${example ? 'example' : ''}`;
  $('setup-notice').textContent = example ? 'Example mode: populations, sites, boundary, and travel estimates are synthetic. This demonstrates the method, not actual Ann Arbor recommendations.' : international ? 'Experimental international analysis uses WorldPop 2020 population estimates and regional OpenStreetMap roads. Local service inventories and road completeness need verification. Household vehicle-access comparisons are unavailable.' : 'Live analysis uses Census and OpenStreetMap. Mapped candidate sites are potential venues; availability and existing food-service listings need verification.';
  $('setup-notice').className = `notice ${example ? 'example' : ''}`;
  $('inventory-panel').hidden = true;
  $('inventory-items').replaceChildren();
  $('connection-notice').hidden = true;
  $('inventory-upload').hidden = example;
  $('inventory-file').value='';
  $('upload-status').textContent=area.uploaded_inventory?.length ? `${area.uploaded_inventory.length} source-documented sites supplied for this area.` : '';
  $('analyze-button').disabled = false;
  $('preparation-status').hidden = true;
  if(example) stopPreparation();
  if (!example) api('/api/health').then(info => {
    if (state.area !== area) return;
    const ready=international || info.census_configured;
    $('connection-notice').hidden = ready;
    $('analyze-button').disabled = !ready;
    if(ready) beginPreparation(area);
  }).catch(() => {});
  $('analysis-error').textContent = '';
  showView('setup');
  renderMap(area, [], [], [], false);
  if (!example) api('/api/services/preview',{method:'POST',body:JSON.stringify({area_token:area.token})}).then(data=>{
    if (state.area !== area || state.result) return;
    $('inventory-panel').hidden = !data.services.length;
    $('inventory-count').textContent = `(${data.services.length})`;
    renderInventory(data.services,'inventory-items');
    if(data.services.length) $('setup-notice').textContent=`This ${international?'experimental international ':''}plan models grocery pickup using ${international?'WorldPop 2020':'Census'} demand, OSM roads, and the listed service inventory. Confirm schedules and eligibility; candidate venues require availability verification.${international?' Vehicle-access comparisons are unavailable.':''}`;
    renderMap(area,[],data.services.filter(s=>s.baseline_eligible),[],false,[],data.services.filter(s=>!s.baseline_eligible));
  }).catch(error=>setMessage('analysis-error',`Service inventory could not load: ${error.message}`,true));
  $('map-summary').innerHTML = '<span class="summary-icon">⌖</span><div><strong>Start with the boundary. Shape the possibilities.</strong><p>Your preferences will guide the location comparison.</p></div>';
  window.scrollTo({top:0,behavior:'smooth'});
}

function stopPreparation() {
  clearTimeout(state.prepPolling);
  if(state.prepJob) api(`/api/preparations/${state.prepJob}/cancel`,{method:'POST',body:'{}'}).catch(()=>{});
  state.prepJob=null;state.prepMode=null;
}

async function beginPreparation(area) {
  const mode=document.querySelector('input[name="mode"]:checked').value;
  if(!area || area.token==='example') return;
  clearTimeout(state.prepPolling);
  state.prepMode=mode;
  $('preparation-status').hidden=false;
  setMessage('preparation-status','Preparing area data while you choose your preferences…');
  try {
    const job=await api('/api/preparations',{method:'POST',body:JSON.stringify({area_token:area.token,mode,previous_id:state.prepJob})});
    if(state.area!==area || state.prepMode!==mode) {
      api(`/api/preparations/${job.id}/cancel`,{method:'POST',body:'{}'}).catch(()=>{});
      return;
    }
    state.prepJob=job.id;
    async function pollPreparation() {
      if(state.prepJob!==job.id || state.area!==area) return;
      try {
        const progress=await api(`/api/analyses/${job.id}`);
        if(state.prepJob!==job.id || state.area!==area) return;
        setMessage('preparation-status',progress.status==='complete'?'Area data is ready. You can run your plan now.':progress.message,progress.status==='failed');
        if(!['complete','failed','cancelled'].includes(progress.status)) state.prepPolling=setTimeout(pollPreparation,1500);
      } catch(error) {setMessage('preparation-status',error.message,true);}
    }
    pollPreparation();
  } catch(error) {if(state.area===area)setMessage('preparation-status',error.message,true);}
}
document.querySelectorAll('input[name="mode"]').forEach(input=>input.addEventListener('change',()=>beginPreparation(state.area)));

$('search-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const query = $('area-query').value.trim();
  if (query.length < 3) return;
  $('area-options').replaceChildren();
  $('search-button').disabled = true;
  setMessage('search-status','Finding matching areas…');
  try {
    const {areas} = await api(`/api/areas/search?q=${encodeURIComponent(query)}`);
    setMessage('search-status',areas.length ? 'Select an area to confirm its boundary.' : 'No supported boundary found. Try a city or county name with its state.');
    for (const area of areas) {
      const button = document.createElement('button');
      button.className = 'area-option';
      button.disabled = !area.supported;
      button.innerHTML = `${escapeHTML(area.name)}<small>${number(area.area_km2)} km² bounding box${area.supported ? (area.international?' · International pilot · View boundary':' · View boundary') : ' · '+escapeHTML(area.unsupported_reason || 'Unsupported boundary')}</small>`;
      button.addEventListener('click',() => chooseArea(area));
      $('area-options').append(button);
    }
  } catch (error) { setMessage('search-status',error.message,true); }
  finally { $('search-button').disabled = false; }
});

for (const id of ['try-example','header-example']) $(id).addEventListener('click',chooseExample);
$('apply-inventory').addEventListener('click',async()=>{
  const file=$('inventory-file').files[0];
  const area=state.area;
  if(!file || !area) {setMessage('upload-status','Choose a CSV file for your selected area.',true);return;}
  if(file.size>50000) {setMessage('upload-status','Choose a CSV smaller than 50 KB.',true);return;}
  $('apply-inventory').disabled=true;
  try {
    const data=await api('/api/inventories',{method:'POST',body:JSON.stringify({area_token:area.token,csv:await file.text()})});
    if(state.area!==area)return;
    stopPreparation();
    chooseArea(data.area);
  }catch(error){setMessage('upload-status',error.message,true);}
  finally{$('apply-inventory').disabled=false;}
});
$('threshold').addEventListener('input',() => $('threshold-value').value = $('threshold').value);
function resetSearch() {
  stopPreparation();
  clearTimeout(state.polling);
  state.job = null;
  state.result = null; state.area = null;
  showView('search');
  if (state.exampleArea) renderMap(state.exampleArea,previewSites(),previewExisting(),[],true);
  $('map-summary').innerHTML = '<span class="summary-icon">⌖</span><div><strong>Every neighborhood deserves a shorter journey.</strong><p>Explore how thoughtful placement can bring help closer.</p></div>';
  window.scrollTo({top:0,behavior:'smooth'});
  $('area-query').focus();
}
$('change-area').addEventListener('click',resetSearch);
$('new-area-button').addEventListener('click',resetSearch);
$('adjust-button').addEventListener('click',() => {
  showView('setup');
  $('analysis-error').textContent='';
  window.scrollTo({top:0,behavior:'smooth'});
});

$('analysis-form').addEventListener('submit',async (event) => {
  event.preventDefault();
  const fields = new FormData(event.currentTarget);
  const area=state.area;
  $('analyze-button').disabled = true;
  setMessage('analysis-error','');
  try {
    const job = await api('/api/analyses',{method:'POST',body:JSON.stringify({area_token:area.token,
      sites:Number(fields.get('sites')),mode:fields.get('mode'),equity:Number(fields.get('equity')),threshold:Number(fields.get('threshold'))})});
    if(state.area!==area)return;
    state.job = job.id;
    showView('progress');
    $('progress-message').textContent='Preparing your analysis…';
    pollJob(job.id);
    window.scrollTo({top:0,behavior:'smooth'});
  } catch (error) { if(state.area===area)setMessage('analysis-error',error.message,true); }
  finally { $('analyze-button').disabled = false; }
});

async function pollJob(id) {
  try {
    const job = await api(`/api/analyses/${id}`);
    if (id !== state.job) return;
    $('progress-message').textContent = job.message;
    const stages=['population','network','routing','optimization'];
    const current=stages.indexOf(job.stage);
    document.querySelectorAll('.progress-stages li').forEach((el,index) => {
      el.classList.toggle('active',index===current); el.classList.toggle('done',index<current);
    });
    if (job.status==='failed') throw new Error(job.message);
    if (job.status==='complete') {
      const result=await api(`/api/analyses/${id}/results`);
      if(id!==state.job)return;
      state.result=result;
      state.model='equity'; $('model-select').value='equity';
      renderResults();
      return;
    }
    state.polling=setTimeout(() => pollJob(id),1200);
  } catch(error) {
    if(id!==state.job)return;
    showView('setup');
    setMessage('analysis-error',error.message,true);
  }
}

function renderResults() {
  const r=state.result, model=r.models[state.model], before=r.before, after=model.metrics;
  showView('results');
  $('result-heading').innerHTML=`<div><p class="eyebrow">CLOSER TO CARE</p><h1>New possibilities for ${escapeHTML(r.area.name.split(',')[0])}.</h1><p>${r.settings.sites} new sites · ${r.settings.mode==='walk'?'Walking':'Driving'} access · ${r.settings.threshold}-minute coverage threshold</p></div><span class="tag ${r.source_mode==='example'?'example':''}">${r.source_mode==='example'?'SYNTHETIC EXAMPLE':r.population_model==='worldpop-grid'?'EXPERIMENTAL INTERNATIONAL PILOT':'PUBLIC-DATA PILOT · SITES UNVERIFIED'}</span>`;
  const meanGain=before.mean-after.mean, tailGain=before.cvar90-after.cvar90;
  const cards=[['Average trip',timeText(after.mean),`${meanGain.toFixed(1)} min shorter than existing access`],
    ['Worst-served 10% average',timeText(after.cvar90),`${tailGain.toFixed(1)} min shorter than existing access`],
    [`Within ${r.settings.threshold} minutes`,`${after.coverage.toFixed(1)}%`,`${(after.coverage-before.coverage).toFixed(1)} percentage points gained`],
    ['Modeled population',number(after.population),`${r.demand.length} ${r.source_mode==='example'?'synthetic neighborhoods':r.population_model==='worldpop-grid'?'population-grid groups (2020)':'census-tract points'}`]];
  $('metrics').innerHTML=cards.map(([label,value,note])=>`<div class="metric"><span>${label}</span><strong>${value}</strong><small>${note}</small></div>`).join('');
  const descriptions={equity:`Your priority uses an equity weight of ${r.settings.equity.toFixed(1)}. These sites jointly improve access relative to the existing network.`,median:'These sites minimize population-weighted average travel time within the candidate set.',greedy:'These sites are chosen one at a time to improve population coverage within your travel-time threshold.'};
  $('recommendation-description').textContent=descriptions[state.model];
  $('site-list').replaceChildren();
  const selected=model.selected.map(i=>r.candidates[i]);
  selected.forEach((site,index)=>{
    let served=0;
    for(let i=0;i<r.demand.length;i++) {
      // Estimate population assigned to each selected site, with existing sites winning ties.
      if(model.times[i]<r.before_times[i]-1e-6) {
        // The backend exports actual per-site assignment for explanation when available.
        if (model.assignments?.[i]===model.selected[index]) served+=r.demand[i].population;
      }
    }
    const card=document.createElement('article');card.className='site-card';
    card.innerHTML=`<span class="site-number">${index+1}</span><div><h3><button type="button">${escapeHTML(site.name)}</button></h3><span class="site-kind">${escapeHTML(site.kind)} · ${r.source_mode==='example'?'Example only':'Availability unverified'}</span><p>${site.lat.toFixed(4)}, ${site.lon.toFixed(4)}</p>${served?`<p class="site-impact">Improves modeled access for ${number(served)} residents.</p>`:''}<p>Selected as part of the ${selected.length}-site plan to ${state.model==='greedy'?'increase coverage':state.model==='median'?'shorten average trips':'balance your chosen access priorities'}.</p>${site.url?`<a href="${escapeHTML(site.url)}" target="_blank" rel="noopener">View mapped facility</a>`:''}</div>`;
    card.querySelector('button').addEventListener('click',()=>{state.map?.setView([site.lat,site.lon],14);if(!state.map) $('map-summary').querySelector('strong').textContent=site.name;});
    $('site-list').append(card);
  });
  renderMap(r.area,selected,r.existing,r.demand,false,model.times,r.context_services || []);
  $('result-inventory').hidden = r.source_mode==='example';
  if(r.source_mode!=='example') renderInventory([...r.existing,...(r.context_services || [])],'result-inventory-items');
  $('map-summary').innerHTML=`<span class="summary-icon">⌖</span><div><strong>${r.settings.sites} promising sites. One more connected community.</strong><p>${r.source_mode==='example'?'Synthetic example — not real site recommendations.':'Potential sites require verification before operational use.'}</p></div>`;
  renderComparison(r);
  $('run-description').textContent=`${r.solver}. ${number(r.combinations_evaluated)} combinations compared in ${r.optimization_seconds.toFixed(2)} seconds. Travel model: ${r.travel_model}. Completed ${new Date(r.completed_at).toLocaleString()}.`;
  if(r.preparation) $('run-description').textContent+=` ${r.preparation.cache_hit?'Reused saved area data.':'Prepared a new area snapshot.'} Analysis took ${r.analysis_seconds.toFixed(2)} seconds. Snapshot created ${new Date(r.preparation.snapshot_created_at*1000).toLocaleString()}.`;
  $('warnings').innerHTML=r.warnings.map(w=>`<li>${escapeHTML(w)}</li>`).join('');
  $('sources').innerHTML=r.sources.map(s=>`<li>${s.url?`<a href="${escapeHTML(s.url)}" target="_blank" rel="noopener">${escapeHTML(s.name)}</a>`:escapeHTML(s.name)}</li>`).join('');
}

function renderInventory(services,target) {
  $(target).innerHTML=services.map(site=>`<article class="inventory-item"><strong>${escapeHTML(site.name)}</strong><span class="inventory-role ${site.baseline_eligible?'':'context'}">${site.baseline_eligible?'GROCERY BASELINE':'CONTEXT ONLY'}</span><p>${escapeHTML(site.address || `${site.lat.toFixed(4)}, ${site.lon.toFixed(4)}`)}</p><p>${escapeHTML(site.eligibility || 'Eligibility needs confirmation.')}</p><p>${escapeHTML(site.baseline_note || 'Existing grocery-pickup listing.')}</p>${site.schedule_note?`<p>${escapeHTML(site.schedule_note)}</p>`:''}<a href="${escapeHTML(site.source_url || site.url)}" target="_blank" rel="noopener">${escapeHTML(site.source_name || 'Source listing')}${site.source_checked_on?` · reviewed ${escapeHTML(site.source_checked_on)}`:''}</a></article>`).join('');
}

function renderComparison(r) {
  const columns=[r.before,r.models.equity.metrics,r.models.median.metrics,r.models.greedy.metrics];
  const rows=[['Mean travel time','mean',timeText],['90th-percentile trip','p90',timeText],['Worst-served 10% average','cvar90',timeText],
    [`Population within ${r.settings.threshold} min`,'coverage',n=>`${n.toFixed(1)}%`],
    ['Low vehicle access: mean trip¹','low_vehicle_mean',timeText],['Other neighborhoods: mean trip','other_vehicle_mean',timeText],
    ['Population with 240-min route penalty','unreachable_population',number]];
  $('comparison-body').innerHTML=rows.map(([label,key,format])=>`<tr><td>${label}</td>${columns.map(c=>`<td>${format(c[key])}</td>`).join('')}</tr>`).join('')+
    (r.population_model==='worldpop-grid'?'<tr><td colspan="5">Vehicle-access comparisons are unavailable for this international dataset.</td></tr>':'<tr><td colspan="5">¹ Neighborhoods where at least 15% of households report no vehicle. Group membership is fixed across models.</td></tr>');
}
$('model-select').addEventListener('change',(event)=>{state.model=event.target.value;renderResults();});
for(const [id,query] of [['download-csv','format=csv'],['download-json','download=1']]) {
  $(id).addEventListener('click',()=>{if(state.result)window.location.href=`/api/analyses/${state.result.id}/results?${query}`;});
}

// Leaflet is an optional basemap enhancement. The local SVG map works without a CDN or tiles.
let lastMapArgs=null;
function renderMap(area,selected,existing,demand,preview,times=[],contextServices=[]) {
  lastMapArgs=[area,selected,existing,demand,preview,times,contextServices];
  $('context-legend').hidden = !contextServices.length;
  $('map-title').textContent=preview?'A closer look at your community':shortName(area);
  $('map-badge').textContent=preview?'ILLUSTRATIVE PREVIEW':area.token==='example'||area.id.startsWith('example')?'SYNTHETIC EXAMPLE':'SELECTED AREA';
  $('map-attribution').textContent=area.id.startsWith('example')?'Synthetic geography · example only':`© OpenStreetMap contributors · ${area.country_code && area.country_code!=='us'?'WorldPop 2020 (CC BY 4.0)':'Census population'}`;
  if(!window.L || !state.mapReady) {renderSchematic(...lastMapArgs);return;}
  const L=window.L;
  if(!state.map) {
    $('map').replaceChildren();
    state.map=L.map('map',{zoomControl:false,scrollWheelZoom:false,attributionControl:true,minZoom:2,maxZoom:19});
    L.control.zoom({position:'topright'}).addTo(state.map);
    if(window.FairPlaceBasemap)state.basemap=window.FairPlaceBasemap.attach(L,state.map,message=>{$('map-loading').textContent=message;});
    else L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:19,attribution:'© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'}).addTo(state.map);
    const recenter=L.control({position:'topright'});
    recenter.onAdd=()=>{
      const control=L.DomUtil.create('div','leaflet-bar map-recenter');
      control.innerHTML='<button type="button" aria-label="Fit selected area" title="Fit selected area"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="2"/><path d="M12 2v4m0 12v4M2 12h4m12 0h4"/></svg></button>';
      L.DomEvent.disableClickPropagation(control);
      control.querySelector('button').addEventListener('click',()=>{if(lastMapArgs)renderMap(...lastMapArgs);});
      return control;
    };
    recenter.addTo(state.map);
  }
  if(state.layers)state.map.removeLayer(state.layers);
  state.layers=L.layerGroup().addTo(state.map);
  const boundary=L.geoJSON(area.geometry,{style:{color:'#3188d6',weight:2,dashArray:'5 7',fillColor:'#74b8ed',fillOpacity:.045}}).addTo(state.layers);
  demand.forEach((d,i)=>L.circleMarker([d.lat,d.lon],{radius:Math.max(3,Math.min(11,Math.sqrt(d.population)/6)),color:'transparent',fillColor:times[i]>30?'#db9863':'#829f66',fillOpacity:.35}).bindPopup(`<div class="map-popup"><strong>${escapeHTML(d.name)}</strong><br>${number(d.population)} modeled residents${times[i]!=null?`<br>Travel: ${timeText(times[i])}`:''}</div>`).addTo(state.layers));
  existing.forEach(site=>L.circleMarker([site.lat,site.lon],{radius:6,color:'#fff',weight:2,fillColor:'#de956a',fillOpacity:1}).bindPopup(`<strong>${escapeHTML(site.name)}</strong><br>${escapeHTML(site.address || 'Existing pickup listing')}<br><small>${escapeHTML(site.baseline_note || '')}</small>${site.source_url?`<br><a href="${escapeHTML(site.source_url)}" target="_blank" rel="noopener">Source listing</a>`:''}`).addTo(state.layers));
  contextServices.forEach(site=>L.circleMarker([site.lat,site.lon],{radius:6,color:'#fff',weight:2,fillColor:'#777b89',fillOpacity:1}).bindPopup(`<strong>${escapeHTML(site.name)}</strong><br>${escapeHTML(site.address)}<br><small>${escapeHTML(site.baseline_note)}</small><br><a href="${escapeHTML(site.source_url)}" target="_blank" rel="noopener">Source listing</a>`).addTo(state.layers));
  selected.forEach((site,index)=>L.marker([site.lat,site.lon],{icon:L.divIcon({className:'site-marker',html:`<div class="pin"><span>${index+1}</span></div>`,iconSize:[34,40],iconAnchor:[17,40]})}).bindPopup(`<strong>${escapeHTML(site.name)}</strong><br>${area.id.startsWith('example')?'Synthetic example':'Potential site · availability unverified'}`).addTo(state.layers));
  state.map.fitBounds(boundary.getBounds(),{paddingTopLeft:[35,95],paddingBottomRight:[35,140],animate:false});
  $('map-loading').textContent=area.id.startsWith('example')?'Real basemap · synthetic example overlays':'Public-data boundary and location overlays';
}

function renderSchematic(area,selected,existing,demand,preview,times,contextServices=[]) {
  const [s,w,n,e]=area.bbox, width=640,height=640;
  const project=(lat,lon)=>[60+(lon-w)/(e-w)*520,95+(n-lat)/(n-s)*400];
  const polygons=area.geometry.type==='Polygon'?[area.geometry.coordinates]:area.geometry.coordinates;
  let shapes=polygons.map(poly=>`<path d="${poly.map(ring=>ring.map(([lon,lat],i)=>`${i?'L':'M'}${project(lat,lon).join(',')}`).join(' ')+'Z').join(' ')}" fill="#d9e7d0" fill-rule="evenodd" stroke="#8fae7d" stroke-width="2" stroke-dasharray="5 5"/>`).join('');
  shapes+=demand.map((d,i)=>{const [x,y]=project(d.lat,d.lon);return `<circle cx="${x}" cy="${y}" r="${Math.max(4,Math.min(11,Math.sqrt(d.population)/6))}" fill="${times[i]>30?'#db9863':'#92ad76'}" opacity=".4"><title>${escapeHTML(d.name)} · ${number(d.population)} residents</title></circle>`;}).join('');
  shapes+=existing.map(site=>{const [x,y]=project(site.lat,site.lon);return `<circle cx="${x}" cy="${y}" r="7" fill="#dd9468" stroke="white" stroke-width="2"><title>${escapeHTML(site.name)}</title></circle>`;}).join('');
  shapes+=contextServices.map(site=>{const [x,y]=project(site.lat,site.lon);return `<circle cx="${x}" cy="${y}" r="7" fill="#777b89" stroke="white" stroke-width="2"><title>${escapeHTML(site.name)} · ${escapeHTML(site.baseline_note)}</title></circle>`;}).join('');
  shapes+=selected.map((site,i)=>{const [x,y]=project(site.lat,site.lon);return `<g><circle cx="${x}" cy="${y}" r="27" fill="#478569" opacity=".09"/><path d="M${x},${y+11}c-5-6-16-13-16-23a16 16 0 0 1 32 0c0 10-11 17-16 23Z" fill="#17654f" stroke="white" stroke-width="3"/><text x="${x}" y="${y-7}" text-anchor="middle" fill="white" font-size="12" font-family="Arial">${i+1}</text><title>${escapeHTML(site.name)}</title></g>`;}).join('');
  $('map').innerHTML=`<svg class="schematic" viewBox="0 0 ${width} ${height}" preserveAspectRatio="xMidYMid slice" role="img" aria-label="Schematic boundary and location map"><defs><pattern id="grid" width="32" height="32" patternUnits="userSpaceOnUse"><path d="M32 0H0V32" fill="none" stroke="#dce6d6" stroke-width="1"/></pattern></defs><rect width="640" height="640" fill="#edf2e7"/><rect width="640" height="640" fill="url(#grid)"/>${shapes}<text x="320" y="550" text-anchor="middle" font-family="Arial" font-size="12" fill="#839375">${escapeHTML(shortName(area))}</text></svg>`;
  $('map-loading').textContent=`Schematic map · ${area.id.startsWith('example')?'synthetic example':'geographic overlays; basemap not loaded'}`;
}
function previewSites(){return [{name:'Illustrative westside site',lat:42.285,lon:-83.792},{name:'Illustrative northside site',lat:42.313,lon:-83.744},{name:'Illustrative southeast site',lat:42.25,lon:-83.704}];}
function previewExisting(){return [{name:'Example existing pickup',lat:42.281,lon:-83.747},{name:'Example existing pickup',lat:42.259,lon:-83.728}];}

(async()=>{
  try {
    state.exampleArea=(await api('/api/areas/example')).area;
    if(location.hash==='#example')chooseArea(state.exampleArea);
    if(!state.area)renderMap(state.exampleArea,previewSites(),previewExisting(),[],true);
  }catch(error){setMessage('search-status','The local server is unavailable. Start it with python app.py.',true);}
  const css=document.createElement('link');css.rel='stylesheet';css.href='https://unpkg.com/leaflet@1.9.4/dist/leaflet.css';document.head.append(css);
  const script=document.createElement('script');script.src='https://unpkg.com/leaflet@1.9.4/dist/leaflet.js';
  script.onload=()=>{state.mapReady=true;if(lastMapArgs)renderMap(...lastMapArgs);};
  script.onerror=()=>{};document.head.append(script);
})();
