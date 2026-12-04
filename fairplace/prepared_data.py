"""Persistent prepared demand/site travel matrices, independent of site budget.

Snapshots expire after 23-24 hours and invalidate on area, mode, inventory, or
routing-source changes. No API credentials are part of a cache key or payload.
"""
import hashlib
import json
from pathlib import Path
import time
from cache_limits import PREPARED_CACHE_BYTES, mark_used, trim_cache, write_entry, expiry_for, entry_is_fresh
from runtime_config import data_directory

ROOT = Path(__file__).parent
DIRECTORY = data_directory()/'cache'/'prepared'
TTL = 86400
MAX_BYTES = PREPARED_CACHE_BYTES


def cache_key(area, mode):
    sources = hashlib.sha256()
    for name in ('providers.py','road_cache.py','international.py','service_inventory.py','data/inventory/ann_arbor_services.json'):
        sources.update((ROOT/name).read_bytes())
    scope = {k:v for k,v in area.items() if k!='token'}
    return hashlib.sha256(json.dumps({'area':scope,'mode':mode,'sources':sources.hexdigest(),
                                     'schema':1},sort_keys=True).encode()).hexdigest()


def read_prepared(area,mode,directory=None):
    key = cache_key(area,mode)
    directory = Path(directory or DIRECTORY)
    trim_cache(directory, MAX_BYTES)
    path = directory/(key+'.json')
    try:
        stored = json.loads(path.read_text(encoding='utf-8'))
        if not entry_is_fresh(stored,'created_at',TTL,time.time()) or stored['key']!=key:
            return None
        data = stored['data']
        if hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()!=stored['sha256']:
            return None
        mark_used(path)
        return data,stored['created_at']
    except (OSError,ValueError,KeyError,TypeError):
        return None


def save_prepared(area,mode,data,directory=None):
    key = cache_key(area,mode)
    directory = Path(directory or DIRECTORY)
    directory.mkdir(parents=True,exist_ok=True)
    stored = {'key':key,'created_at':time.time(),'data':data,
              'sha256':hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()}
    stored['expires_at'] = expiry_for(stored['created_at'], TTL)
    path = directory/(key+'.json')
    write_entry(path, json.dumps(stored,separators=(',',':')), MAX_BYTES)
    return stored['created_at']


def prepare(area,mode,progress):
    from providers import live_dataset
    started = time.perf_counter()
    saved = read_prepared(area,mode)
    if saved:
        data,created_at = saved
        progress('routing','Using prepared population, sites, and travel times; no road download or route rebuilding needed.')
        data['preparation'] = {'cache_hit':True,'snapshot_created_at':created_at,
                               'seconds':round(time.perf_counter()-started,3)}
        # Keep original download provenance separate from work done in this run.
        previous = data.get('road_download') or {}
        data['preparation']['source_road_download'] = previous
        data['road_download'] = {**previous,'network_requests':0,'tiles_downloaded':0,
                                 'tiles_cached':previous.get('tiles_total',0),
                                 'from_prepared_dataset':True,'seconds':data['preparation']['seconds']}
        return data
    data = live_dataset(area,mode,progress)
    created_at = save_prepared(area,mode,data)
    data['preparation'] = {'cache_hit':False,'snapshot_created_at':created_at,
                           'seconds':round(time.perf_counter()-started,3)}
    return data
