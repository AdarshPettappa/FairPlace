"""Public-data adapters and an explicitly synthetic offline example.

Road services need no API key; Census population data requires a free key.
Live data never falls back to synthetic data.
"""
import hashlib
import heapq
import json
import math
import os
from pathlib import Path
import random
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from runtime_config import data_directory

CACHE = data_directory() / 'cache'
NOMINATIM = os.environ.get('NOMINATIM_URL', 'https://nominatim.openstreetmap.org/search')
OVERPASS = os.environ.get('OVERPASS_URL', 'https://ovp.dresel.systems/api-na/interpreter')
TIGER = 'https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/tigerWMS_ACS2024/MapServer/8/query'
_search_lock = threading.Lock()
_last_search = 0.0


class DataError(Exception):
    pass


def fetch(url, params=None, post=False, ttl=86400):
    encoded = urllib.parse.urlencode(params or {})
    key = hashlib.sha256((url + encoded).encode()).hexdigest()
    CACHE.mkdir(parents=True, exist_ok=True)
    from cache_limits import trim_cache, write_entry
    trim_cache(CACHE,128_000_000)
    path = CACHE / (key + '.json')
    if path.exists() and time.time() - path.stat().st_mtime < ttl:
        return json.loads(path.read_text(encoding='utf-8'))
    req = urllib.request.Request(
        url if post or not encoded else url + '?' + encoded,
        data=encoded.encode() if post else None,
        headers={'User-Agent': 'FairPlaceResearch/0.1 (local educational facility-location pilot)',
                 'Accept': 'application/json'})
    try:
        import ssl
        import truststore
        with urllib.request.urlopen(req, timeout=110, context=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)) as response:
            if 'missing_key' in response.url:
                raise DataError('Census requires a free API key for live population data. '
                                'Set CENSUS_API_KEY before starting FairPlace, then retry. '
                                'The offline example does not need a key.')
            if int(response.headers.get('Content-Length', '0')) > 100_000_000:
                raise DataError('This area returned too much data. Please select a smaller area.')
            raw = response.read(100_000_001)
            if len(raw) > 100_000_000:
                raise DataError('This area is too large for the local pilot.')
            value = json.loads(raw)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise DataError(f'{urllib.parse.urlparse(url).hostname} is unavailable or returned invalid data. '
                        'Please retry later, or use the offline example.') from exc
    if isinstance(value, dict) and ('error' in value or 'remark' in value):
        raise DataError('The public data service could not complete the request. Try a smaller area or retry later.')
    write_entry(path,json.dumps(value),128_000_000)
    return value


def search(query):
    global _last_search
    # Explicit user submissions only; shared throttle, persistent cache, replaceable provider.
    with _search_lock:
        time.sleep(max(0, 1.1 - (time.monotonic() - _last_search)))
        try:
            rows = fetch(NOMINATIM, {'q': query, 'format': 'jsonv2',
                                    'limit': 5, 'polygon_geojson': 1, 'addressdetails': 1}, ttl=604800)
        finally:
            _last_search = time.monotonic()
    areas = []
    for row in rows:
        geometry = row.get('geojson', {})
        if geometry.get('type') not in ('Polygon', 'MultiPolygon'):
            continue
        south, north, west, east = map(float, row['boundingbox'])
        size = haversine(south, west, north, west) * haversine(south, west, south, east)
        country = row.get('address',{}).get('country_code','').lower()
        area = {'id': str(row['place_id']), 'name': row['display_name'],
                      'lat': float(row['lat']), 'lon': float(row['lon']),
                      'bbox': [south, west, north, east], 'geometry': geometry,
                      'area_km2': round(size), 'supported': 0<size<=2500 and -85<south<north<85 and -180<=west<east<=180,
                      'country_code':country,'country':row.get('address',{}).get('country',''),
                      'population_source':'US Census ACS 2024' if country=='us' else 'WorldPop 2020 population grid',
                      'international':country!='us'}
        if area['supported']:
            if country=='us':
                area.update(road_region='north-america',road_endpoint=OVERPASS)
            else:
                from international import region_for_area
                region,endpoint = region_for_area(area)
                area.update(road_region=region,road_endpoint=endpoint,
                            supported=bool(country and endpoint),international_status='experimental')
                if not area['supported']:
                    area['unsupported_reason']='No single supported road region covers this boundary; choose a smaller city.'
        else:
            area['unsupported_reason']='Choose a smaller city or district, up to 2,500 km², without crossing the date line.'
        areas.append(area)
    return areas


