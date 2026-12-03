"""One-worker comparison of alternative providers on two failures and a control.

No API key, no automatic retries, and no local cache reads. Valid data is cached
with its provider-specific key. Stop after the first failure for each provider.
"""
from datetime import datetime, timezone
import json
from pathlib import Path
import ssl
import sys
import time
import urllib.error

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import truststore
from road_cache import TileCache
from providers import build_graph

ROOT=Path(__file__).resolve().parents[1]
ENDPOINTS=[('Dresel North America','https://ovp.dresel.systems/api-na/interpreter'),
           ('Private.coffee','https://overpass.private.coffee/api/interpreter')]


if __name__=='__main__':
    source=json.loads((ROOT/'data'/'diagnostics'/'road-concurrency-five-workers.json').read_text(encoding='utf-8'))
    by_id={row['tile']:row for phase in source['phases'] for row in phase['results']}
    # Two sections still failing in the 30-second serial test; one successful control.
    tiles=[{'id':key,'bbox':by_id[key]['bbox']} for key in ['r05-c01','r02-c06','r01-c06']]
    context=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    report={'checked_at':datetime.now(timezone.utc).isoformat(),'workers':1,
            'query_timeout_seconds':30,'network_timeout_seconds':30,
            'client_cache_reads':False,'automatic_retries':0,'results':[]}
    destination=ROOT/'data'/'diagnostics'/'alternative-road-providers.json'
    for label,endpoint in ENDPOINTS:
        cache=TileCache(ROOT/'data'/'cache'/'road-tiles',endpoint,context=context)
        print('Testing '+label,flush=True)
        for tile in tiles:
            started=time.perf_counter()
            row={'provider':label,'endpoint':endpoint,'tile':tile['id'],'bbox':tile['bbox']}
            try:
                body,hit=cache.get(tile,refresh=True)
                graph,_=build_graph(body['elements'],'drive')
                row.update(ok=True,elements=len(body['elements']),graph_nodes=len(graph),
                           osm_timestamp=body.get('osm3s',{}).get('timestamp_osm_base'))
            except (urllib.error.URLError,OSError,TimeoutError,ValueError) as exc:
                row.update(ok=False,error=f'{type(exc).__name__}: {exc}')
            row['seconds']=round(time.perf_counter()-started,3)
            report['results'].append(row)
            print(json.dumps(row),flush=True)
            destination.write_text(json.dumps(report,indent=2),encoding='utf-8')
            if not row['ok']:
                break
            time.sleep(2)
        time.sleep(2)
    print('Report: data/diagnostics/'+destination.name,flush=True)
