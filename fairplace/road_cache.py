"""Resumable, verified JSON cache for small Overpass downloads.

Used by the website and standalone download diagnostics.
"""
import hashlib
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
import json
import math
import re
from pathlib import Path
import time
import threading
import urllib.parse
import urllib.request

from providers import osm_query, DataError
from cache_limits import ROAD_CACHE_BYTES, mark_used, trim_cache, write_entry, expiry_for, entry_is_fresh

QUERY_TIMEOUT_SECONDS = 30
NETWORK_TIMEOUT_SECONDS = 30
ROAD_WORKERS = 4
_road_slots = threading.BoundedSemaphore(ROAD_WORKERS)


def tiles_for_bbox(bbox, max_lat_span=.02, max_lon_span=.025):
    """Partition an already-buffered bounding box without adding per-tile buffers."""
    south,west,north,east = bbox
    rows = math.ceil((north-south)/max_lat_span)
    columns = math.ceil((east-west)/max_lon_span)
    return [{'id':f'r{r+1:02d}-c{c+1:02d}', 'bbox':[
        round(south+(north-south)*r/rows,8), round(west+(east-west)*c/columns,8),
        round(south+(north-south)*(r+1)/rows,8), round(west+(east-west)*(c+1)/columns,8)]}
        for r in range(rows) for c in range(columns)]


def valid_payload(body):
    return (isinstance(body,dict) and isinstance(body.get('elements'),list)
            and not body.get('remark') and not body.get('error')
            and all(isinstance(e,dict) and e.get('type') in ('node','way','relation')
                    and isinstance(e.get('id'),int) for e in body['elements']))


def area_tiles(bbox):
    """The tested 13-section layout; subdivide oversized sections for larger areas."""
    south, west, north, east = bbox
    tiles = []
    done = 0
    for r, columns in enumerate((4, 4, 5)):
        bottom = round(south+(north-south)*done/13, 8)
        done += columns
        top = round(south+(north-south)*done/13, 8)
        for c in range(columns):
            section = [bottom, round(west+(east-west)*c/columns, 8),
                       top, round(west+(east-west)*(c+1)/columns, 8)]
            parts = tiles_for_bbox(section, max_lat_span=.06, max_lon_span=.06)
            for part in parts:
                part['id'] = f'r{r+1:02d}-c{c+1:02d}-'+part['id']
                tiles.append(part)
    return tiles


class TileCache:
    def __init__(self, directory, endpoint, context=None, transport=None, ttl=86400, mode='drive', max_bytes=ROAD_CACHE_BYTES):
        self.directory = Path(directory)
        self.endpoint = endpoint
        self.context = context
        self.transport = transport or self._download
        self.ttl = ttl
        self.max_bytes = max_bytes
        trim_cache(self.directory, self.max_bytes)
        self.network_requests = 0
        self.cache_hits = 0
        self.mode = mode
        self.last_response = {}

    def _download(self, query):
        encoded = urllib.parse.urlencode({'data':query})
        request = urllib.request.Request(self.endpoint+'?'+encoded,headers={
            'User-Agent':'FairPlaceResearch/0.1 (local educational facility-location pilot)',
            'Accept':'application/json'})
        with _road_slots, urllib.request.urlopen(request,timeout=NETWORK_TIMEOUT_SECONDS,context=self.context) as response:
            raw = response.read(10_000_001)
            self.last_response = {'http_status':response.status,
                                  'content_type':response.headers.get('Content-Type'),
                                  'content_encoding':response.headers.get('Content-Encoding'),
                                  'retry_after':response.headers.get('Retry-After'),
                                  'body_bytes':len(raw)}
            if len(raw)>10_000_000:
                raise ValueError('Tile exceeds the 10 MB response limit.')
            try:
                return json.loads(raw)
            except (ValueError,UnicodeError):
                excerpt = raw[:1500].decode('utf-8',errors='replace')
                self.last_response['body_excerpt'] = re.sub(r'\b(?:\d{1,3}\.){3}\d{1,3}\b','[address redacted]',excerpt)
                raise

    def get(self, tile, allow_network=True, refresh=False):
        query = osm_query({'bbox':tile['bbox']}, self.mode, buffered=False, query_timeout=QUERY_TIMEOUT_SECONDS)
        # Execution budgets do not change complete response contents. Preserve the
        # original cache keys so increasing timeouts does not discard saved roads.
        canonical_query = re.sub(r'\[timeout:\d+\]','[timeout:15]',query)
        fingerprint = hashlib.sha256((self.endpoint+'\n'+canonical_query).encode()).hexdigest()
        path = self.directory/(fingerprint+'.json')
        if path.exists() and not refresh:
            try:
                stored = json.loads(path.read_text(encoding='utf-8'))
                body = stored['payload']
                if (entry_is_fresh(stored,'fetched_at',self.ttl,time.time()) and valid_payload(body)
                    and stored['fingerprint']==fingerprint
                    and hashlib.sha256(json.dumps(body,sort_keys=True).encode()).hexdigest()==stored['sha256']):
                    self.cache_hits += 1
                    mark_used(path)
                    return body,True
            except (OSError,ValueError,KeyError,TypeError):
                pass  # Invalid or stale cache entries are not treated as successful data.
        if not allow_network:
            raise FileNotFoundError(f"No valid cached response for {tile['id']}")
        self.network_requests += 1
        body = self.transport(query)
        if not valid_payload(body):
            raise ValueError('The road provider returned an invalid or incomplete tile; it was not cached.')
        self.directory.mkdir(parents=True,exist_ok=True)
        stored = {'fingerprint':fingerprint,'fetched_at':time.time(),'endpoint':self.endpoint,
                  'bbox':tile['bbox'],'sha256':hashlib.sha256(json.dumps(body,sort_keys=True).encode()).hexdigest(),
                  'payload':body}
        stored['expires_at'] = expiry_for(stored['fetched_at'], self.ttl)
        write_entry(path, json.dumps(stored,separators=(',',':')), self.max_bytes)
        return body,False