def haversine(lat1, lon1, lat2, lon2):
    r1, r2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((r2-r1)/2)**2 + math.cos(r1)*math.cos(r2)*math.sin(math.radians(lon2-lon1)/2)**2
    return 6371 * 2 * math.asin(min(1, math.sqrt(a)))


def _in_ring(x, y, ring):
    inside = False
    for a, b in zip(ring, ring[1:] + ring[:1]):
        if (a[1] > y) != (b[1] > y) and x < (b[0]-a[0])*(y-a[1])/(b[1]-a[1])+a[0]:
            inside = not inside
    return inside


def inside(lat, lon, geometry):
    polygons = [geometry['coordinates']] if geometry['type'] == 'Polygon' else geometry['coordinates']
    return any(_in_ring(lon, lat, poly[0]) and not any(_in_ring(lon, lat, hole) for hole in poly[1:])
               for poly in polygons)


def example_area():
    return {'id': 'example-ann-arbor', 'name': 'Ann Arbor, Michigan', 'lat': 42.28, 'lon': -83.745,
            'bbox': [42.225, -83.815, 42.33, -83.675], 'area_km2': 135, 'supported': True,
            'geometry': {'type': 'Polygon', 'coordinates': [[[-83.815,42.24],[-83.79,42.225],
                [-83.71,42.23],[-83.675,42.265],[-83.685,42.31],[-83.72,42.33],
                [-83.785,42.322],[-83.815,42.28],[-83.815,42.24]]]}}


def example_dataset(mode, progress):
    rng = random.Random(598)
    area = example_area()
    demand = []
    for i in range(60):
        while True:
            lat, lon = rng.uniform(42.232,42.325), rng.uniform(-83.808,-83.683)
            if inside(lat, lon, area['geometry']):
                break
        demand.append({'id': f'example-{i+1}', 'name': f'Example neighborhood {i+1}',
                       'lat': lat, 'lon': lon, 'population': rng.randint(180,1600),
                       'no_vehicle_share': round(rng.uniform(.03,.35),3)})
    candidates = []
    for i, (name, lat, lon) in enumerate([
        ('Westside community space',42.285,-83.792), ('Northside public space',42.313,-83.744),
        ('Eastside community space',42.281,-83.692), ('Southside public space',42.239,-83.739),
        ('Central neighborhood space',42.276,-83.75), ('Northwest community space',42.309,-83.782),
        ('Southeast neighborhood space',42.25,-83.704), ('Southwest public space',42.25,-83.784),
        ('Northeast community space',42.307,-83.708), ('Western neighborhood space',42.268,-83.803),
        ('Northern public space',42.321,-83.76), ('Eastern public space',42.266,-83.687)]):
        candidates.append({'id': f'candidate-{i}', 'name': name, 'lat':lat, 'lon':lon,
                           'kind':'Illustrative candidate', 'verified':False})
    existing = [{'id':'existing-1','name':'Example existing pickup A','lat':42.281,'lon':-83.747},
                {'id':'existing-2','name':'Example existing pickup B','lat':42.259,'lon':-83.728}]
    progress('routing', 'Calculating illustrative travel estimates')
    speed = 4.8 if mode == 'walk' else 32
    def travel(a,b):
        return round(haversine(a['lat'],a['lon'],b['lat'],b['lon']) * 1.35 / speed * 60 + 2, 4)
    matrix = [[travel(d,c) for c in candidates] for d in demand]
    baseline = [min(travel(d,e) for e in existing) for d in demand]
    return {'area':area, 'demand':demand, 'candidates':candidates, 'existing':existing,
            'matrix':matrix, 'baseline':baseline,
            'sources':[{'name':'Deterministic synthetic example (seed 598)', 'url':None}],
            'warnings':['All example populations, sites, boundary, and travel estimates are synthetic. '
                        'These are not real Ann Arbor site recommendations.',
                        'Example times use straight-line distance × 1.35, assumed speed, and a 2-minute access allowance.'],
            'travel_model':'Synthetic distance estimates', 'source_mode':'example'}


