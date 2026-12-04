/* DOM component tests run actual page scripts against actual HTML with mocked APIs. */
const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const path=require('node:path');
const {parseHTML}=require('../.test-deps/node_modules/linkedom');
const ROOT=path.resolve(__dirname,'..');
const read=name=>fs.readFileSync(path.join(ROOT,'static',name),'utf8');
const flush=async()=>{for(let i=0;i<8;i++)await new Promise(setImmediate);};
const clone=value=>JSON.parse(JSON.stringify(value));
const area={id:'example-test',token:'example',name:'Example town',area_km2:10,
 bbox:[42,-84,42.1,-83.9],geometry:{type:'Polygon',coordinates:[[[-84,42],[-83.9,42],[-83.9,42.1],[-84,42.1],[-84,42]]]}};
function fixture(){
 const measure={mean:5,p90:8,cvar90:10,coverage:90,population:100,low_vehicle_mean:null,other_vehicle_mean:null,unreachable_population:0};
 const model={selected:[0,1,2],times:[5,6],assignments:[0,1],metrics:measure};
 return {id:'result-1',area,source_mode:'example',demand:[{name:'A',lat:42.02,lon:-83.98,population:50},{name:'B',lat:42.03,lon:-83.97,population:50}],
 candidates:[0,1,2].map(i=>({id:String(i),name:'Venue '+i,lat:42.02+i*.01,lon:-83.98,kind:'Library'})),
 existing:[{name:'Existing',lat:42.04,lon:-83.96}],before:{...measure,mean:15,cvar90:25,coverage:50},
 before_times:[15,15],models:{equity:clone(model),median:clone(model),greedy:clone(model)},
 settings:{sites:3,mode:'drive',equity:.5,threshold:15},warnings:['Synthetic example'],sources:[],
 solver:'Fixture solver',combinations_evaluated:20,optimization_seconds:.1,travel_model:'Fixture',completed_at:'2026-12-04T12:00:00Z'};
}
function harness(name='index.html',options={}){
 const {document,window}=parseHTML(read(name));
 const storage=options.storage||new Map();
 const requests=[];const scheduled=[];const events={};let mediaListener;
 const location={hash:'',href:'http://127.0.0.1:5050/'};
 // LinkeDOM exposes select.value as read-only; browsers provide this setter.
 for(const select of document.querySelectorAll('select'))Object.defineProperty(select,'value',{
  configurable:true,get(){return this.querySelector('option[selected]')?.getAttribute('value')??this.querySelector('option')?.getAttribute('value');},
  set(value){for(const option of this.querySelectorAll('option')){if(option.getAttribute('value')===value)option.setAttribute('selected','');else option.removeAttribute('selected');}}
 });
 const response=(data,ok=true,status=200)=>({ok,status,json:async()=>data});
 const fallback=(url,init)=>{
  if(url==='/api/areas/example')return response({area});
  if(url==='/api/health')return response({census_configured:true});
  if(url==='/api/services/preview')return response({services:[]});
  if(url==='/api/preparations')return response({id:'prep-1'});
  if(url.endsWith('/cancel'))return response({status:'cancelled'});
  if(url.startsWith('/api/analyses/')&&url.endsWith('/results'))return response(fixture());
  if(url.startsWith('/api/analyses/'))return response({status:'complete',stage:'complete',message:'Ready'});
  if(url==='/api/analyses')return response({id:'analysis-1'});
  if(url.startsWith('/api/areas/search'))return response({areas:[]});
  throw Error('Unexpected API request: '+url);
 };
 const sandbox={document,location,console,URL,URLSearchParams,
  window:{location,scrollTo(){},matchMedia:()=>({matches:options.systemDark||false,addEventListener:(name,fn)=>{mediaListener=fn;}}),
          addEventListener:(name,fn)=>{events[name]=fn;}},
  localStorage:{getItem:key=>{if(options.storageFails)throw Error('Blocked');return storage.get(key)||null;},
                setItem:(key,value)=>{if(options.storageFails)throw Error('Blocked');storage.set(key,value);}},
  fetch:async(url,init={})=>{requests.push({url,init});return options.fetch?.(url,init,response)??fallback(url,init);},
  requestAnimationFrame:fn=>fn(),setTimeout:fn=>{scheduled.push(fn);return scheduled.length;},clearTimeout(){},
  FormData:class {constructor(form){this.values=new Map();for(const input of form.querySelectorAll('input[name]')){
    if(input.type==='radio' && !(input.checked??input.hasAttribute('checked')))continue;
    this.values.set(input.name,input.value);
  }}get(name){return this.values.get(name);}},
 };
 const context=vm.createContext(sandbox);
 const run=code=>vm.runInContext(code,context);
 function script(name){run(read(name));}
 return {document,window,storage,requests,scheduled,events,location,response,script,run,
  mediaChange:dark=>mediaListener({matches:dark}),
  click:id=>document.getElementById(id).dispatchEvent(new window.Event('click',{bubbles:true})),
  submit:id=>document.getElementById(id).dispatchEvent(new window.Event('submit',{bubbles:true,cancelable:true})),
  ready:()=>document.dispatchEvent(new window.Event('DOMContentLoaded'))};
}

