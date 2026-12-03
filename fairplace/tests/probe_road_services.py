"""Opt-in network diagnostic; not part of the offline unit-test suite.

Run from fairplace: python tests/probe_road_services.py --provider primary --method GET
No Census key is read or transmitted. Queries contain only public coordinates.
"""
import argparse
from datetime import datetime, timezone
import json
import re
from pathlib import Path
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from providers import osm_query, build_graph, shortest_paths, haversine

ENDPOINTS = [
    'https://overpass-api.de/api/interpreter',
    'https://overpass.private.coffee/api/interpreter',
    'https://maps.vk.com/osm/tools/overpass/api/interpreter',
]
TINY = ('[out:json][timeout:30];'
        'way["highway"](42.279,-83.750,42.281,-83.747);'
        'out body;>;out skel qt;')


def probe(endpoint, method, query, ssl_context=None, size='tiny', collector=None):
    encoded = urllib.parse.urlencode({'data': query}).encode()
    request = urllib.request.Request(
        endpoint + ('?' + encoded.decode() if method == 'GET' else ''),
        data=encoded if method == 'POST' else None,
        headers={'User-Agent': 'FairPlaceResearch/0.1 (local educational facility-location pilot)',
                 'Accept': 'application/json'}, method=method)
    started = time.perf_counter()
    result = {'endpoint': endpoint, 'method': method, 'size': size, 'query': query}
    try:
        with urllib.request.urlopen(request, timeout=30, context=ssl_context) as response:
            raw = response.read(50_000_001)
            result.update(http_status=response.status, bytes=len(raw))
            if len(raw) > 50_000_000:
                raise ValueError('Diagnostic response exceeded 50 MB')
            body = json.loads(raw)
            result.update(ok='remark' not in body and 'elements' in body,
                          elements=len(body.get('elements', [])),
                          ways=sum(e['type'] == 'way' for e in body.get('elements', [])),
                          remark=body.get('remark'))
            if result['ok'] and size != 'tiny':
                elements = body['elements']
                if collector is not None:
                    for element in elements:
                        identity = (element['type'],element['id'])
                        previous = collector.get(identity,{})
                        collector[identity] = {**previous,**element}
                result['mapped_food_facilities'] = sum(
                    e.get('tags',{}).get('social_facility') in ('food_bank','food_pantry','soup_kitchen')
                    or e.get('tags',{}).get('amenity')=='food_bank' for e in elements)
                result['mapped_candidate_features'] = sum(
                    e.get('tags',{}).get('amenity') in ('community_centre','library','townhall','place_of_worship')
                    for e in elements)
                graph_start = time.perf_counter()
                graph, coordinates = build_graph(elements, 'drive')
                result['graph_nodes'] = len(graph)
                result['directed_edges'] = sum(len(edges) for edges in graph.values())
                result['graph_build_seconds'] = round(time.perf_counter()-graph_start,3)
                origin = min(coordinates, key=lambda k:haversine(42.2808,-83.7430,*coordinates[k]))
                distances = shortest_paths(graph, origin)
                result['reachable_from_center'] = len(distances)
                result['sample_routes'] = []
                for name,lat,lon in [('West Ann Arbor',42.281,-83.775),('East Ann Arbor',42.280,-83.705)]:
                    destination = min(coordinates, key=lambda k:haversine(lat,lon,*coordinates[k]))
                    result['sample_routes'].append({'destination':name,
                        'snap_km':round(haversine(lat,lon,*coordinates[destination]),3),
                        'network_minutes':round(distances[destination],2) if destination in distances else None})
    except urllib.error.HTTPError as exc:
        result.update(ok=False, http_status=exc.code, error=str(exc),
                      response_excerpt=exc.read(400).decode('utf-8', errors='replace'))
    except (urllib.error.URLError, OSError, TimeoutError, ValueError) as exc:
        result.update(ok=False, error=f'{type(exc).__name__}: {exc}')
    result['seconds'] = round(time.perf_counter() - started, 2)
    print(json.dumps(result), flush=True)
    return result


def probe_endpoint(endpoint):
    # One request at a time to each public instance.
    return [probe(endpoint, method, TINY) for method in ('GET', 'POST')]


