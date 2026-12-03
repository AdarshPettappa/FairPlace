"""Test three workers on two disjoint, previously unrequested tile samples."""
from datetime import datetime, timezone
import json
from pathlib import Path
import random

from probe_road_concurrency import run_phase
from road_cache import TileCache, tiles_for_bbox

ROOT = Path(__file__).resolve().parents[1]
ENDPOINT = 'https://ovp.dresel.systems/api-na/interpreter'


def main():
    diagnostics = ROOT/'data'/'diagnostics'
    requested = set()
    for path in diagnostics.glob('*.json'):
        report = json.loads(path.read_text(encoding='utf-8'))
        if report.get('endpoint') != ENDPOINT:
            continue
        for phase in report.get('phases', []):
            requested.update(tuple(row['bbox']) for row in phase.get('results', []))
    match = None
    for path in (ROOT/'data'/'cache').glob('*.json'):
        value = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(value, list):
            match = next((row for row in value if isinstance(row, dict)
                          and row.get('display_name', '').startswith('Farmington Hills,')
                          and 'boundingbox' in row), match)
    if not match:
        raise SystemExit('No saved Farmington Hills boundary.')
    south, north, west, east = map(float, match['boundingbox'])
    cache = TileCache(ROOT/'data'/'cache'/'road-tiles', ENDPOINT)
    eligible = []
    for tile in tiles_for_bbox([south-.018, west-.024, north+.018, east+.024]):
        if tuple(tile['bbox']) in requested:
            continue
        try:
            cache.get(tile, allow_network=False)
        except FileNotFoundError:
            eligible.append(tile)
    random.Random(59803).shuffle(eligible)
    if len(eligible) < 20:
        raise SystemExit(f'Only {len(eligible)} unrequested, uncached tiles available; need 20.')
    tiles = eligible[:20]
    report = {'started_at': datetime.now(timezone.utc).isoformat(), 'endpoint': ENDPOINT,
              'workers': 3, 'query_timeout_seconds': 30, 'network_timeout_seconds': 30,
              'automatic_retries': 0, 'client_cache_reads': False,
              'successful_responses_cached': True, 'application_default_changed': False,
              'sampling': 'Two disjoint batches of ten, excluding prior Dresel benchmark requests and valid cache entries.',
              'limitations': ['Provider load and other users requests are uncontrolled.',
                              'Small sample; not full-area preparation.'], 'phases': []}
    destination = diagnostics/'dresel-concurrency-3-workers-unique.json'
    for number in (1, 2):
        report['phases'].append(run_phase(3, tiles[(number-1)*10:number*10], number, endpoint=ENDPOINT))
        destination.write_text(json.dumps(report, indent=2), encoding='utf-8')
    report['completed_at'] = datetime.now(timezone.utc).isoformat()
    destination.write_text(json.dumps(report, indent=2), encoding='utf-8')
    print('SUMMARY '+json.dumps([{k: v for k, v in p.items() if k != 'results'} for p in report['phases']]), flush=True)


if __name__ == '__main__':
    main()
