"""Retry exactly the failed sections from the five-worker test with one worker.

Local cache reads are bypassed, valid responses are saved, and no automatic
retries are made. Provider load and server-side caches may have changed.
"""
from datetime import datetime, timezone
import json
from pathlib import Path

from probe_road_concurrency import run_phase

ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/'data'/'diagnostics'/'road-concurrency-five-workers.json'
DESTINATION=ROOT/'data'/'diagnostics'/'road-failed-sequential-retry.json'


if __name__=='__main__':
    original=json.loads(SOURCE.read_text(encoding='utf-8'))
    failed=[row for phase in original['phases'] for row in phase['results'] if not row['ok']]
    tiles=[{'id':row['tile'],'bbox':row['bbox']} for row in failed]
    if len({t['id'] for t in tiles})!=len(tiles):
        raise SystemExit('Source report repeats tiles; choose a single original phase.')
    print(f'Retrying the same {len(tiles)} failed sections. One worker; fresh requests; no automatic retries.',flush=True)
    report={'started_at':datetime.now(timezone.utc).isoformat(),
            'source_report':SOURCE.name,'original_checked_at':original['checked_at'],
            'endpoint':original['endpoint'],'original_failed_tiles':[t['id'] for t in tiles],
            'workers':1,'client_cache_reads':False,'automatic_retries':0,
            'limitation':'Provider load and provider-side caching may differ from the original test.'}
    phase=run_phase(1,tiles,1)
    report['phase']=phase
    report['recovered']=[row['tile'] for row in phase['results'] if row['ok']]
    report['still_failed']=[row['tile'] for row in phase['results'] if not row['ok']]
    report['completed_at']=datetime.now(timezone.utc).isoformat()
    DESTINATION.write_text(json.dumps(report,indent=2),encoding='utf-8')
    print('COMPARISON '+json.dumps({'original_failed':len(failed),'recovered':len(report['recovered']),
          'still_failed':len(report['still_failed']),'wall_seconds':phase['wall_seconds'],
          'observed_peak_active_requests':phase['observed_peak_active_requests']}),flush=True)
    print('Report: data/diagnostics/'+DESTINATION.name,flush=True)