def provider_status(endpoint,context=None):
    url=endpoint.rsplit('/',1)[0]+'/status'
    request=urllib.request.Request(url,headers={'User-Agent':'FairPlaceResearch/0.1 (local educational facility-location pilot)'})
    try:
        with urllib.request.urlopen(request,timeout=20,context=context) as response:
            body=response.read(20000).decode('utf-8',errors='replace')
            body=re.sub(r'(?im)^Connected as:.*$', 'Connected as: [redacted]',body)
            body=re.sub(r'\b(?:\d{1,3}\.){3}\d{1,3}\b','[address redacted]',body)
            result={'endpoint':url,'http_status':response.status,'status_text':body,
                    'retry_after':response.headers.get('Retry-After')}
    except (urllib.error.URLError,OSError,TimeoutError) as exc:
        result={'endpoint':url,'error':f'{type(exc).__name__}: {exc}'}
    print(json.dumps(result),flush=True)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Sequential road-service probe: one worker, no overlapping requests.')
    parser.add_argument('--provider', choices=['primary', 'backup', 'vk', 'all'], default='primary')
    parser.add_argument('--method', choices=['GET', 'POST', 'both'], default='GET')
    parser.add_argument('--system-trust', action='store_true', help='Validate TLS using the native system certificate store.')
    parser.add_argument('--size', choices=['tiny','medium','ann-arbor','progression','tiled'], default='tiny')
    parser.add_argument('--status-only',action='store_true',help='Read provider status without running any map query.')
    args = parser.parse_args()
    context = None
    if args.system_trust:
        import ssl
        import truststore
        context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    endpoints = ENDPOINTS if args.provider == 'all' else [ENDPOINTS[{'primary':0, 'backup':1, 'vk':2}[args.provider]]]
    if args.status_only:
        results=[provider_status(endpoint,context) for endpoint in endpoints]
        destination=Path(__file__).resolve().parents[1]/'data'/'diagnostics'/'road-provider-status.json'
        destination.parent.mkdir(parents=True,exist_ok=True)
        destination.write_text(json.dumps({'checked_at':datetime.now(timezone.utc).isoformat(),'results':results},indent=2),encoding='utf-8')
        raise SystemExit(0)
    methods = ('GET', 'POST') if args.method == 'both' else (args.method,)
    sizes = ['medium','ann-arbor'] if args.size=='progression' else [args.size]
    boundaries = {'medium':[42.27,-83.76,42.29,-83.73],
                  'ann-arbor':[42.222668,-83.799572,42.3238941,-83.675807]}
    if args.size=='tiled':
        south,west,north,east = boundaries['ann-arbor']
        middle_lat,middle_lon = (south+north)/2,(west+east)/2
        boundaries.update({
            'southwest':[south,west,middle_lat,middle_lon],
            'southeast':[south,middle_lon,middle_lat,east],
            'northwest':[middle_lat,west,north,middle_lon],
            'northeast':[middle_lat,middle_lon,north,east]})
        sizes = ['southwest','southeast','northwest','northeast']
    print('Workers: 1. Maximum active requests: 1. Automatic retries: 0.', flush=True)
    results = []
    collected = {}
    for endpoint in endpoints:
        for method in methods:
            for size in sizes:
                if results:
                    time.sleep(3)
                query = TINY if size=='tiny' else osm_query({'bbox':boundaries[size]}, 'drive')
                results.append(probe(endpoint, method, query, context, size, collected))
                if not results[-1]['ok']:
                    break  # Do not increase load after a failed smaller request.
    report = {'checked_at': datetime.now(timezone.utc).isoformat(), 'workers': 1,
              'max_active_requests': 1, 'automatic_retries': 0,
              'certificate_validation': 'native-system-store' if args.system_trust else 'python-default',
              'results': results}
    if args.size=='tiled' and len(results)==4 and all(row['ok'] for row in results):
        combined = list(collected.values())
        graph,coordinates = build_graph(combined,'drive')
        report['combined'] = {'unique_elements':len(combined),'graph_nodes':len(graph),
                              'directed_edges':sum(len(edges) for edges in graph.values())}
        print('COMBINED '+json.dumps(report['combined']),flush=True)
    filename = 'road-services-single-worker.json' if args.provider == 'primary' else f'road-services-{args.provider}.json'
    if args.system_trust:
        filename = filename.replace('.json', '-system-trust.json')
    if args.size != 'tiny':
        filename = filename.replace('.json', f'-{args.size}.json')
    destination = Path(__file__).resolve().parents[1] / 'data' / 'diagnostics' / filename
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(f'Diagnostic report saved to data/diagnostics/{filename}', flush=True)
