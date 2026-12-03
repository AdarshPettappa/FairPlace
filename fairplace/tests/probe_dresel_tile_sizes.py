"""Compare larger partitions with the saved 7x7 Ann Arbor baseline."""
from datetime import datetime, timezone
import argparse
import json
from pathlib import Path
import statistics

from probe_road_concurrency import run_phase
from probe_cached_tiles import BBOX, digest
from providers import build_graph, shortest_paths, haversine
from road_cache import TileCache, merge_elements, tiles_for_bbox

ROOT = Path(__file__).resolve().parents[1]
ENDPOINT = 'https://ovp.dresel.systems/api-na/interpreter'


def partition(n):
    south, west, north, east = BBOX
    lat = [round(south+(north-south)*i/n, 8) for i in range(n+1)]
    lon = [round(west+(east-west)*i/n, 8) for i in range(n+1)]
    return [{'id': f'r{r+1:02d}-c{c+1:02d}',
             'bbox': [lat[r], lon[c], lat[r+1], lon[c+1]]}
            for r in range(n) for c in range(n)]


def offline_merge(tiles):
    cache = TileCache(ROOT/'data'/'cache'/'road-tiles', ENDPOINT)
    merged = {}
    for tile in tiles:
        body, hit = cache.get(tile, allow_network=False)
        assert hit
        merge_elements(merged, body['elements'])
    assert cache.network_requests == 0
    return merged


def graph_check(elements):
    graph, coords = build_graph(list(elements.values()), 'drive')
    origin = min(coords, key=lambda k: haversine(42.2808, -83.7430, *coords[k]))
    distances = shortest_paths(graph, origin)
    routes = []
    for name, lat, lon in [('West Ann Arbor', 42.281, -83.775),
                           ('East Ann Arbor', 42.280, -83.705)]:
        node = min(coords, key=lambda k: haversine(lat, lon, *coords[k]))
        routes.append({'destination': name, 'minutes': distances.get(node),
                       'snap_km': haversine(lat, lon, *coords[node])})
    return {'nodes': len(graph), 'directed_edges': sum(map(len, graph.values())),
            'reachable_nodes': len(distances), 'routes': routes}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--workers', type=int, choices=(1, 2, 3, 4), default=3)
    parser.add_argument('--grid', type=int, choices=(3, 4, 5), nargs='+', default=[5, 4])
    args = parser.parse_args()
    filename = ('dresel-larger-tiles.json' if args.workers == 3 and args.grid == [5, 4]
                else f'dresel-larger-tiles-{args.workers}-workers-'+ '-'.join(map(str, args.grid))+'.json')
    destination = ROOT/'data'/'diagnostics'/filename
    baseline_report = json.loads((ROOT/'data'/'diagnostics'/'dresel-full-area-3-workers.json').read_text())
    baseline = offline_merge(tiles_for_bbox(BBOX))
    baseline_digest = digest(baseline)
    baseline_graph = graph_check(baseline)
    report = {'started_at': datetime.now(timezone.utc).isoformat(), 'endpoint': ENDPOINT,
              'area': 'Ann Arbor', 'bbox': BBOX, 'workers': args.workers, 'automatic_retries': 0,
              'application_default_changed': False, 'client_cache_reads_during_download': False,
              'baseline': {'sections': 49, 'seconds': baseline_report['phase']['wall_seconds'],
                           'graph': baseline_graph, 'merged_sha256': baseline_digest},
              'limitations': ['One run per partition; changing provider load and remote caching are uncontrolled.',
                              'Baseline was measured earlier, not at the same time.',
                              'Road downloads only; excludes Census, site inventory, and optimization.'],
              'experiments': []}
    def save():
        destination.write_text(json.dumps(report, indent=2), encoding='utf-8')
    for number, n in enumerate(args.grid, 1):
        tiles = partition(n)
        phase = run_phase(args.workers, tiles, number, endpoint=ENDPOINT)
        experiment = {'grid': f'{n}x{n}', 'sections': len(tiles), 'phase': phase,
                      'full_coverage': phase['successful'] == len(tiles)}
        report['experiments'].append(experiment)
        save()
        if experiment['full_coverage']:
            merged = offline_merge(tiles)
            graph = graph_check(merged)
            experiment.update(unique_elements=len(merged), merged_sha256=digest(merged),
                              identical_to_baseline=digest(merged) == baseline_digest,
                              missing_baseline_elements=len(set(baseline)-set(merged)),
                              extra_elements=len(set(merged)-set(baseline)), graph=graph,
                              graph_matches_baseline=graph == baseline_graph)
        rows = phase['results']
        experiment['median_request_seconds'] = statistics.median(row['seconds'] for row in rows)
        experiment['response_bytes'] = sum(row.get('response', {}).get('body_bytes', 0) for row in rows)
        experiment['speedup_percent'] = round((1-phase['wall_seconds']/report['baseline']['seconds'])*100, 1)
        save()
        print('EXPERIMENT SUMMARY '+json.dumps({k: v for k, v in experiment.items() if k != 'phase'}), flush=True)
    report['completed_at'] = datetime.now(timezone.utc).isoformat()
    save()
    print('Report: '+str(destination), flush=True)


if __name__ == '__main__':
    main()