def census_demand(area):
    s,w,n,e = area['bbox']
    points = fetch(TIGER, {'f':'json','where':'1=1', 'geometry':f'{w},{s},{e},{n}',
                          'geometryType':'esriGeometryEnvelope','inSR':4326,
                          'spatialRel':'esriSpatialRelIntersects',
                          'outFields':'GEOID,STATE,COUNTY,TRACT,CENTLAT,CENTLON', 'returnGeometry':'false'})
    if points.get('exceededTransferLimit'):
        raise DataError('Too many census tracts. Select a smaller area.')
    features = [f['attributes'] for f in points.get('features',[])]
    features = [f for f in features if inside(float(f['CENTLAT']),float(f['CENTLON']),area['geometry'])]
    if not features:
        raise DataError('No census-tract representative points fall inside this boundary. Choose a larger area.')
    if len(features) > 180:
        raise DataError('This pilot supports up to 180 census tracts. Choose a smaller area.')
    acs = {}
    for state,county in sorted({(f['STATE'],f['COUNTY']) for f in features}):
        parameters = {
            'get':'NAME,B01003_001E,B08201_001E,B08201_002E',
            'for':'tract:*', 'in':f'state:{state} county:{county}'}
        if os.environ.get('CENSUS_API_KEY'):
            parameters['key'] = os.environ['CENSUS_API_KEY']
        rows = fetch('https://api.census.gov/data/2024/acs/acs5', parameters)
        if not isinstance(rows,list) or not rows:
            raise DataError('Census population estimates were unavailable.')
        for values in rows[1:]:
            row = dict(zip(rows[0],values))
            acs[row['state']+row['county']+row['tract']] = row
    result = []
    for f in features:
        a = acs.get(f['GEOID'])
        if not a or a['B01003_001E'] is None or int(a['B01003_001E']) <= 0:
            continue
        households = max(0,int(a['B08201_001E'] or 0))
        no_vehicle = max(0,int(a['B08201_002E'] or 0))
        result.append({'id':f['GEOID'], 'name':a['NAME'], 'lat':float(f['CENTLAT']),
                       'lon':float(f['CENTLON']), 'population':int(a['B01003_001E']),
                       'no_vehicle_share':no_vehicle/households if households else 0})
    if not result:
        raise DataError('No usable Census population estimates were found for this area.')
    return result


def osm_query(area, mode, buffered=True, query_timeout=30):
    s,w,n,e = area['bbox']
    # Buffered network allows trips outside the selection and includes nearby existing services.
    lat_pad,lon_pad = (.018,.024) if buffered else (0,0)
    box = f'{s-lat_pad},{w-lon_pad},{n+lat_pad},{e+lon_pad}'
    excluded = 'motorway|motorway_link|trunk|trunk_link|construction|proposed|raceway' if mode == 'walk' else 'footway|path|steps|pedestrian|cycleway|bridleway|construction|proposed|raceway'
    query = f'''[out:json][timeout:{query_timeout}];
    (way["highway"]["highway"!~"^({excluded})$"]["area"!="yes"]({box}););out body;>;out skel qt;
    (nwr["amenity"~"^(community_centre|library|townhall|place_of_worship)$"]({box});
     nwr["social_facility"~"^(food_bank|food_pantry|soup_kitchen)$"]({box});
     nwr["amenity"="food_bank"]({box}););out body center;'''
    return query


def osm_data(area, mode, progress=None):
    from road_cache import download_area
    return download_area(area,mode,os.environ.get('OVERPASS_URL') or area.get('road_endpoint') or OVERPASS,CACHE/'road-tiles',progress)


def build_graph(elements, mode):
    coords = {e['id']:(e['lat'],e['lon']) for e in elements if e['type']=='node' and 'lat' in e}
    graph = {}
    speeds = {'motorway':90,'motorway_link':50,'trunk':65,'trunk_link':45,'primary':50,
              'secondary':45,'tertiary':40,'residential':30,'service':15,'living_street':10,'unclassified':30}
    for way in elements:
        tags = way.get('tags',{})
        if way['type'] != 'way' or 'highway' not in tags or 'nodes' not in way:
            continue
        # Golf gameplay paths can be disconnected from public streets. Do not
        # treat their presence as pedestrian access without an explicit tag.
        if mode=='walk' and tags.get('golf')=='cartpath' and tags.get('foot') not in ('yes','designated','permissive'):
            continue
        permission = tags.get('foot' if mode=='walk' else 'motor_vehicle', tags.get('vehicle' if mode=='drive' else 'access',tags.get('access','yes')))
        if permission in ('no','private'):
            continue
        speed = 4.8 if mode=='walk' else speeds.get(tags['highway'],25)
        if mode=='drive':
            try:
                posted = tags.get('maxspeed','').lower()
                speed = float(posted.replace('mph','').strip()) * (1.609344 if 'mph' in posted else 1)
                speed = min(130,max(5,speed))
            except ValueError:
                pass
        oneway = tags.get('oneway','yes' if tags.get('junction')=='roundabout' else 'no') if mode=='drive' else tags.get('oneway:foot','no')
        for u,v in zip(way['nodes'],way['nodes'][1:]):
            if u not in coords or v not in coords:
                continue
            cost = haversine(*coords[u],*coords[v]) / speed * 60
            graph.setdefault(u,[])
            graph.setdefault(v,[])
            if oneway != '-1':
                graph[u].append((v,cost))
            if oneway not in ('yes','1','true'):
                graph[v].append((u,cost))
    if not graph:
        raise DataError('No routable roads were returned for this area.')
    return graph, {k:coords[k] for k in graph}