test('theme: system default, toggle, saved preference and cross-page persistence',()=>{
 const storage=new Map();const h=harness('blog.html',{systemDark:true,storage});
 h.script('theme.js');h.ready();assert.equal(h.document.documentElement.dataset.theme,'dark');
 h.click('theme-toggle');assert.equal(h.document.documentElement.dataset.theme,'light');
 assert.equal(h.document.getElementById('theme-toggle').getAttribute('aria-pressed'),'false');
 const next=harness('our-approach.html',{systemDark:true,storage});next.script('theme.js');next.ready();
 assert.equal(next.document.documentElement.dataset.theme,'light');
});
test('theme: blocked storage and system changes do not break the page',()=>{
 const h=harness('blog.html',{storageFails:true});h.script('theme.js');h.ready();
 h.mediaChange(true);assert.equal(h.document.documentElement.dataset.theme,'dark');
 assert.doesNotThrow(()=>h.click('theme-toggle'));
 assert.equal(h.document.documentElement.dataset.theme,'light');
});
test('theme: cross-tab changes apply and deleting preference restores system setting',()=>{
 const h=harness('blog.html');h.script('theme.js');h.ready();
 h.events.storage({key:'fairplace-theme',newValue:'dark'});
 assert.equal(h.document.documentElement.dataset.theme,'dark');
 h.events.storage({key:'fairplace-theme',newValue:null});
 assert.equal(h.document.documentElement.dataset.theme,'light');
});
for(const page of ['blog.html','how-it-works.html','our-approach.html'])test('navigation: example link on '+page,()=>{
 const h=harness(page);h.script('navigation.js');h.click('header-example');assert.equal(h.location.href,'/#example');
});
test('example setup, synthetic notice, schematic map and reset',async()=>{
 const h=harness();h.script('app.js');await flush();h.click('try-example');await flush();
 assert.equal(h.document.getElementById('setup-view').hidden,false);
 assert.match(h.document.getElementById('setup-notice').textContent,/synthetic/i);
 assert.equal(h.document.getElementById('inventory-upload').hidden,true);
 assert.ok(h.document.querySelector('#map svg'));
 h.click('change-area');await flush();assert.equal(h.document.getElementById('search-view').hidden,false);
});
test('search escapes venue names and prevents selecting unsupported areas',async()=>{
 const h=harness('index.html',{fetch:(url,init,response)=>url.startsWith('/api/areas/search')?response({areas:[{...area,token:'live',name:'<img src=x onerror=alert(1)>',supported:false,unsupported_reason:'Too large'}]}):undefined});
 h.script('app.js');await flush();h.document.getElementById('area-query').value='City';h.submit('search-form');await flush();
 const button=h.document.querySelector('.area-option');assert.equal(button.disabled,true);
 assert.equal(button.querySelector('img'),null);assert.match(button.textContent,/<img/);
});
test('search failures show an error and re-enable submit',async()=>{
 const h=harness('index.html',{fetch:(url,init,response)=>url.startsWith('/api/areas/search')?response({error:'Provider unavailable'},false,502):undefined});
 h.script('app.js');await flush();h.document.getElementById('area-query').value='City';h.submit('search-form');await flush();
 assert.match(h.document.getElementById('search-status').textContent,/Provider unavailable/);
 assert.equal(h.document.getElementById('search-button').disabled,false);
});
test('US missing-key state blocks live analysis; international state does not',async()=>{
 const h=harness('index.html',{fetch:(url,init,response)=>url==='/api/health'?response({census_configured:false}):undefined});
 h.script('app.js');await flush();h.run(`chooseArea(${JSON.stringify({...area,id:'us',token:'live',country_code:'us'})})`);await flush();
 assert.equal(h.document.getElementById('analyze-button').disabled,true);
 assert.equal(h.document.getElementById('connection-notice').hidden,false);
 h.run(`chooseArea(${JSON.stringify({...area,id:'gb',token:'live',country_code:'gb'})})`);await flush();
 assert.equal(h.document.getElementById('analyze-button').disabled,false);
 assert.match(h.document.getElementById('setup-notice').textContent,/WorldPop 2020/);
 assert.ok(h.requests.some(r=>r.url==='/api/preparations'));
});
test('analysis submission renders results, model switch and comparison',async()=>{
 const h=harness();h.script('app.js');await flush();h.click('try-example');await flush();h.submit('analysis-form');await flush();
 assert.equal(h.document.getElementById('results-view').hidden,false,h.document.getElementById('analysis-error').textContent);
 assert.equal(h.document.querySelectorAll('.site-card').length,3);
 assert.equal(h.document.querySelectorAll('#comparison-body tr').length,8);
 h.document.getElementById('model-select').value='median';
 h.document.getElementById('model-select').dispatchEvent(new h.window.Event('change'));await flush();
 assert.match(h.document.getElementById('recommendation-description').textContent,/average/);
 h.click('adjust-button');assert.equal(h.document.getElementById('setup-view').hidden,false);
});
test('analysis failure returns to setup with an actionable message',async()=>{
 const h=harness('index.html',{fetch:(url,init,response)=>url==='/api/analyses/analysis-1'?response({status:'failed',stage:'network',message:'Road coverage incomplete'}):undefined});
 h.script('app.js');await flush();h.click('try-example');await flush();h.submit('analysis-form');await flush();
 assert.equal(h.document.getElementById('setup-view').hidden,false);
 assert.match(h.document.getElementById('analysis-error').textContent,/Road coverage incomplete/);
});
test('inventory component validates missing and oversized files before upload',async()=>{
 const h=harness();h.script('app.js');await flush();h.run(`chooseArea(${JSON.stringify({...area,id:'gb',token:'live',country_code:'gb'})})`);await flush();
 const input=h.document.getElementById('inventory-file');input.files=[];
 h.click('apply-inventory');await flush();assert.match(h.document.getElementById('upload-status').textContent,/Choose a CSV/);
 input.files=[{size:50001}];h.click('apply-inventory');await flush();assert.match(h.document.getElementById('upload-status').textContent,/50 KB/);
});
test('international results show grid year, unavailable vehicle comparison and provenance',async()=>{
 const result=fixture();result.source_mode='live';result.population_model='worldpop-grid';result.area={...area,id:'gb',country_code:'gb'};
 const h=harness();h.script('app.js');await flush();h.run(`state.result=${JSON.stringify(result)};renderResults()`);
 assert.match(h.document.getElementById('metrics').textContent,/population-grid groups \(2020\)/);
 assert.match(h.document.getElementById('comparison-body').textContent,/Vehicle-access comparisons are unavailable/);
 assert.match(h.document.getElementById('result-heading').textContent,/EXPERIMENTAL INTERNATIONAL/);
});
test('API component handles non-JSON server errors clearly',async()=>{
 const h=harness('index.html',{fetch:(url)=>url==='/bad-response'?{ok:false,status:503,json:async()=>{throw new SyntaxError('Unexpected token <');}}:undefined});
 h.script('app.js');await flush();
 await assert.rejects(h.run("api('/bad-response')"),/HTTP 503/);
});
test('late result response cannot reopen a plan after the user resets',async()=>{
 let resolve;
 const pending=new Promise(r=>{resolve=r;});
 const h=harness('index.html',{fetch:(url)=>url==='/api/analyses/analysis-1/results'?pending:undefined});
 h.script('app.js');await flush();h.click('try-example');await flush();h.submit('analysis-form');await flush();
 h.click('change-area');resolve(h.response(fixture()));await flush();
 assert.equal(h.document.getElementById('search-view').hidden,false);
 assert.equal(h.document.getElementById('results-view').hidden,true);
});
test('late analysis submission cannot reopen progress after reset',async()=>{
 let resolve;const pending=new Promise(r=>{resolve=r;});
 const h=harness('index.html',{fetch:url=>url==='/api/analyses'?pending:undefined});
 h.script('app.js');await flush();h.click('try-example');await flush();h.submit('analysis-form');await flush();
 h.click('change-area');resolve(h.response({id:'analysis-1'}));await flush();
 assert.equal(h.document.getElementById('search-view').hidden,false);
 assert.equal(h.document.getElementById('progress-view').hidden,true);
});
test('inventory upload applies returned area, cancels old preparation, and refreshes preview',async()=>{
 const uploaded={...area,id:'gb',token:'uploaded-token',country_code:'gb',uploaded_inventory:[{name:'Existing site'}]};
 const h=harness('index.html',{fetch:(url,init,response)=>url==='/api/inventories'?response({area:uploaded}):undefined});
 h.script('app.js');await flush();h.run(`chooseArea(${JSON.stringify({...area,id:'gb',token:'old-token',country_code:'gb'})})`);await flush();
 h.document.getElementById('inventory-file').files=[{size:100,text:async()=>'name,latitude,longitude,source_url\nExisting,42,-84,https://example.org'}];
 h.click('apply-inventory');await flush();
 assert.match(h.document.getElementById('upload-status').textContent,/1 source-documented/);
 assert.ok(h.requests.some(r=>r.url.endsWith('/cancel')));
 assert.ok(h.requests.some(r=>r.url==='/api/services/preview'&&JSON.parse(r.init.body).area_token==='uploaded-token'));
});
test('inventory server rejection stays visible and re-enables upload',async()=>{
 const h=harness('index.html',{fetch:(url,init,response)=>url==='/api/inventories'?response({error:'CSV row 2: invalid coordinates'},false,400):undefined});
 h.script('app.js');await flush();h.run(`chooseArea(${JSON.stringify({...area,id:'gb',token:'live',country_code:'gb'})})`);await flush();
 h.document.getElementById('inventory-file').files=[{size:10,text:async()=>'invalid'}];h.click('apply-inventory');await flush();
 assert.match(h.document.getElementById('upload-status').textContent,/invalid coordinates/);
 assert.equal(h.document.getElementById('apply-inventory').disabled,false);
});
test('changing walking mode restarts preparation with the prior job identifier',async()=>{
 const h=harness();h.script('app.js');await flush();h.run(`chooseArea(${JSON.stringify({...area,id:'gb',token:'live',country_code:'gb'})})`);await flush();
 const drive=h.document.querySelector('input[name="mode"][value="drive"]');const walk=h.document.querySelector('input[name="mode"][value="walk"]');
 drive.removeAttribute('checked');walk.setAttribute('checked','');walk.dispatchEvent(new h.window.Event('change'));await flush();
 const call=h.requests.filter(r=>r.url==='/api/preparations').at(-1);
 assert.equal(JSON.parse(call.init.body).mode,'walk');assert.equal(JSON.parse(call.init.body).previous_id,'prep-1');
});
test('threshold and selected form preferences are submitted correctly',async()=>{
 const h=harness();h.script('app.js');await flush();h.click('try-example');await flush();
 for(const input of h.document.querySelectorAll('input[name="sites"]')){if(input.value==='5')input.setAttribute('checked','');else input.removeAttribute('checked');}
 h.document.getElementById('threshold').value='30';h.document.getElementById('threshold').dispatchEvent(new h.window.Event('input'));
 assert.equal(h.document.getElementById('threshold-value').value,'30');
 h.submit('analysis-form');await flush();const payload=JSON.parse(h.requests.find(r=>r.url==='/api/analyses').init.body);
 assert.equal(payload.sites,5);assert.equal(payload.threshold,30);assert.equal(payload.mode,'drive');assert.equal(payload.equity,.5);
});
test('export buttons target CSV and full JSON downloads',async()=>{
 const h=harness();h.script('app.js');await flush();h.run(`state.result=${JSON.stringify(fixture())};renderResults()`);
 h.click('download-csv');assert.equal(h.location.href,'/api/analyses/result-1/results?format=csv');
 h.click('download-json');assert.equal(h.location.href,'/api/analyses/result-1/results?download=1');
});
test('example deep link opens setup without requiring live data',async()=>{
 const h=harness();h.location.hash='#example';h.script('app.js');await flush();
 assert.equal(h.document.getElementById('setup-view').hidden,false);
 assert.equal(h.requests.some(r=>r.url==='/api/health'),false);
});
test('Leaflet CDN failure leaves the schematic map usable',async()=>{
 const h=harness();h.script('app.js');await flush();
 const leaflet=h.document.querySelector('script[src*="leaflet"]');assert.ok(leaflet);
 leaflet.onerror();assert.ok(h.document.querySelector('#map svg'));
 assert.match(h.document.getElementById('map-loading').textContent,/synthetic example/);
});

