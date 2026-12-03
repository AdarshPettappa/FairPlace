"""Compare 1, 2 and 4 workers without changing the application default.

Identical public Farmington Hills sections, 30-second limits, fresh local requests.
Repeat in reverse worker/tile order to reduce order effects. Remote server caching
and changing load remain uncontrolled. Provider policy permits at most four queries.
"""
from datetime import datetime, timezone
import argparse
import json
from pathlib import Path
import statistics
import time

from probe_road_concurrency import run_phase
from road_cache import QUERY_TIMEOUT_SECONDS, NETWORK_TIMEOUT_SECONDS

ROOT=Path(__file__).resolve().parents[1]
ENDPOINT='https://ovp.dresel.systems/api-na/interpreter'
DESTINATION=ROOT/'data'/'diagnostics'/'dresel-concurrency.json'


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--workers',type=int,choices=[1,2,3,4],help='Test a single worker count twice.')
    parser.add_argument('--details',action='store_true',help='Preserve prior results and save a separate detailed-response report.')
    args=parser.parse_args()
    source=json.loads((ROOT/'data'/'diagnostics'/'road-concurrency-five-workers.json').read_text(encoding='utf-8'))
    by_id={row['tile']:row for phase in source['phases'] for row in phase['results']}
    tiles=[{'id':key,'bbox':by_id[key]['bbox']} for key in source['sample_tiles']]
    order=[args.workers,args.workers] if args.workers else [1,2,4,4,2,1]
    destination=DESTINATION if not args.workers else DESTINATION.with_name(f'dresel-concurrency-{args.workers}-workers.json')
    if args.details:
        destination=destination.with_name(destination.stem+'-details.json')
    assert QUERY_TIMEOUT_SECONDS==NETWORK_TIMEOUT_SECONDS==30
    assert max(order)<=4
    report={'started_at':datetime.now(timezone.utc).isoformat(),'endpoint':ENDPOINT,
            'provider_published_limit':4,'worker_order':order,'sample_tiles':[tile['id'] for tile in tiles],
            'query_timeout_seconds':30,'network_timeout_seconds':30,'automatic_retries':0,
            'client_cache_reads':False,'successful_responses_cached':True,'application_default_changed':False,
            'limitations':['Small sample, not full-area preparation.',
                           'Provider-side caching and changing server load cannot be controlled.'],
            'phases':[]}
    def save():
        destination.write_text(json.dumps(report,indent=2),encoding='utf-8')
    for number,workers in enumerate(order,1):
        sample=tiles if number<=len(order)//2 else list(reversed(tiles))
        report['phases'].append(run_phase(workers,sample,number,endpoint=ENDPOINT))
        save()
        if number<len(order):
            time.sleep(5)
    report['summary']=[]
    for workers in sorted(set(order)):
        phases=[phase for phase in report['phases'] if phase['workers']==workers]
        rows=[row for phase in phases for row in phase['results']]
        successes=sum(row['ok'] for row in rows)
        wall=sum(phase['wall_seconds'] for phase in phases)
        report['summary'].append({'workers':workers,'requests':len(rows),'successful':successes,
            'failed':len(rows)-successes,'total_wall_seconds':round(wall,3),
            'median_request_seconds':round(statistics.median(row['seconds'] for row in rows),3),
            'successful_tiles_per_minute':round(successes/wall*60,2),
            'observed_peak_active_requests':max(phase['observed_peak_active_requests'] for phase in phases)})
    report['completed_at']=datetime.now(timezone.utc).isoformat()
    save()
    print('FINAL SUMMARY '+json.dumps(report['summary']),flush=True)
    print('Application default unchanged. Report: data/diagnostics/'+destination.name,flush=True)
