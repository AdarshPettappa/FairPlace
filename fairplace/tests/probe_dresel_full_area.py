"""Full Ann Arbor three-worker download, offline replay, and routing checks."""
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import time

from probe_road_concurrency import run_phase
from probe_cached_tiles import BBOX, digest
from providers import build_graph, shortest_paths, haversine
from road_cache import TileCache, tiles_for_bbox, merge_elements

ROOT = Path(__file__).resolve().parents[1]
ENDPOINT = 'https://ovp.dresel.systems/api-na/interpreter'


def main():
    tiles = tiles_for_bbox(BBOX)
    cache = TileCache(ROOT/'data'/'cache'/'road-tiles', ENDPOINT)
    cached = []
    missing = []
    for tile in tiles:
        try:
            cache.get(tile, allow_network=False)
            cached.append(tile)
        except FileNotFoundError:
            missing.append(tile)
    report = {'started_at': datetime.now(timezone.utc).isoformat(), 'area': 'Ann Arbor',
              'bbox': BBOX, 'endpoint': ENDPOINT, 'workers': 3, 'planned_tiles': len(tiles),
              'initial_cached_tiles': len(cached), 'automatic_retries': 0,
              'application_default_changed': False,
              'scope': 'Full buffered road area only; excludes Census, site inventory, and optimization.',
              'limitations': ['Public provider load and remote caching are uncontrolled.']}
    destination = ROOT/'data'/'diagnostics'/'dresel-full-area-3-workers.json'
    def save():
        destination.write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(f'Ann Arbor: {len(tiles)} sections, {len(cached)} cached, {len(missing)} fresh downloads.', flush=True)
    if missing:
        report['phase'] = run_phase(3, missing, 1, endpoint=ENDPOINT)
    report['full_coverage'] = len(cached)+report.get('phase', {}).get('successful', 0) == len(tiles)
    save()
    if not report['full_coverage']:
        print('INCOMPLETE: '+str(destination), flush=True)
        return
    tick = time.perf_counter()
    def forbidden_network(query):
        raise AssertionError('Offline replay attempted a network request.')
    replay = TileCache(ROOT/'data'/'cache'/'road-tiles', ENDPOINT, transport=forbidden_network)
    merged = {}
    for tile in tiles:
        body, hit = replay.get(tile, allow_network=False)
        assert hit
        merge_elements(merged, body['elements'])
    first_digest = digest(merged)
    second = {}
    for tile in reversed(tiles):
        body, _ = replay.get(tile, allow_network=False)
        merge_elements(second, body['elements'])
    report['offline_replay'] = {'seconds': round(time.perf_counter()-tick, 3),
                                'passes': 2, 'cache_hits': replay.cache_hits,
                                'network_requests': replay.network_requests,
                                'identical_data': first_digest == digest(second),
                                'merged_sha256': first_digest}
    tick = time.perf_counter()
    graph, coords = build_graph(list(merged.values()), 'drive')
    origin = min(coords, key=lambda k: haversine(42.2808, -83.7430, *coords[k]))
    distances = shortest_paths(graph, origin)
    routes = []
    for name, lat, lon in [('West Ann Arbor', 42.281, -83.775),
                           ('East Ann Arbor', 42.280, -83.705)]:
        node = min(coords, key=lambda k: haversine(lat, lon, *coords[k]))
        cost = distances.get(node)
        routes.append({'destination': name, 'reachable': cost is not None and math.isfinite(cost),
                       'minutes': round(cost, 3) if cost is not None else None,
                       'snap_km': round(haversine(lat, lon, *coords[node]), 3)})
    report['graph'] = {'seconds': round(time.perf_counter()-tick, 3),
                       'unique_elements': len(merged), 'nodes': len(graph),
                       'directed_edges': sum(len(edges) for edges in graph.values()),
                       'nodes_reachable_from_center': len(distances), 'routes': routes}
    report['passed'] = (report['offline_replay']['identical_data']
                         and all(route['reachable'] for route in routes))
    report['completed_at'] = datetime.now(timezone.utc).isoformat()
    save()
    print('FINAL '+json.dumps({k: v for k, v in report.items() if k != 'phase'}), flush=True)


if __name__ == '__main__':
    main()
