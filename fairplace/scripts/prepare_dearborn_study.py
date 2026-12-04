"""Freeze public inputs once; subsequent experiments use no network or API key."""
import hashlib
import json
from pathlib import Path
import ssl
import sys
from datetime import datetime, timezone
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from local_config import load_local_key
from providers import search, live_dataset, fetch
from service_inventory import nearby_match
import truststore

DIRECTORY = ROOT/'data/studies/dearborn'


def main():
    load_local_key()
    config = json.loads((DIRECTORY/'protocol.json').read_text(encoding='utf-8'))
    area_path = DIRECTORY/'area.json'
    if not area_path.exists():
        area = next(a for a in search('Dearborn, Michigan, USA') if a['supported'] and a['country_code']=='us')
        area_path.write_text(json.dumps(area, indent=2), encoding='utf-8')
    area = json.loads(area_path.read_text(encoding='utf-8'))
    geocoded_path = DIRECTORY/'geocoded_inventory.json'
    records = json.loads(geocoded_path.read_text(encoding='utf-8')) if geocoded_path.exists() else []
    unresolved = []
    for service in config['services']:
        if any(r['id']==service['id'] for r in records):
            continue
        endpoint = 'https://geocoding.geo.census.gov/geocoder/locations/onelineaddress'
        params = urllib.parse.urlencode({'address':service['address'], 'benchmark':'Public_AR_Current', 'format':'json'})
        request = urllib.request.Request(endpoint+'?'+params, headers={'User-Agent':'FairPlaceResearch/0.1'})
        with urllib.request.urlopen(request, timeout=45, context=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)) as response:
            matches = json.load(response)['result']['addressMatches']
        if len(matches)==1 and matches[0]['addressComponents']['state']=='MI':
            match = matches[0]
            lat, lon = match['coordinates']['y'], match['coordinates']['x']
            geocoding = {'provider':'US Census address geocoder', 'source_url':endpoint,
                         'matched_address':match['matchedAddress'], 'benchmark':'Public_AR_Current',
                         'method':'Address-range interpolation; entrance not surveyed'}
        else:
            places = fetch('https://nominatim.openstreetmap.org/search', {'q':service['address'],
                           'format':'jsonv2', 'addressdetails':1, 'countrycodes':'us', 'limit':3})
            places = [p for p in places if p.get('address',{}).get('house_number')==service['address'].split()[0]]
            if len(places)!=1:
                unresolved.append(service['id'])
                print('EXCLUDED unresolved address '+service['id'], flush=True)
                continue
            place = places[0]
            lat, lon = float(place['lat']), float(place['lon'])
            geocoding = {'provider':'OpenStreetMap Nominatim', 'source_url':f"https://www.openstreetmap.org/{place['osm_type']}/{place['osm_id']}",
                         'matched_address':place['display_name'], 'method':'Mapped address; entrance not surveyed'}
        if not (42.2<lat<42.4 and -83.4<lon<-83.1):
            raise ValueError('Geocoding outside expected Dearborn region')
        records.append({**service, 'lat':lat, 'lon':lon, 'service_type':'grocery_pickup',
            'access_group':'not_specified', 'baseline_eligible':True, 'verified':False,
            'source_reviewed':True, 'source_name':'Dearborn study source inventory',
            'url':service['source_url'], 'source_checked_on':config['chosen_on'],
            'kind':'Food pantry / distribution',
            'verification_status':'Public source documented; eligibility assumed; operator not contacted',
            'baseline_note':'Study scenario assumes availability; schedules and capacity not modeled.',
            'geocoding':geocoding})
        geocoded_path.write_text(json.dumps(records, indent=2), encoding='utf-8')
        print('GEOCODED '+service['id'], flush=True)
    s,w,n,e = area['bbox']
    area['uploaded_inventory'] = [r for r in records if s-.018<=r['lat']<=n+.018 and w-.024<=r['lon']<=e+.024]
    excluded = [r['id'] for r in records if r not in area['uploaded_inventory']]
    for mode in config['modes']:
        destination = DIRECTORY/(mode+'-snapshot.json')
        if destination.exists():
            print('FROZEN SNAPSHOT EXISTS '+mode+'; remove explicitly to refresh', flush=True)
            continue
        def screen(site):
            return not any(name.lower() in site['name'].lower() for name in config['exclude_candidate_names'])
        data = live_dataset(area, mode, lambda stage,message: print(mode+': '+message, flush=True),
                            candidate_filter=screen, include_existing_matrix=True)
        # Classification is by identity/proximity, never by an unverified name alone.
        for site in data['existing']:
            known = next((r for r in records if nearby_match(site,r)), None)
            site['study_uncertain'] = known['uncertain'] if known else True
        data['sources'] = [source for source in data['sources'] if 'Food Gatherers' not in source['name']]
        data['sources'].extend({'name':r['name'], 'url':r['source_url']} for r in area['uploaded_inventory'])
        data['warnings'] = [message for message in data['warnings'] if 'Ann Arbor inventory' not in message
                            and 'Washtenaw' not in message and 'university-restricted' not in message]
        data['warnings'].extend(config['limitations'])
        for name in ('providers.py', 'optimizer.py', 'service_inventory.py', 'road_cache.py'):
            data.setdefault('code_sha256', {})[name] = hashlib.sha256((ROOT/name).read_bytes()).hexdigest()
        data['study'] = {'protocol_sha256':hashlib.sha256((DIRECTORY/'protocol.json').read_bytes()).hexdigest(),
                         'frozen_at':datetime.now(timezone.utc).isoformat(), 'mode':mode,
                         'unresolved_inventory_ids':unresolved,
                         'outside_inventory_ids':excluded, 'network_refresh_policy':'Explicit refresh only; frozen research snapshot is not website cache.'}
        destination.write_text(json.dumps(data, indent=2), encoding='utf-8')
        print(f"FROZEN {mode}: {len(data['demand'])} tracts, {len(data['existing'])} existing, {len(data['candidates'])} candidates", flush=True)


if __name__=='__main__':
    main()
