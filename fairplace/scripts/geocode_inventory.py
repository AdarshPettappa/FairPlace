"""Resolve the curated public service addresses using the Census address geocoder.

One request at a time. No Census population API key is needed or read.
The service interpolates addresses along roads; results are not entrance surveys.
"""
from datetime import datetime, timezone
import argparse
import json
from pathlib import Path
import time
import urllib.parse
import urllib.request

PATH = Path(__file__).resolve().parents[1]/'data'/'inventory'/'ann_arbor_services.json'
ENDPOINT = 'https://geocoding.geo.census.gov/geocoder/locations/onelineaddress'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--osm-fallback',action='store_true')
    args = parser.parse_args()
    inventory = json.loads(PATH.read_text(encoding='utf-8'))
    failed = []
    for row in inventory['services']:
        if 'lat' in row and 'lon' in row:
            print(row['id']+': already geocoded',flush=True)
            continue
        query = urllib.parse.urlencode({'address':row['address'],'benchmark':'Public_AR_Current','format':'json'})
        request = urllib.request.Request(ENDPOINT+'?'+query,headers={'User-Agent':'FairPlaceResearch/0.1'})
        try:
            with urllib.request.urlopen(request,timeout=30) as response:
                payload = json.load(response)
            matches = payload['result']['addressMatches']
            if not matches and args.osm_fallback:
                alternate = 'https://nominatim.openstreetmap.org/search'
                parameters = urllib.parse.urlencode({'q':row['address'],'format':'jsonv2','addressdetails':1,'countrycodes':'us','limit':3})
                request = urllib.request.Request(alternate+'?'+parameters,headers={'User-Agent':'FairPlaceResearch/0.1 (local educational facility-location pilot)'})
                with urllib.request.urlopen(request,timeout=30) as response:
                    places = json.load(response)
                places = [p for p in places if p.get('address',{}).get('house_number')==row['address'].split()[0]]
                if len(places)!=1:
                    raise ValueError('OSM fallback did not return exactly one matching street address')
                place = places[0]
                lat,lon = float(place['lat']),float(place['lon'])
                if not (42.1<lat<42.5 and -83.95<lon<-83.5):
                    raise ValueError('OSM address match is outside the expected region')
                row.update(lat=lat,lon=lon,geocoding={'provider':'OpenStreetMap Nominatim',
                    'source_url':f"https://www.openstreetmap.org/{place['osm_type']}/{place['osm_id']}",
                    'matched_address':place['display_name'],'method':'Mapped address lookup; entrance not field verified',
                    'checked_at':datetime.now(timezone.utc).isoformat()})
                temporary = PATH.with_suffix('.tmp')
                temporary.write_text(json.dumps(inventory,indent=2),encoding='utf-8')
                temporary.replace(PATH)
                print(f"{row['id']}: OSM address matched ({lat:.6f}, {lon:.6f})",flush=True)
                time.sleep(1)
                continue
            if len(matches)!=1:
                raise ValueError(f'Expected one address match; received {len(matches)}')
            match = matches[0]
            lat,lon = match['coordinates']['y'],match['coordinates']['x']
            if match['addressComponents']['state']!='MI' or not (42.1<lat<42.5 and -83.95<lon<-83.5):
                raise ValueError('Address match falls outside the expected Ann Arbor region')
            row.update(lat=lat,lon=lon,geocoding={
                'provider':'US Census address geocoder','source_url':ENDPOINT,
                'matched_address':match['matchedAddress'], 'benchmark':'Public_AR_Current',
                'method':'Address-range interpolation; entrance not field verified',
                'checked_at':datetime.now(timezone.utc).isoformat()})
            temporary = PATH.with_suffix('.tmp')
            temporary.write_text(json.dumps(inventory,indent=2),encoding='utf-8')
            temporary.replace(PATH)
            print(f"{row['id']}: matched ({lat:.6f}, {lon:.6f})",flush=True)
        except Exception as exc:
            failed.append(row['id'])
            print(f"{row['id']}: {type(exc).__name__}: {exc}",flush=True)
        time.sleep(1)
    print(f"Resolved {sum('lat' in row for row in inventory['services'])}/{len(inventory['services'])} addresses.",flush=True)
    if failed:
        raise SystemExit(1)


if __name__=='__main__':
    main()
