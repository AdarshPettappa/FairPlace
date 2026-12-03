"""Live sequential Ann Arbor tile test, followed by a strictly offline replay."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import ssl
import sys
import time
import urllib.error

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import truststore
from providers import build_graph, shortest_paths, haversine
from road_cache import TileCache, tiles_for_bbox, merge_elements

ROOT = Path(__file__).resolve().parents[1]
ENDPOINT = 'https://maps.vk.com/osm/tools/overpass/api/interpreter'
# Same outer extent as the previous full Ann Arbor request; the buffer is applied once.
BBOX = [42.204668,-83.823572,42.3418941,-83.651807]


def digest(elements):
    return hashlib.sha256(json.dumps(sorted(elements.values(),key=lambda e:(e['type'],e['id'])),sort_keys=True).encode()).hexdigest()


def main():
    context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    cache_path = ROOT/'data'/'cache'/'road-tiles'
    cache = TileCache(cache_path,ENDPOINT,context=context)
    tiles = tiles_for_bbox(BBOX)
    # Start in the central area that succeeded previously, then expand outward.
    tiles.sort(key=lambda t:abs((t['bbox'][0]+t['bbox'][2])/2-42.2808)
               +abs((t['bbox'][1]+t['bbox'][3])/2+83.7430))
    started = time.perf_counter()
    report = {'checked_at':datetime.now(timezone.utc).isoformat(),'endpoint':ENDPOINT,
              'workers':1,'max_active_requests':1,'automatic_retries':0,'planned_tiles':len(tiles),
              'bbox':BBOX,'certificate_validation':'native-system-store','tiles':[]}
    destination = ROOT/'data'/'diagnostics'/'road-tiles-cached.json'
    destination.parent.mkdir(parents=True,exist_ok=True)
    def save():
        destination.write_text(json.dumps(report,indent=2),encoding='utf-8')
    merged = {}
    successful = []
    consecutive_failures = 0
    print(f'One worker; {len(tiles)} tiles, each at most 0.02 × 0.025 degrees. Successful responses are cached immediately.',flush=True)
    for tile in tiles:
        if time.perf_counter()-started>300:
            report['stop_reason']='Five-minute test budget reached; cached progress is resumable.'
            break
        tick = time.perf_counter()
        try:
            body,hit = cache.get(tile)
            merge_elements(merged,body['elements'])
            successful.append(tile)
            consecutive_failures = 0
            row = {'id':tile['id'],'bbox':tile['bbox'],'ok':True,'cache_hit':hit,
                   'elements':len(body['elements']),'seconds':round(time.perf_counter()-tick,3)}
        except (urllib.error.URLError,OSError,TimeoutError,ValueError) as exc:
            consecutive_failures += 1
            row = {'id':tile['id'],'bbox':tile['bbox'],'ok':False,
                   'error':f'{type(exc).__name__}: {exc}', 'seconds':round(time.perf_counter()-tick,3)}
        report['tiles'].append(row)
        print(json.dumps(row),flush=True)
        save()
        if consecutive_failures>=3:
            report['stop_reason']='Stopped after three consecutive failures to avoid hammering the provider.'
            break
        if not row.get('cache_hit'):
            time.sleep(1.5 if row['ok'] else 5)
    report['first_pass'] = {'seconds':round(time.perf_counter()-started,3),
                           'network_requests':cache.network_requests,'cache_hits':cache.cache_hits,
                           'successful_tiles':len(successful),'full_coverage':len(successful)==len(tiles)}
    if merged:
        tick = time.perf_counter()
        # Reopen the on-disk cache in a new instance, with any download call forced to fail.
        def forbidden_network(query):
            raise AssertionError('Offline replay attempted a network request.')
        replay = TileCache(cache_path,ENDPOINT,transport=forbidden_network)
        warm = {}
        for tile in successful:
            body,hit = replay.get(tile,allow_network=False)
            assert hit
            merge_elements(warm,body['elements'])
        report['offline_replay'] = {'seconds':round(time.perf_counter()-tick,3),
                                   'cache_hits':replay.cache_hits,'network_requests':replay.network_requests,
                                   'identical_data':digest(warm)==digest(merged)}
        graph,coords = build_graph(list(merged.values()),'drive')
        origin = min(coords,key=lambda k:haversine(42.2808,-83.7430,*coords[k]))
        distances = shortest_paths(graph,origin)
        report['graph'] = {'unique_elements':len(merged),'nodes':len(graph),
                           'directed_edges':sum(len(edges) for edges in graph.values()),
                           'nodes_reachable_from_center':len(distances), 'routes':[]}
        for name,lat,lon in [('West Ann Arbor',42.281,-83.775),('East Ann Arbor',42.280,-83.705)]:
            node = min(coords,key=lambda k:haversine(lat,lon,*coords[k]))
            report['graph']['routes'].append({'destination':name,'snap_km':round(haversine(lat,lon,*coords[node]),3),
                'network_minutes':round(distances[node],2) if node in distances else None})
    report['completed_at'] = datetime.now(timezone.utc).isoformat()
    save()
    print('SUMMARY '+json.dumps({k:v for k,v in report.items() if k not in ('tiles',)}),flush=True)
    print('Report: data/diagnostics/road-tiles-cached.json',flush=True)


if __name__=='__main__':
    main()
