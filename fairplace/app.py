"""Local FairPlace web application. Run: python app.py"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import io
import csv
import json
import logging
import math
import os
from pathlib import Path
import threading
import time
import uuid
import hashlib
import hmac

from flask import Flask, jsonify, request, send_from_directory, Response
from itsdangerous import URLSafeSerializer, BadSignature

from optimizer import solve
from providers import DataError, search, example_area, example_dataset, live_dataset
from service_inventory import source_inventory
from prepared_data import prepare,cache_key
from road_cache import ROAD_WORKERS
from cache_limits import ROAD_CACHE_BYTES, PREPARED_CACHE_BYTES, TTL_JITTER_SECONDS
from local_config import load_local_key
from international import is_us
from runtime_config import settings as runtime_settings
from job_store import JobStore, InstanceLease

RUNTIME=runtime_settings()
if not RUNTIME['PRODUCTION']:
    load_local_key()

ROOT = Path(__file__).parent
app = Flask(__name__, static_folder='static')
app.config['MAX_CONTENT_LENGTH'] = 150_000
app.config.update(RUNTIME)
signer = URLSafeSerializer(RUNTIME['SIGNING_SECRET'] or os.urandom(32).hex(), salt='area')
executor = ThreadPoolExecutor(max_workers=1)
jobs = JobStore(RUNTIME['DATA_DIR']/'jobs.sqlite3') if RUNTIME['PRODUCTION'] else {}
jobs_lock = threading.Lock()
logger = logging.getLogger(__name__)
search_slots = threading.BoundedSemaphore(2)
runtime_started = not RUNTIME['PRODUCTION']
instance_lease = None


class PreparationCancelled(Exception):
    pass


@app.after_request
def headers(response):
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    response.headers['X-Frame-Options'] = 'SAMEORIGIN'
    if app.config['PRODUCTION'] and request.is_secure:
        response.headers['Strict-Transport-Security'] = 'max-age=31536000'
    if request.path.startswith('/api/'):
        response.headers['Cache-Control'] = 'no-store'
    return response


@app.before_request
def local_only():
    if request.host.split(':')[0].lower() not in app.config['ALLOWED_HOSTS']:
        return jsonify(error='This hostname is not configured for FairPlace.'),403
    local_health = request.path=='/api/health' and request.remote_addr in ('127.0.0.1','::1')
    if app.config['REQUIRE_HTTPS'] and not request.is_secure and not local_health:
        return jsonify(error='Use the HTTPS address for FairPlace.'),400
    if app.config['PRODUCTION'] and not runtime_started:
        return jsonify(error='The analysis worker is starting. Please retry.'),503
    if request.method == 'POST':
        origin = request.headers.get('Origin')
        if origin and origin != request.host_url.rstrip('/'):
            return jsonify(error='Cross-origin submissions are not supported.'),403
        if request.headers.get('Sec-Fetch-Site')=='cross-site':
            return jsonify(error='Cross-site submissions are not supported.'),403
    if app.config['RATE_LIMITS_ENABLED'] and request.path.startswith('/api/') and request.path!='/api/health':
        client=hmac.new(signer.secret_keys[-1],(request.remote_addr or 'unknown').encode(),hashlib.sha256).hexdigest()
        policies=[('api:'+client,240)]
        if request.path=='/api/areas/search':policies.extend([('search:'+client,6),('search:global',60)])
        if request.method=='POST':policies.append(('submit:'+client,12))
        for key,limit in policies:
            retry=jobs.rate_limit(key,limit)
            if retry:
                response=jsonify(error='Too many requests. Please wait before trying again.')
                response.status_code=429;response.headers['Retry-After']=str(retry)
                return response


@app.get('/')
def index():
    return send_from_directory(app.static_folder,'index.html')


@app.get('/blog')
def blog():
    return send_from_directory(app.static_folder,'blog.html')


@app.get('/research/dearborn/')
@app.get('/research/dearborn/<path:filename>')
def dearborn_research(filename='report.html'):
    return send_from_directory(ROOT/'data'/'studies'/'dearborn'/'results', filename)


@app.get('/how-it-works')
@app.get('/our-approach')
def information():
    return send_from_directory(app.static_folder,request.path.strip('/')+'.html')


@app.get('/api/health')
def health():
    return jsonify(status='ok',app='FairPlace',live_requires_internet=True,
                   census_configured=bool(os.environ.get('CENSUS_API_KEY')),
                   analysis_workers=1,road_downloads='parallel-cached-tiles',road_workers=ROAD_WORKERS,
                   road_sections=13,road_cache_max_bytes=ROAD_CACHE_BYTES,
                   prepared_cache_max_bytes=PREPARED_CACHE_BYTES,cache_ttl_jitter_seconds=TTL_JITTER_SECONDS,
                   international_analysis='experimental',international_population_year=2020,
                   service_inventory='ann-arbor-directory-v1',prepared_data_cache=True,road_cache_days=1,
                   persistent_jobs=app.config['PRODUCTION'],request_limits=app.config['RATE_LIMITS_ENABLED'])


@app.post('/api/services/preview')
def services_preview():
    payload = request.get_json(silent=True)
    if not isinstance(payload,dict):
        return jsonify(error='Select an area first.'),400
    token = payload.get('area_token')
    if token=='example':
        return jsonify(services=[],scope='Synthetic example; real directory is not applied.')
    try:
        area = signer.loads(token)
    except (BadSignature,TypeError):
        return jsonify(error='Search for and select an area first.'),400
    return jsonify(services=source_inventory(area),baseline_service_type='grocery_pickup',
                   scope='Selected directory-documented programs; not a complete service inventory.')


@app.post('/api/inventories')
def upload_inventory():
    from service_inventory import parse_inventory_csv
    payload = request.get_json(silent=True)
    if not isinstance(payload,dict) or payload.get('area_token')=='example':
        return jsonify(error='Select a live area before uploading an inventory.'),400
    try:
        area = signer.loads(payload.get('area_token'))
        area['uploaded_inventory'] = parse_inventory_csv(payload.get('csv'),area)
    except (BadSignature,TypeError):
        return jsonify(error='Search for and select an area first.'),400
    except ValueError as exc:
        return jsonify(error=str(exc)),400
    return jsonify(area={**area,'token':signer.dumps(area)},services=source_inventory(area))


@app.get('/api/areas/example')
def example():
    area = example_area()
    return jsonify(area={**area,'token':'example'})


@app.get('/api/areas/search')
def areas():
    query = request.args.get('q','').strip()
    if not 3 <= len(query) <= 120:
        return jsonify(error='Enter an area name between 3 and 120 characters.'),400
    if not search_slots.acquire(blocking=False):
        response=jsonify(error='Area search is busy. Please try again shortly.')
        response.status_code=429;response.headers['Retry-After']='5'
        return response
    try:
        found = search(query)
        return jsonify(areas=[{**area,'token':signer.dumps(area)} for area in found])
    except DataError as exc:
        return jsonify(error=str(exc)),502
    finally:
        search_slots.release()


def validate(payload):
    if not isinstance(payload,dict):
        raise ValueError('Submit an analysis object.')
    mode = payload.get('mode','drive')
    if mode not in ('walk','drive'):
        raise ValueError('Choose walking or driving.')
    p = payload.get('sites',3)
    if type(p) is not int or p not in (1,2,3,5):
        raise ValueError('Choose 1, 2, 3, or 5 new sites.')
    equity = payload.get('equity',.5)
    threshold = payload.get('threshold',15)
    if type(equity) not in (float,int) or not math.isfinite(equity) or not 0<=equity<=1:
        raise ValueError('Equity weight must be between 0 and 1.')
    if type(threshold) not in (float,int) or not math.isfinite(threshold) or not 5<=threshold<=60:
        raise ValueError('Coverage threshold must be between 5 and 60 minutes.')
    token = payload.get('area_token')
    if token == 'example':
        area = example_area()
    else:
        try:
            area = signer.loads(token)
        except (BadSignature,TypeError):
            raise ValueError('Search for and select an area first.')
    return {'mode':mode,'sites':p,'equity':float(equity),'threshold':float(threshold),
            'example':token=='example'},area


def run_job(job_id,settings,area):
    def progress(stage,message):
        with jobs_lock:
            if jobs[job_id].get('cancel_requested'):
                raise PreparationCancelled()
            jobs[job_id].update(status='running',stage=stage,message=message)
    try:
        started = time.perf_counter()
        progress('population','Preparing your selected area')
        dataset = example_dataset(settings['mode'],progress) if settings['example'] else prepare(area,settings['mode'],progress)
        if jobs[job_id].get('kind')=='preparation':
            with jobs_lock:
                jobs[job_id].update(status='complete',stage='complete',message='Area data is ready. Find suitable locations to run your chosen plan.')
            return
        if len(dataset['candidates'])<settings['sites']:
            raise DataError(f"Only {len(dataset['candidates'])} candidate sites were found. Choose a smaller site budget.")
        progress('optimization','Comparing site combinations and evaluating accessibility')
        start = time.perf_counter()
        solution = solve(dataset['matrix'],dataset['baseline'],dataset['demand'],
                         settings['sites'],settings['equity'],settings['threshold'])
        result = {k:v for k,v in dataset.items() if k not in ('matrix','baseline')}
        result.update(solution)
        result.update(id=job_id, settings=settings, before_times=dataset['baseline'],
                      completed_at=datetime.now(timezone.utc).isoformat(),
                      analysis_seconds=round(time.perf_counter()-started,3),
                      optimization_seconds=round(time.perf_counter()-start,3))
        with jobs_lock:
            jobs[job_id].update(status='complete',stage='complete',message='Your recommendations are ready.',result=result)
    except PreparationCancelled:
        with jobs_lock:
            jobs[job_id].update(status='cancelled',message='Preparation stopped; downloaded sections were retained.')
    except Exception as exc:
        logger.exception('Analysis failed: %s',job_id)
        message = str(exc) if isinstance(exc,(DataError,ValueError)) else 'Analysis could not finish. Please retry or use the offline example.'
        with jobs_lock:
            jobs[job_id].update(status='failed',message=message)


@app.post('/api/analyses')
def create_analysis():
    return submit_job('analysis')


@app.post('/api/preparations')
def create_preparation():
    return submit_job('preparation')


@app.post('/api/preparations/<job_id>/cancel')
def cancel_preparation(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
        if not job or job.get('kind')!='preparation':
            return jsonify(error='Preparation not found.'),404
        if job['status'] in ('queued','running'):
            job['cancel_requested'] = True
            if job['status']=='queued':
                job['status']='cancelled'
        return jsonify(status=job['status'])


def submit_job(kind):
    payload = request.get_json(silent=True)
    try:
        settings,area = validate(payload)
    except ValueError as exc:
        return jsonify(error=str(exc)),400
    if not settings['example'] and is_us(area) and not os.environ.get('CENSUS_API_KEY'):
        return jsonify(error='Live population analysis requires a free Census API key. '
                       'Set CENSUS_API_KEY before starting FairPlace, or explore the offline example.'),400
    with jobs_lock:
        fingerprint = kind+cache_key(area,settings['mode'])
        if kind=='analysis':
            fingerprint += json.dumps({k:settings[k] for k in ('sites','equity','threshold')},sort_keys=True)
        if kind=='preparation':
            previous = jobs.get(payload.get('previous_id'))
            if previous and previous.get('fingerprint')!=fingerprint and previous.get('kind')=='preparation' and previous['status'] in ('queued','running'):
                previous['cancel_requested'] = True
                if previous['status']=='queued':
                    previous['status']='cancelled'
        for existing in jobs.values():
            if existing.get('fingerprint')==fingerprint and not existing.get('cancel_requested') and existing['status'] in ('queued','running'):
                return jsonify(id=existing['id'],status=existing['status'],reused=True),202
        if sum(j['status'] in ('queued','running') for j in jobs.values())>=3:
            return jsonify(error='The local analysis queue is full. Please wait for the current analysis.'),429
        if app.config['RATE_LIMITS_ENABLED']:
            retry=jobs.rate_limit('new-jobs:global',30)
            if retry:
                response=jsonify(error='The analysis service is busy. Please retry shortly.')
                response.status_code=429;response.headers['Retry-After']=str(retry)
                return response
        # Production results persist on the configured disk; local tests use memory.
        if len(jobs)>=100:
            for key in list(jobs):
                if jobs[key]['status'] in ('complete','failed','cancelled'):
                    del jobs[key]
                    break
        job_id = uuid.uuid4().hex
        jobs[job_id] = {'id':job_id,'kind':kind,'fingerprint':fingerprint,'status':'queued','stage':'queued','message':'Waiting for the analysis worker.',
                        'inputs':{'settings':settings,'area':area}}
    executor.submit(run_job,job_id,settings,area)
    return jsonify(id=job_id,status='queued'),202


@app.get('/api/analyses/<job_id>')
def get_analysis(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
        if not job:
            return jsonify(error='Analysis not found. It may have expired; please submit it again.'),404
        return jsonify({k:v for k,v in job.items() if k not in ('result','fingerprint','cancel_requested','inputs')})


@app.get('/api/analyses/<job_id>/results')
def get_results(job_id):
    with jobs_lock:
        job = jobs.get(job_id)
        if not job:
            return jsonify(error='Analysis not found.'),404
        if job.get('kind')=='preparation':
            return jsonify(error='This task prepares area data; submit an analysis to receive recommendations.'),409
        if job['status']!='complete':
            return jsonify(error=job['message']),409
        result = job['result']
    if request.args.get('format')=='csv':
        buffer = io.StringIO(newline='')
        writer = csv.writer(buffer)
        writer.writerow(['source_mode','model','site_id','name','latitude','longitude','verified'])
        for model,solution in result['models'].items():
            for i in solution['selected']:
                c = result['candidates'][i]
                name = c['name']
                # Prevent spreadsheet formula execution from externally supplied OSM names.
                if name.lstrip().startswith(('=','+','-','@')):
                    name = "'"+name
                writer.writerow([result['source_mode'],model,c['id'],name,c['lat'],c['lon'],False])
        return Response(buffer.getvalue(),mimetype='text/csv',headers={'Content-Disposition':f'attachment; filename="fairplace-{job_id[:8]}.csv"'})
    response = jsonify(result)
    if request.args.get('download')=='1':
        response.headers['Content-Disposition'] = f'attachment; filename="fairplace-{job_id[:8]}.json"'
    return response


def start_runtime():
    """Acquire one process lease and resume persisted jobs before accepting HTTP."""
    global instance_lease,runtime_started
    if runtime_started:return
    instance_lease=InstanceLease(RUNTIME['DATA_DIR']/'worker.lock').acquire()
    with jobs_lock:
        for job in list(jobs.values()):
            if job['status'] not in ('queued','running'):continue
            if job.get('cancel_requested'):
                job.update(status='cancelled',message='Preparation cancelled before restart.')
                continue
            if not job.get('inputs'):
                job.update(status='failed',message='This older task cannot resume. Please submit it again.')
                continue
            job.update(status='queued',stage='queued',message='Resuming after server restart; cached downloads will be reused.')
            executor.submit(run_job,job['id'],job['inputs']['settings'],job['inputs']['area'])
    runtime_started=True


if __name__=='__main__':
    if RUNTIME['PRODUCTION']:
        raise SystemExit('Use python serve.py for production; app.py is the local development server.')
    logging.basicConfig(level=logging.INFO)
    port = int(os.environ.get('PORT','5050'))
    print(f'\nFairPlace is ready at http://127.0.0.1:{port}\n',flush=True)
    app.run(host='127.0.0.1',port=port,debug=False,threaded=True)
