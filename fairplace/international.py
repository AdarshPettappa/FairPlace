"""International coverage and a dated WorldPop population-count adapter.

Raster inputs are read only from catalogued WorldPop assets. Population is never
fabricated when a country, grid, road region, or usable cells are unavailable.
"""
import hashlib
import json
import math
from pathlib import Path
import ssl
import sys
import time
import urllib.parse
import urllib.request
import uuid

from cache_limits import expiry_for, entry_is_fresh, mark_used, trim_cache
from runtime_config import data_directory

ROOT = Path(__file__).parent
LOCAL_DEPS = ROOT/'.deps'
if LOCAL_DEPS.exists():
    sys.path.insert(0,str(LOCAL_DEPS))

CATALOG = 'https://api.stac.worldpop.org'
REGION_INDEX = 'https://download.geofabrik.de/index-v1.json'
POPULATION_YEAR = 2020
RASTER_LIMIT = 128_000_000
RASTER_CACHE_LIMIT = 256_000_000
REGIONS = {'europe':'api','north-america':'api-na','central-america':'api-ca',
           'south-america':'api-sa','asia':'api-as','africa':'api-af','australia-oceania':'api-oc'}


def file_digest(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        while chunk := stream.read(1024*1024):
            digest.update(chunk)
    return digest.hexdigest()


def is_us(area):
    # Older signed US areas and local fixtures predate country metadata.
    return area.get('country_code','us').lower() == 'us'


def region_for_area(area, features=None):
    from providers import fetch, inside
    if features is None:
        features = fetch(REGION_INDEX,ttl=604800)['features']
    s,w,n,e = area['bbox']
    points = [(area['lat'],area['lon']), (s,w),(s,e),(n,w),(n,e)]
    for region, endpoint in REGIONS.items():
        feature = next((f for f in features if f['properties']['id']==region),None)
        if feature and all(inside(lat,lon,feature['geometry']) for lat,lon in points):
            return region, 'https://ovp.dresel.systems/'+endpoint+'/interpreter'
    return None, None


def population_asset(country_code):
    from providers import fetch, DataError
    try:
        import pycountry
        country = pycountry.countries.get(alpha_2=country_code.upper())
    except ImportError as exc:
        raise DataError('Install the international dependencies from requirements.txt.') from exc
    if country is None:
        raise DataError('This area has no recognized country code. Choose a city within one country.')
    data = fetch(CATALOG+'/search', {'collections':country.alpha_3,'limit':10,
        'query':json.dumps({'year':{'eq':POPULATION_YEAR},'project':{'eq':'Population'}})}, ttl=86400)
    choices = [item for item in data.get('features',[]) if
               item.get('properties',{}).get('year')==POPULATION_YEAR and
               item.get('properties',{}).get('project')=='Population' and
               '_CN_1km_R2025A_UA_v1' in item['id']]
    if len(choices)!=1:
        raise DataError(f'No supported WorldPop {POPULATION_YEAR} population-count grid is available for this country.')
    item = choices[0]
    url = item.get('assets',{}).get('data',{}).get('href','')
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme!='https' or parsed.hostname!='data.worldpop.org' or not parsed.path.endswith('.tif'):
        raise DataError('The population catalog returned an unsupported asset URL.')
    return {'id':item['id'],'url':url,'year':POPULATION_YEAR,'country':country.alpha_3,
            'name':f'WorldPop {POPULATION_YEAR}, R2025A v1, constrained UN-adjusted population counts (~1 km)',
            'license':'CC BY 4.0','catalog_url':CATALOG+'/collections/'+country.alpha_3}


def raster_file(asset, directory=None):
    from providers import DataError
    import truststore
    directory = Path(directory or data_directory()/'cache'/'population-rasters')
    directory.mkdir(parents=True,exist_ok=True)
    fingerprint = hashlib.sha256(asset['url'].encode()).hexdigest()
    path = directory/(fingerprint+'.tif')
    meta = path.with_suffix('.json')
    trim_cache(directory, RASTER_CACHE_LIMIT, patterns=('*.tif','*.json'))
    try:
        stored = json.loads(meta.read_text())
        if (entry_is_fresh(stored,'created_at',86400,time.time())
            and stored['url']==asset['url'] and path.stat().st_size==stored['bytes']
            and file_digest(path)==stored.get('sha256')):
            mark_used(path); mark_used(meta)
            asset['sha256'] = stored['sha256']
            return path
    except (OSError,ValueError,KeyError,TypeError):
        pass
    temporary = directory/(fingerprint+'.'+uuid.uuid4().hex+'.tmp')
    request = urllib.request.Request(asset['url'],headers={'User-Agent':'FairPlaceResearch/0.1'})
    try:
        total = 0
        with urllib.request.urlopen(request,context=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT),timeout=30) as response, temporary.open('wb') as out:
            if int(response.headers.get('Content-Length','0')) > RASTER_LIMIT:
                raise DataError('This country population file exceeds the 128 MB pilot download limit.')
            while chunk := response.read(1024*1024):
                total += len(chunk)
                if total > RASTER_LIMIT:
                    raise DataError('The country population file exceeds the 128 MB pilot download limit.')
                out.write(chunk)
        temporary.replace(path)
        created = time.time()
        asset['sha256'] = file_digest(path)
        meta.write_text(json.dumps({'url':asset['url'],'bytes':total,'created_at':created,'sha256':asset['sha256'],
                                   'expires_at':expiry_for(created,86400)}))
        trim_cache(directory, RASTER_CACHE_LIMIT, patterns=('*.tif','*.json'))
        return path
    except (OSError,ValueError) as exc:
        raise DataError('The WorldPop population grid could not be downloaded. Retry later.') from exc
    finally:
        temporary.unlink(missing_ok=True)


