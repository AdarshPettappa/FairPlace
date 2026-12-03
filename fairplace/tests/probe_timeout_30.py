"""Repeat the original five-worker sample and failed-tile serial sample at 30s.

Reports preserve the original 15s-query/20s-client measurements for comparison.
All requests bypass local cache reads; successes populate the normal cache.
"""
from datetime import datetime, timezone
import json
from pathlib import Path
import time

from probe_road_concurrency import run_phase
from road_cache import QUERY_TIMEOUT_SECONDS, NETWORK_TIMEOUT_SECONDS

ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/'data'/'diagnostics'/'road-concurrency-five-workers.json'
DESTINATION=ROOT/'data'/'diagnostics'/'road-timeouts-30-seconds.json'


if __name__=='__main__':
    original=json.loads(SOURCE.read_text(encoding='utf-8'))
    rows={r['tile']:r for phase in original['phases'] for r in phase['results']}
    sample=[{'id':key,'bbox':rows[key]['bbox']} for key in original['sample_tiles']]
    failures=[tile for tile in sample if not rows[tile['id']]['ok']]
    assert QUERY_TIMEOUT_SECONDS==NETWORK_TIMEOUT_SECONDS==30
    report={'started_at':datetime.now(timezone.utc).isoformat(),
            'source_report':SOURCE.name,'query_timeout_seconds':QUERY_TIMEOUT_SECONDS,
            'network_timeout_seconds':NETWORK_TIMEOUT_SECONDS,'client_cache_reads':False,
            'automatic_retries':0,'phases':[],
            'limitation':'Provider conditions and provider-side cache may differ from earlier tests.'}
    def save():
        DESTINATION.write_text(json.dumps(report,indent=2),encoding='utf-8')
    print('Both timeouts: 30 seconds. Same original tiles; fresh requests.',flush=True)
    report['phases'].append(run_phase(5,sample,1))
    save()
    time.sleep(5)
    report['phases'].append(run_phase(1,failures,2))
    report['completed_at']=datetime.now(timezone.utc).isoformat()
    save()
    print('FINAL SUMMARY '+json.dumps([{k:v for k,v in p.items() if k!='results'} for p in report['phases']]),flush=True)
    print('Report: data/diagnostics/'+DESTINATION.name,flush=True)