def merge_elements(destination, elements):
    for element in elements:
        identity = (element['type'],element['id'])
        previous = destination.get(identity,{})
        destination[identity] = {**previous,**element}


def load_tiles(cache, tiles, progress=None, max_seconds=300, pause=1.5, workers=1):
    """Read cached tiles first, then fill gaps with at most four workers."""
    if not 1 <= workers <= ROAD_WORKERS:
        raise ValueError('Road downloads support 1 to 4 workers.')
    progress = progress or (lambda stage,message:None)
    started = time.monotonic()
    merged = {}
    missing = []
    cached_count = 0
    for tile in tiles:
        try:
            body,_ = cache.get(tile,allow_network=False)
        except FileNotFoundError:
            missing.append(tile)
            continue
        merge_elements(merged,body['elements'])
        cached_count += 1
    progress('network',f'Using {cached_count} of {len(tiles)} road sections from cache; downloading missing sections with {workers} worker(s).')
    downloaded = 0
    failed = 0
    consecutive_failures = 0
    stop_reason = None
    if workers > 1 and missing:
        def download(tile):
            # Each worker owns its response metadata and counters. Cache writes
            # go to different section keys; only the coordinator merges roads.
            custom = None if getattr(cache.transport, '__self__', None) is cache else cache.transport
            child = TileCache(cache.directory, cache.endpoint, context=cache.context,
                              transport=custom, ttl=cache.ttl, mode=cache.mode, max_bytes=cache.max_bytes)
            try:
                return child.get(tile)[0]
            finally:
                with counter_lock:
                    cache.network_requests += child.network_requests
                    cache.cache_hits += child.cache_hits
        counter_lock = threading.Lock()
        remaining = iter(missing)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            pending = {}
            def fill():
                while len(pending) < workers:
                    tile = next(remaining, None)
                    if tile is None:
                        break
                    pending[pool.submit(download, tile)] = tile
            fill()
            while pending:
                completed, _ = wait(pending, return_when=FIRST_COMPLETED)
                for future in completed:
                    tile = pending.pop(future)
                    try:
                        body = future.result()
                        merge_elements(merged, body['elements'])
                        downloaded += 1
                        consecutive_failures = 0
                    except (urllib.error.URLError,OSError,TimeoutError,ValueError):
                        failed += 1
                        consecutive_failures += 1
                    progress('network', f'Road data: {cached_count+downloaded}/{len(tiles)} sections ready '
                             f'({cached_count} cached, {downloaded} downloaded; {failed} failed).')
                if stop_reason is None:
                    if time.monotonic()-started >= max_seconds:
                        stop_reason = 'The five-minute download limit was reached.'
                    elif consecutive_failures >= 3:
                        stop_reason = 'The road service failed three consecutive requests.'
                if stop_reason is None:
                    fill()
    for index,tile in enumerate(missing if workers == 1 else []):
        if time.monotonic()-started>=max_seconds:
            stop_reason = 'The five-minute download limit was reached.'
            break
        if index:
            time.sleep(pause)
        progress('network',f'Road data: {cached_count+downloaded}/{len(tiles)} sections ready '
                 f'({cached_count} cached, {downloaded} downloaded). Loading section {tile["id"]}.')
        try:
            body,_ = cache.get(tile)
            merge_elements(merged,body['elements'])
            downloaded += 1
            consecutive_failures = 0
        except (urllib.error.URLError,OSError,TimeoutError,ValueError):
            failed += 1
            consecutive_failures += 1
            progress('network',f'Road service did not return section {tile["id"]}. '
                     f'{cached_count+downloaded}/{len(tiles)} sections are saved; continuing with the next section.')
            if consecutive_failures>=3:
                stop_reason = 'The road service failed three consecutive requests.'
                break
    ready = cached_count+downloaded
    if ready != len(tiles):
        raise DataError(f'Road coverage is incomplete: {ready}/{len(tiles)} sections are cached. '
                        f'{stop_reason or str(failed)+" sections failed to download."} '
                        'Retry this area to resume from saved sections. Recommendations require complete road coverage.')
    return {'elements':list(merged.values()),'download':{
        'complete':True,'tiles_total':len(tiles),'tiles_cached':cached_count,
        'tiles_downloaded':downloaded,'network_requests':cache.network_requests,
        'workers':workers,'seconds':round(time.monotonic()-started,3)}}


def download_area(area, mode, endpoint, directory, progress=None):
    import ssl
    try:
        import truststore
    except ImportError as exc:
        raise DataError('Install the project requirements to enable native certificate validation for live road downloads.') from exc
    context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    south,west,north,east = area['bbox']
    tiles = area_tiles([south-.018,west-.024,north+.018,east+.024])
    latitude,longitude = (south+north)/2,(west+east)/2
    tiles.sort(key=lambda t:abs((t['bbox'][0]+t['bbox'][2])/2-latitude)
               +abs((t['bbox'][1]+t['bbox'][3])/2-longitude))
    cache = TileCache(directory,endpoint,context=context,mode=mode)
    result = load_tiles(cache,tiles,progress,workers=ROAD_WORKERS)
    result['download']['provider'] = endpoint
    return result