function basemapHarness(){
 const h=harness();
 h.script('basemap.js');
 const env=h.run(`(()=>{
   const layers=new Set(),events={},messages=[],styles=[];
   const container=document.createElement('div');
   const raster={addTo(){layers.add(this);return this;},on(){return this;}};
   const gl={on(name,callback){events[name]=callback;},once(name,callback){events[name]=callback;},setStyle(style){styles.push(style);}};
   const vector={addTo(){layers.add(this);return this;},getContainer(){return container;},getMaplibreMap(){return gl;}};
   const mapContainer=document.createElement('div');
   const map={getContainer:()=>mapContainer,hasLayer:layer=>layers.has(layer),removeLayer:layer=>layers.delete(layer)};
   const L={tileLayer:()=>raster,maplibreGL:options=>{styles.push(options.style);return vector;}};
   globalThis.MutationObserver=class {constructor(callback){globalThis.themeMutation=callback;}observe(){}disconnect(){}};
   window.maplibregl={};
   window.FairPlaceBasemap.attach(L,map,message=>messages.push(message));
   return {layers,events,messages,styles,mapContainer,raster,vector,container};
 })()`);
 return {h,env};
}
async function loadBasemapLibraries(h){
 h.document.querySelector('script[src*="maplibre-gl-4.7.1.js"]').onload();await flush();
 h.document.querySelector('script[src*="leaflet-maplibre"]').onload();await flush();
}
test('vector basemap replaces raster only after loading and follows theme changes',async()=>{
 const {h,env}=basemapHarness();
 assert.equal(env.layers.has(env.raster),true);
 await loadBasemapLibraries(h);
 assert.equal(env.container.style.opacity,'0');
 env.events.load();assert.equal(env.layers.has(env.raster),false);
 assert.equal(env.mapContainer.classList.contains('vector-basemap'),true);
 h.document.documentElement.dataset.theme='dark';h.run('themeMutation()');
 assert.equal(env.styles.at(-1),'/static/maps/dark.json');
});
test('vector library failure preserves standard raster basemap',async()=>{
 const {h,env}=basemapHarness();
 h.document.querySelector('script[src*="maplibre-gl-4.7.1.js"]').onerror();await flush();
 assert.equal(env.layers.has(env.raster),true);
 assert.match(env.messages.at(-1),/Standard basemap/);
});
test('repeated vector errors restore raster without removing data overlays',async()=>{
 const {h,env}=basemapHarness();await loadBasemapLibraries(h);env.events.load();
 const dataOverlay={};env.layers.add(dataOverlay);
 env.events.error();env.events.error();env.events.error();
 assert.equal(env.layers.has(env.raster),true);
 assert.equal(env.layers.has(env.vector),false);
 assert.equal(env.layers.has(dataOverlay),true);
 assert.equal(env.mapContainer.classList.contains('vector-basemap'),false);
});
