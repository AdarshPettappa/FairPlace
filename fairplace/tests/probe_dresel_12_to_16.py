"""Test exact 12-15 section layouts against the prior 16-section result."""
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import statistics

from probe_dresel_tile_sizes import BBOX, ENDPOINT, offline_merge, graph_check
from probe_cached_tiles import digest
from probe_road_concurrency import run_phase
from road_cache import tiles_for_bbox

ROOT = Path(__file__).resolve().parents[1]


def partition(count):
    # Three strips, each split into 4 or 5 columns. Strip height is
    # proportional to its column count so all sections have equal area.
    columns = [count//3 + (i >= 3-count%3) for i in range(3)]
    south, west, north, east = BBOX
    tiles = []
    done = 0
    for r, n in enumerate(columns):
        bottom = round(south+(north-south)*done/count, 8)
        done += n
        top = round(south+(north-south)*done/count, 8)
        for c in range(n):
            tiles.append({'id': f'r{r+1:02d}-c{c+1:02d}', 'bbox': [
                bottom, round(west+(east-west)*c/n, 8),
                top, round(west+(east-west)*(c+1)/n, 8)]})
    assert len(tiles) == count
    area = sum((t['bbox'][2]-t['bbox'][0])*(t['bbox'][3]-t['bbox'][1]) for t in tiles)
    assert math.isclose(area, (north-south)*(east-west), rel_tol=1e-9)
    return tiles


def main():
    baseline = offline_merge(tiles_for_bbox(BBOX))
    baseline_digest = digest(baseline)
    baseline_graph = graph_check(baseline)
    prior_path = ROOT/'data'/'diagnostics'/'dresel-larger-tiles-4-workers-4-3.json'
    prior = json.loads(prior_path.read_text())
    sixteen = next(e for e in prior['experiments'] if e['sections'] == 16)
    report = {'started_at': datetime.now(timezone.utc).isoformat(), 'endpoint': ENDPOINT,
              'bbox': BBOX, 'workers': 4, 'automatic_retries': 0,
              'application_default_changed': False, 'client_cache_reads_during_download': False,
              'prior_16_section_result': {'report': prior_path.name,
                  'seconds': sixteen['phase']['wall_seconds'],
                  'successful': sixteen['phase']['successful'],
                  'failed': sixteen['phase']['failed']},
              'limitations': ['Single run per layout; provider load and remote caching uncontrolled.',
                  '16-section result is from the preceding test, avoiding immediate duplicate queries.',
                  'Layouts differ in shape as well as section count; full road area is unchanged.',
                  'Road-data timing only; excludes Census, inventory, and optimization.'],
              'experiments': []}
    destination = ROOT/'data'/'diagnostics'/'dresel-12-to-16-sections-4-workers.json'
    def save():
        destination.write_text(json.dumps(report, indent=2), encoding='utf-8')
    for number, count in enumerate(range(12, 16), 1):
        tiles = partition(count)
        phase = run_phase(4, tiles, number, endpoint=ENDPOINT)
        result = {'sections': count, 'phase': phase,
                  'full_coverage': phase['successful'] == count,
                  'median_request_seconds': statistics.median(r['seconds'] for r in phase['results'])}
        report['experiments'].append(result)
        save()
        if result['full_coverage']:
            merged = offline_merge(tiles)
            graph = graph_check(merged)
            result.update(identical_to_baseline=digest(merged) == baseline_digest,
                          graph_matches_baseline=graph == baseline_graph,
                          missing_baseline_elements=len(set(baseline)-set(merged)),
                          unique_elements=len(merged), graph=graph)
            save()
        print('LAYOUT SUMMARY '+json.dumps({k:v for k,v in result.items() if k != 'phase'}), flush=True)
    report['completed_at'] = datetime.now(timezone.utc).isoformat()
    save()
    print('Report: '+str(destination), flush=True)


if __name__ == '__main__':
    main()