def population_cells(path, area):
    """Read intersecting GeoTIFF tiles only; require geographic population counts."""
    from providers import inside, DataError
    try:
        import numpy as np
        import tifffile
    except ImportError as exc:
        raise DataError('Install the international TIFF dependencies from requirements.txt.') from exc
    cells = []
    with tifffile.TiffFile(path) as tif:
        page = tif.pages[0]
        tags = page.geotiff_tags or {}
        if (int(tags.get('GeographicTypeGeoKey',0))!=4326 or
            int(tags.get('GTRasterTypeGeoKey',0))!=1 or not page.is_tiled or
            'ModelTransformation' in tags or page.samplesperpixel!=1):
            raise DataError('Unsupported population raster geometry; no approximate reprojection is used.')
        scale = tags.get('ModelPixelScale')
        tie = tags.get('ModelTiepoint')
        if not scale or not tie or scale[0]<=0 or scale[1]<=0:
            raise DataError('Population raster georeferencing is missing.')
        dx,dy = scale[:2]
        west = tie[3]-tie[0]*dx
        north = tie[4]+tie[1]*dy
        s,w,n,e = area['bbox']
        row0 = max(0,math.floor((north-n)/dy)); row1 = min(page.imagelength,math.ceil((north-s)/dy))
        col0 = max(0,math.floor((w-west)/dx)); col1 = min(page.imagewidth,math.ceil((e-west)/dx))
        if row1<=row0 or col1<=col0:
            raise DataError('The population raster does not cover the selected boundary.')
        columns = math.ceil(page.imagewidth/page.tilewidth)
        nodata_tag = page.tags.get('GDAL_NODATA')
        nodata = float(nodata_tag.value) if nodata_tag else None
        with Path(path).open('rb') as stream:
            for tr in range(row0//page.tilelength,math.ceil(row1/page.tilelength)):
                for tc in range(col0//page.tilewidth,math.ceil(col1/page.tilewidth)):
                    index = tr*columns+tc
                    stream.seek(page.dataoffsets[index])
                    segment,_,_ = page.decode(stream.read(page.databytecounts[index]),index)
                    if segment is None:
                        continue
                    grid = segment.reshape(page.tilelength,page.tilewidth)
                    for rr in range(max(row0,tr*page.tilelength),min(row1,(tr+1)*page.tilelength)):
                        for cc in range(max(col0,tc*page.tilewidth),min(col1,(tc+1)*page.tilewidth)):
                            value = float(grid[rr-tr*page.tilelength,cc-tc*page.tilewidth])
                            lat,lon = north-(rr+.5)*dy, west+(cc+.5)*dx
                            if np.isfinite(value) and value>0 and value!=nodata and inside(lat,lon,area['geometry']):
                                cells.append((rr,cc,lat,lon,value))
    if not cells:
        raise DataError('No populated WorldPop cell centers fall inside this boundary. Choose a larger area.')
    return cells


def aggregate_cells(cells, maximum=180):
    """Combine neighboring cells, preserving total mass and a populated location."""
    from collections import defaultdict
    block = 1
    while True:
        groups = defaultdict(list)
        for cell in cells:
            groups[(cell[0]//block,cell[1]//block)].append(cell)
        if len(groups)<=maximum:
            break
        block += 1
    demand = []
    for key,group in sorted(groups.items()):
        population = sum(c[4] for c in group)
        lat = sum(c[2]*c[4] for c in group)/population
        lon = sum(c[3]*c[4] for c in group)/population
        # Keep the representative on an actual populated cell inside the polygon.
        point = min(group,key=lambda c:(c[2]-lat)**2+(c[3]-lon)**2)
        demand.append({'id':f'worldpop-{key[0]}-{key[1]}','name':f'Population grid group {len(demand)+1}',
                       'lat':point[2],'lon':point[3],'population':population,'no_vehicle_share':None})
    return demand


def global_demand(area, progress=None):
    from providers import DataError
    progress = progress or (lambda *_:None)
    progress('population',f'Finding WorldPop {POPULATION_YEAR} population grid')
    asset = population_asset(area['country_code'])
    progress('population','Loading the country population grid; first use may require a download')
    try:
        cells = population_cells(raster_file(asset),area)
    except DataError:
        raise
    except Exception as exc:
        raise DataError('The population grid could not be read; no synthetic fallback is used.') from exc
    return aggregate_cells(cells),asset
