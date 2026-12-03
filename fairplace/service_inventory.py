"""Source-documented existing services, including aliases and eligibility.

The current placement study models grocery pickup. Prepared meals and programs
restricted to university members are retained for context, not credited to every
resident. County-specific programs are masked by tract ID during routing.
"""
import json
from pathlib import Path
import re
import csv
import io
import hashlib
import math
from urllib.parse import urlparse

from providers import haversine

INVENTORY = Path(__file__).parent/'data'/'inventory'/'ann_arbor_services.json'


def normalize_name(name):
    name = re.sub(r'\bst\.?\s','saint ',name.lower())
    return re.sub(r'[^a-z0-9]','',name)


def nearby_match(site, record):
    distance = haversine(site['lat'],site['lon'],record['lat'],record['lon'])
    if distance<=.04:
        return True
    if distance>.3:
        return False
    name = normalize_name(site['name'])
    aliases = [normalize_name(a) for a in [record['name']]+record.get('aliases',[])]
    return any(len(alias)>=12 and (alias in name or name in alias) for alias in aliases if len(name)>=12)


def source_inventory(area=None):
    document = json.loads(INVENTORY.read_text(encoding='utf-8'))
    records = []
    for source in document['services']:
        if 'lat' not in source or 'lon' not in source:
            continue
        if area:
            south,west,north,east = area['bbox']
            if not (south-.018<=source['lat']<=north+.018 and west-.024<=source['lon']<=east+.024):
                continue
        row = dict(source)
        row.update(source_name=document['source_name'],source_url=document['source_url'],
                   url=document['source_url'],source_checked_on=document['checked_on'],
                   verification_status='Directory documented; operator not contacted; entrance not field verified',
                   source_reviewed=True,verified=False)
        row['baseline_eligible'] = row['service_type']=='grocery_pickup' and row['access_group']!='university_members'
        if row['service_type']=='prepared_meals':
            row['baseline_note'] = 'Context only: prepared meals are not equivalent to grocery pickup.'
        elif row['access_group']=='university_members':
            row['baseline_note'] = 'Context only: university eligibility cannot be inferred for all Census residents.'
        elif row['access_group']=='county_residents':
            row['eligible_county_prefix'] = '26161'
            row['baseline_note'] = 'Grocery baseline for Washtenaw County tract residents only.'
        elif row['access_group']=='not_specified':
            row['baseline_note'] = 'Grocery baseline with assumed public eligibility; operator confirmation needed.'
        else:
            row['baseline_note'] = 'Included in the grocery-pickup baseline; schedules and capacity are not modeled.'
        row['kind'] = 'Prepared meals' if row['service_type']=='prepared_meals' else 'Food pantry / distribution'
        records.append(row)
    if area:
        for row in area.get('uploaded_inventory',[]):
            if not any(nearby_match(row,known) for known in records):
                records.append(dict(row))
    return records


def parse_inventory_csv(text, area):
    """Validate source-documented uploads; never infer a service from a venue name."""
    if not isinstance(text,str) or not text.strip() or len(text.encode('utf-8'))>50000:
        raise ValueError('Upload a UTF-8 CSV under 50 KB with name, latitude, longitude, and source_url columns.')
    reader = csv.DictReader(io.StringIO(text.lstrip('\ufeff')))
    if not {'name','latitude','longitude','source_url'}.issubset(reader.fieldnames or []):
        raise ValueError('CSV columns must include name, latitude, longitude, and source_url.')
    result = []
    for number,row in enumerate(reader,2):
        if len(result)>=50:
            raise ValueError('The pilot supports up to 50 existing sites per upload.')
        name = (row.get('name') or '').strip()
        url = (row.get('source_url') or '').strip()
        try:
            lat,lon = float(row['latitude']),float(row['longitude'])
        except (ValueError,TypeError):
            raise ValueError(f'CSV row {number}: latitude and longitude must be numeric.')
        if not name or len(name)>160 or len(url)>512 or urlparse(url).scheme not in ('https','http') or not urlparse(url).netloc:
            raise ValueError(f'CSV row {number}: provide a name and a public HTTP(S) source link.')
        s,w,n,e = area['bbox']
        if not (math.isfinite(lat) and math.isfinite(lon) and -90<=lat<=90 and -180<=lon<=180
                and s-.018<=lat<=n+.018 and w-.024<=lon<=e+.024):
            raise ValueError(f'CSV row {number}: the site must be inside or immediately near the selected area.')
        service = (row.get('service_type') or 'grocery_pickup').strip()
        access = (row.get('access_group') or 'general_public').strip()
        if service not in ('grocery_pickup','prepared_meals') or access not in ('general_public','restricted'):
            raise ValueError(f'CSV row {number}: use grocery_pickup/prepared_meals and general_public/restricted.')
        eligible = service=='grocery_pickup' and access=='general_public'
        identity = hashlib.sha256(f'{name}|{lat}|{lon}|{url}'.encode()).hexdigest()[:16]
        site = {'id':'uploaded-'+identity,'name':name,'lat':lat,'lon':lon,'service_type':service,
                'access_group':access,'baseline_eligible':eligible,'uploaded':True,'verified':False,
                'source_reviewed':False,'source_name':'User-supplied service inventory','source_url':url,'url':url,
                'kind':'Food pantry / distribution' if service=='grocery_pickup' else 'Prepared meals',
                'verification_status':'User supplied; operator not contacted; not field verified',
                'baseline_note':'Uploaded grocery baseline; confirm service and eligibility.' if eligible else 'Context only: meals or restricted eligibility.'}
        if not any(nearby_match(site,known) for known in result):
            result.append(site)
    if not result:
        raise ValueError('The CSV contains no existing sites.')
    return result


def merge_inventory(area, osm_services, candidates):
    records = source_inventory(area)
    for site in osm_services:
        if any(nearby_match(site,known) for known in records):
            continue
        row = dict(site)
        row.setdefault('service_type','grocery_pickup')
        row.setdefault('access_group','not_specified')
        row.setdefault('baseline_eligible',row['service_type']=='grocery_pickup')
        row.setdefault('baseline_note','OSM listing: service and eligibility need confirmation.'
                       if row['baseline_eligible'] else 'Context only: prepared-meal service.')
        row.setdefault('source_name','OpenStreetMap contributors')
        row.setdefault('source_url',row.get('url','https://www.openstreetmap.org/copyright'))
        records.append(row)
    # Do not suggest an already listed service venue as a new location under a building alias.
    candidates = [site for site in candidates if not any(nearby_match(site,known) for known in records)]
    baseline = [row for row in records if row['baseline_eligible']]
    context = [row for row in records if not row['baseline_eligible']]
    return baseline,context,candidates
