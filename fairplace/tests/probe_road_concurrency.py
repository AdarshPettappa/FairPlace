"""Small, counterbalanced 1-vs-2-worker road-download benchmark.

Four identical tiles per phase, two phases per worker count, no client-cache
reads or automatic retries. Successful responses still populate the tile cache.
Provider-side caching and changing server load cannot be controlled by this test.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import ssl
import statistics
import random
import sys
import threading
import time
import urllib.error

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import truststore
from road_cache import TileCache, tiles_for_bbox, QUERY_TIMEOUT_SECONDS, NETWORK_TIMEOUT_SECONDS

ROOT = Path(__file__).resolve().parents[1]
ENDPOINT = 'https://maps.vk.com/osm/tools/overpass/api/interpreter'
BBOX = [42.204668,-83.823572,42.3418941,-83.651807]


def run_phase(workers, tiles, phase_number, endpoint=ENDPOINT):
    context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    lock = threading.Lock()
    active = 0
    peak = 0
    def download(tile):
        nonlocal active,peak
        cache = TileCache(ROOT/'data'/'cache'/'road-tiles',endpoint,context=context)
        def measured_transport(query):
            nonlocal active,peak
            with lock:
                active += 1
                peak = max(peak,active)
            try:
                return cache._download(query)
            finally:
                with lock:
                    active -= 1
        cache.transport = measured_transport
        started = time.perf_counter()
        row = {'tile':tile['id'],'bbox':tile['bbox'],'workers':workers,'phase':phase_number}
        try:
            body,hit = cache.get(tile,refresh=True)
            row.update(ok=True,cache_hit=hit,elements=len(body['elements']),
                       osm_timestamp=body.get('osm3s',{}).get('timestamp_osm_base'))
        except (urllib.error.URLError,OSError,TimeoutError,ValueError) as exc:
            row.update(ok=False,error=f'{type(exc).__name__}: {exc}')
        if cache.last_response:
            row['response']=cache.last_response
        row.update(seconds=round(time.perf_counter()-started,3),network_requests=cache.network_requests)
        print(json.dumps(row),flush=True)
        return row
    started = time.perf_counter()
    print(f'PHASE {phase_number}: {workers} worker(s), {len(tiles)} fresh requests.',flush=True)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(download,tile) for tile in tiles]
        results = [future.result() for future in as_completed(futures)]
    seconds = time.perf_counter()-started
    phase = {'phase':phase_number,'workers':workers,'wall_seconds':round(seconds,3),
             'query_timeout_seconds':QUERY_TIMEOUT_SECONDS,'network_timeout_seconds':NETWORK_TIMEOUT_SECONDS,
             'observed_peak_active_requests':peak,'successful':sum(r['ok'] for r in results),
             'failed':sum(not r['ok'] for r in results),'requests':sum(r['network_requests'] for r in results),
             'results':sorted(results,key=lambda r:r['tile'])}
    print('PHASE SUMMARY '+json.dumps({k:v for k,v in phase.items() if k!='results'}),flush=True)
    return phase


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--workers',nargs='+',type=int,choices=range(1,6))
    parser.add_argument('--samples',type=int,default=4)
    parser.add_argument('--area',choices=['ann-arbor','farmington-hills'],default='ann-arbor')
    parser.add_argument('--uncached',action='store_true')
    args=parser.parse_args()
    if not 1<=args.samples<=20:
        parser.error('--samples must be between 1 and 20')
    bbox=BBOX
    if args.area=='farmington-hills':
        match=None
        for path in (ROOT/'data'/'cache').glob('*.json'):
            try:
                value=json.loads(path.read_text(encoding='utf-8'))
                if isinstance(value,list):
                    match=next((row for row in value if isinstance(row,dict)
                        and row.get('display_name','').startswith('Farmington Hills,')
                        and 'boundingbox' in row),match)
            except (OSError,ValueError):
                continue
        if not match:
            raise SystemExit('Search for Farmington Hills once in the website before running this test.')
        south,north,west,east=map(float,match['boundingbox'])
        bbox=[south-.018,west-.024,north+.018,east+.024]
    by_id = {t['id']:t for t in tiles_for_bbox(bbox)}
    # Two previously failed central tiles and two successful controls.
    sample = [by_id[k] for k in ['r04-c04','r04-c03','r05-c04','r06-c05']]
    if args.samples!=4 or args.uncached or args.area!='ann-arbor':
        available=list(by_id.values())
        if args.uncached:
            checker=TileCache(ROOT/'data'/'cache'/'road-tiles',ENDPOINT)
            unavailable=[]
            for tile in available:
                try:
                    checker.get(tile,allow_network=False)
                except FileNotFoundError:
                    unavailable.append(tile)
            available=unavailable
        random.Random(598).shuffle(available)
        if len(available)<args.samples:
            raise SystemExit(f'Only {len(available)} eligible tiles; reduce --samples.')
        sample=available[:args.samples]
    order=args.workers or [1,2,2,1]
    report = {'checked_at':datetime.now(timezone.utc).isoformat(),'endpoint':ENDPOINT,
              'area':args.area,'initially_uncached':args.uncached,
              'sample_tiles':[t['id'] for t in sample], 'worker_order':order,
              'client_cache_reads':False,'successful_responses_cached':True,'automatic_retries':0,
              'limitations':['Small sample; provider load may change between phases.',
                             'Provider-side caching is outside our control.'],'phases':[]}
    filename='road-concurrency-five-workers.json' if order==[5] else 'road-concurrency.json'
    destination = ROOT/'data'/'diagnostics'/filename
    destination.parent.mkdir(parents=True,exist_ok=True)
    def save():
        destination.write_text(json.dumps(report,indent=2),encoding='utf-8')
    for number,workers in enumerate(order,1):
        # Reverse request order in the second half to reduce order effects.
        tiles = sample if number<=2 else list(reversed(sample))
        report['phases'].append(run_phase(workers,tiles,number))
        save()
        if number<len(order):
            time.sleep(5)
    report['summary'] = []
    for workers in sorted(set(order)):
        phases = [p for p in report['phases'] if p['workers']==workers]
        rows = [r for p in phases for r in p['results']]
        seconds = sum(p['wall_seconds'] for p in phases)
        successes = sum(r['ok'] for r in rows)
        report['summary'].append({'workers':workers,'requests':len(rows),'successful':successes,
                                  'failed':len(rows)-successes,'total_wall_seconds':round(seconds,3),
                                  'median_request_seconds':round(statistics.median(r['seconds'] for r in rows),3),
                                  'successful_tiles_per_minute':round(successes/seconds*60,2),
                                  'observed_peak_active_requests':max(p['observed_peak_active_requests'] for p in phases)})
    report['completed_at'] = datetime.now(timezone.utc).isoformat()
    save()
    print('FINAL SUMMARY '+json.dumps(report['summary']),flush=True)
    print('Report: data/diagnostics/'+filename,flush=True)


if __name__=='__main__':
    main()