def shortest_paths(graph, start):
    distances = {start:0.0}
    queue = [(0.0,start)]
    while queue:
        cost,node = heapq.heappop(queue)
        if cost != distances[node]:
            continue
        for neighbor,edge in graph[node]:
            new_cost = cost+edge
            if new_cost < distances.get(neighbor,float('inf')):
                distances[neighbor] = new_cost
                heapq.heappush(queue,(new_cost,neighbor))
    return distances


def live_dataset(area, mode, progress, *, candidate_filter=None, include_existing_matrix=False):
    if not area.get('supported'):
        raise DataError('This area is too large. Choose a city or a county under 2,500 km² (bounding box).')
    from international import is_us
    international = not is_us(area)
    population_asset = None
    if international:
        from international import global_demand
        demand,population_asset = global_demand(area,progress)
    else:
        progress('population','Loading Census population and vehicle-access estimates')
        demand = census_demand(area)
    progress('network','Loading OpenStreetMap roads and potential sites')
    road_data = osm_data(area,mode,progress)
    elements = road_data.get('elements',[])
    candidates,existing,seen = [],[],set()
    for el in elements:
        tags = el.get('tags',{})
        point = el if 'lat' in el else el.get('center',{})
        if 'lat' not in point:
            continue
        food = tags.get('social_facility') in ('food_bank','food_pantry','soup_kitchen') or tags.get('amenity')=='food_bank'
        candidate = tags.get('amenity') in ('community_centre','library','townhall','place_of_worship')
        if not food and not candidate:
            continue
        if tags.get('access') in ('no','private') and not food:
            continue
        if not food and not inside(point['lat'],point['lon'],area['geometry']):
            continue
        name = tags.get('name',tags.get('amenity','Community facility').replace('_',' ').title())
        key = (name.lower(),round(point['lat'],3),round(point['lon'],3))
        if key in seen:
            continue
        seen.add(key)
        item = {'id':f"osm-{el['type']}-{el['id']}", 'name':name, 'lat':point['lat'], 'lon':point['lon'],
                'kind':tags.get('social_facility',tags.get('amenity','Facility')).replace('_',' ').title(),
                'verified':False, 'url':f"https://www.openstreetmap.org/{el['type']}/{el['id']}"}
        if food:
            item.update(service_type='prepared_meals' if tags.get('social_facility')=='soup_kitchen' else 'grocery_pickup',
                        access_group='not_specified')
        (existing if food else candidates).append(item)
    from service_inventory import merge_inventory
    existing,context_services,candidates = merge_inventory(area,existing,candidates)
    # Research callers can screen documented closures before the bounded subset.
    # The website's default candidate policy is unchanged.
    if candidate_filter is not None:
        candidates = [site for site in candidates if candidate_filter(site)]
    if not candidates:
        raise DataError('No potential community sites were mapped in this area. Try a larger nearby area.')
    if not existing:
        raise DataError('No eligible existing grocery-pickup sites were found in the local inventory or OpenStreetMap. '
                        'A before/after comparison requires a documented existing-site inventory; '
                        'upload a source-documented existing-site CSV, choose another area, or use the labeled example.')
    warnings = ['OSM food-assistance listings may be incomplete or stale. All candidate sites need availability verification.',
                'Road sections and prepared area snapshots use a dated local cache, with expiry randomized between 23 and 24 hours for each new entry.',
                ('WorldPop 2020 modelled population counts (~1 km) are clipped by cell-center inclusion and aggregated to at most 180 demand points. Boundary totals are approximate; 2020 estimates are not current population counts.' if international else
                 'Full tract populations are assigned to tract representative points inside the boundary; this is not an exact municipal population estimate.'),
                'Times are static road-network estimates with assumed speeds, no traffic, transit, operating hours, or capacity constraints.']
    if international:
        warnings.extend(['International analysis is experimental; road completeness and food-assistance inventories require local validation.',
                         'Comparable household vehicle-access data is unavailable; vehicle-access comparisons are not reported.'])
    if any(site.get('source_reviewed') and not site.get('uploaded') for site in existing+context_services):
        warnings.extend([
            'The selected Ann Arbor inventory supplements OSM using a public directory reviewed on 2026-12-02. It is not exhaustive or field verified.',
            'This study models grocery pickup. Prepared meals and university-restricted programs are shown for context and excluded from the general-population baseline.',
            'Directory coordinates are geocoded address estimates, not surveyed entrances. Pantry schedules, periodic distributions, visit limits, and capacity are not modeled.'])
    if any(site.get('source_reviewed') and site.get('access_group')=='not_specified' for site in existing):
        warnings.append('Some directory programs do not specify eligibility; public access is assumed for this pilot and must be confirmed.')
    original_count = len(candidates)
    # Keep exact optimization bounded. Deterministic geographic spread, not a claim of all-site optimality.
    candidates.sort(key=lambda c:c['id'])
    if len(candidates)>16:
        spread = [candidates[0]]
        while len(spread)<16:
            spread.append(max((c for c in candidates if c not in spread),
                key=lambda c:min(haversine(c['lat'],c['lon'],s['lat'],s['lon']) for s in spread)))
        candidates = spread
        warnings.append(f'{original_count} mapped candidates were reduced to 16 geographically spread sites. Optimality applies only to this subset.')
    progress('routing','Calculating demand-to-site road-network travel times')
    graph,coords = build_graph(elements,mode)
    reverse = {n:[] for n in graph}
    for u,edges in graph.items():
        for v,cost in edges:
            reverse[v].append((u,cost))
    def snap(point):
        node = min(coords,key=lambda k:(coords[k][0]-point['lat'])**2 + ((coords[k][1]-point['lon'])*math.cos(math.radians(point['lat'])))**2)
        offset = haversine(point['lat'],point['lon'],*coords[node])
        if offset > 2:
            raise DataError('A demand point or site is over 2 km from the routable network. Choose another area; no straight-line fallback is used.')
        return node,offset / 4.8 * 60
    demand_snaps = [snap(d) for d in demand]
    matrix = [[] for _ in demand]
    existing_matrix = [[] for _ in demand]
    baseline = [240.0 for _ in demand]
    # Reverse graph: distances from site equal distances TO site in the original directed graph.
    for idx,site in enumerate(candidates+existing):
        node,offset = snap(site)
        distances = shortest_paths(reverse,node)
        for i,(dnode,doffset) in enumerate(demand_snaps):
            value = min(240,distances.get(dnode,240)+offset+doffset)
            if idx<len(candidates):
                matrix[i].append(value)
            else:
                county = site.get('eligible_county_prefix')
                if county and not str(demand[i]['id']).startswith(county):
                    existing_matrix[i].append(240.0)
                    continue
                existing_matrix[i].append(value)
                baseline[i] = min(baseline[i],value)
    if any(t>=240 for row in matrix for t in row) or any(t>=240 for t in baseline):
        warnings.append('Unreachable routes and routes of 240+ minutes receive a 240-minute optimization penalty. See penalized population in the comparison table.')
    population_sources = ([{'name':population_asset['name'],'url':population_asset['catalog_url']},
                           {'name':'WorldPop population grid asset (CC BY 4.0)','url':population_asset['url']}]
                          if international else [
                            {'name':'2024 ACS 5-year estimates: population and household vehicle access','url':'https://www.census.gov/programs-surveys/acs'},
                            {'name':'2024 TIGERweb census-tract representative points','url':TIGER.rsplit('/',1)[0]}])
    return {**({'existing_matrix':existing_matrix} if include_existing_matrix else {}),
            'area':area,'demand':demand,'candidates':candidates,'existing':existing,
            'context_services':context_services,'baseline_service_type':'grocery_pickup',
            'road_download':road_data.get('download'),
            'matrix':matrix,'baseline':baseline, 'source_mode':'live',
            'population_model':'worldpop-grid' if international else 'census-tracts',
            'population_metadata':population_asset,
            'travel_model':'OSM directed road network; Dijkstra shortest paths',
            'warnings':warnings,'sources':population_sources+[
                {'name':'OpenStreetMap contributors: roads and mapped facilities (ODbL)','url':'https://www.openstreetmap.org/copyright'}]
                + ([{'name':'Food Gatherers directory: selected Ann Arbor existing services; reviewed 2026-12-02',
                     'url':'https://www.foodgatherers.org/find-food-food-list/'}]
                   if any(site.get('source_reviewed') and not site.get('uploaded') for site in existing+context_services) else [])
                + [{'name':site['source_name'],'url':site['source_url']} for site in existing+context_services if site.get('uploaded')]}
