import json
import math
import os
from pathlib import Path
import sys
import tempfile
import io
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import app, signer
from international import aggregate_cells, population_cells, population_asset, region_for_area, raster_file
from optimizer import metrics
from providers import search, live_dataset, DataError
from service_inventory import parse_inventory_csv, source_inventory
from prepared_data import cache_key


def rectangle(s,w,n,e):
    return {'type':'Polygon','coordinates':[[[w,s],[e,s],[e,n],[w,n],[w,s]]]}


AREA = {'id':'oxford-fixture','name':'Oxford, United Kingdom','country_code':'gb',
        'lat':51.75,'lon':-1.25,'bbox':[51.7,-1.3,51.8,-1.2],
        'geometry':rectangle(51.7,-1.3,51.8,-1.2),'supported':True,
        'road_endpoint':'https://ovp.dresel.systems/api/interpreter'}


class InternationalTests(unittest.TestCase):
    def test_raster_cache_checks_integrity_and_persists_jittered_expiry(self):
        class Response(io.BytesIO):
            headers={}
        asset={'url':'https://data.worldpop.org/fixture.tif'}
        with tempfile.TemporaryDirectory() as directory:
            with patch('international.urllib.request.urlopen',side_effect=lambda *a,**k:Response(b'fixture-grid')) as network:
                path=raster_file(asset,directory)
                first=json.loads(path.with_suffix('.json').read_text())
                self.assertGreaterEqual(first['expires_at']-first['created_at'],82800)
                self.assertLessEqual(first['expires_at']-first['created_at'],86400)
                self.assertEqual(raster_file(asset,directory),path)
                self.assertEqual(network.call_count,1)
                self.assertEqual(json.loads(path.with_suffix('.json').read_text())['expires_at'],first['expires_at'])
                path.write_bytes(b'corrupt-grid')
                raster_file(asset,directory)
                self.assertEqual(network.call_count,2)
                self.assertEqual(path.read_bytes(),b'fixture-grid')

    def test_oversized_population_download_never_leaves_partial_cached_data(self):
        class Response(io.BytesIO):headers={}
        with tempfile.TemporaryDirectory() as directory,patch('international.RASTER_LIMIT',3),patch('international.urllib.request.urlopen',return_value=Response(b'oversized')):
            with self.assertRaises(DataError):raster_file({'url':'https://data.worldpop.org/fixture.tif'},directory)
            self.assertEqual(list(Path(directory).iterdir()),[])

    def test_worldwide_search_and_region_routing(self):
        row={'place_id':1,'display_name':'Oxford, United Kingdom','lat':'51.75','lon':'-1.25',
             'boundingbox':['51.7','51.8','-1.3','-1.2'],'geojson':AREA['geometry'],
             'address':{'country_code':'gb','country':'United Kingdom'}}
        regions=[{'properties':{'id':'europe'},'geometry':rectangle(35,-15,70,40)}]
        def fetch(url,params=None,**kwargs):
            if 'nominatim' in url:
                self.assertNotIn('countrycodes',params)
                return [row]
            return {'features':regions}
        with patch('providers.fetch',side_effect=fetch),patch('providers.time.sleep'):
            area=search('Oxford, UK')[0]
        self.assertTrue(area['supported'])
        self.assertTrue(area['international'])
        self.assertEqual(area['road_endpoint'],'https://ovp.dresel.systems/api/interpreter')
        self.assertEqual(region_for_area(AREA,[]),(None,None))

    def test_population_catalog_requires_correct_year_product_and_safe_asset(self):
        item={'id':'gbr_pop_2020_CN_1km_R2025A_UA_v1','properties':{'year':2020,'project':'Population'},
              'assets':{'data':{'href':'https://data.worldpop.org/grid.tif'}}}
        with patch('providers.fetch',return_value={'features':[item]}):
            self.assertEqual(population_asset('gb')['year'],2020)
        item['assets']['data']['href']='https://example.com/unsafe.tif'
        with patch('providers.fetch',return_value={'features':[item]}):
            with self.assertRaises(DataError): population_asset('gb')
        with patch('providers.fetch',return_value={'features':[]}):
            with self.assertRaises(DataError): population_asset('gb')

    def test_grid_reader_clips_boundary_excludes_nodata_and_preserves_counts(self):
        import numpy as np
        import tifffile
        with tempfile.TemporaryDirectory() as directory:
            data=np.zeros((16,16),dtype='float32')
            data[0,0]=100; data[1,1]=25; data[1,2]=-99999; data[10,10]=999
            path=Path(directory)/'fixture.tif'
            tags=[(33550,'d',3,(.01,.01,0),False),
                  (33922,'d',6,(0,0,0,-1.3,51.8,0),False),
                  (34735,'H',16,(1,1,0,3,1024,0,1,2,1025,0,1,1,2048,0,1,4326),False),
                  (42113,'s',0,'-99999',False)]
            tifffile.imwrite(path,data,tile=(16,16),compression='lzw',metadata=None,extratags=tags)
            cells=population_cells(path,AREA)
            self.assertEqual(len(cells),2)
            self.assertEqual(sum(c[4] for c in cells),125)
            demand=aggregate_cells(cells)
            self.assertEqual(sum(d['population'] for d in demand),125)
            self.assertTrue(all(d['no_vehicle_share'] is None for d in demand))

    def test_aggregation_keeps_all_population_and_actual_in_boundary_points(self):
        cells=[(r,c,51+r*.001,-1+c*.001,float(r+c+1)) for r in range(25) for c in range(25)]
        demand=aggregate_cells(cells)
        self.assertLessEqual(len(demand),180)
        self.assertAlmostEqual(sum(d['population'] for d in demand),sum(c[4] for c in cells))
        coords={(c[2],c[3]) for c in cells}
        self.assertTrue(all((d['lat'],d['lon']) in coords for d in demand))

    def test_missing_vehicle_data_never_becomes_high_vehicle_access(self):
        result=metrics([10,20],[{'population':100,'no_vehicle_share':None},
                                {'population':100,'no_vehicle_share':None}],15)
        self.assertIsNone(result['low_vehicle_mean'])
        self.assertIsNone(result['other_vehicle_mean'])

    def test_csv_upload_changes_snapshot_identity_and_preserves_source(self):
        csv='name,latitude,longitude,source_url\nOxford pickup,51.75,-1.25,https://example.org/pickup\n'
        records=parse_inventory_csv(csv,AREA)
        area={**AREA,'uploaded_inventory':records}
        self.assertNotEqual(cache_key(area,'drive'),cache_key(AREA,'drive'))
        self.assertFalse(records[0]['verified'])
        self.assertEqual(source_inventory(area)[0]['source_url'],'https://example.org/pickup')
        client=app.test_client()
        result=client.post('/api/inventories',json={'area_token':signer.dumps(AREA),'csv':csv})
        self.assertEqual(result.status_code,200)
        self.assertEqual(len(signer.loads(result.json['area']['token'])['uploaded_inventory']),1)
        for invalid in (csv.replace('51.75','0'),csv.replace('https://example.org/pickup','javascript:alert(1)')):
            with self.assertRaises(ValueError):parse_inventory_csv(invalid,AREA)

    def test_non_us_job_does_not_require_census_key(self):
        import app as application
        with patch.dict(os.environ,{},clear=True),patch.dict(application.jobs,{},clear=True),patch.object(application.executor,'submit'):
            response=app.test_client().post('/api/analyses',json={'area_token':signer.dumps(AREA)})
            self.assertEqual(response.status_code,202)

    def test_international_pipeline_uses_population_grid_and_existing_inventory(self):
        demand=[{'id':'grid-1','name':'Population point','lat':51.75,'lon':-1.25,
                 'population':100,'no_vehicle_share':None}]
        elements=[{'type':'node','id':1,'lat':51.75,'lon':-1.25},
                  {'type':'node','id':2,'lat':51.75,'lon':-1.249,'tags':{'amenity':'library','name':'Library'}},
                  {'type':'node','id':3,'lat':51.75,'lon':-1.24,'tags':{'social_facility':'food_bank','name':'Food bank'}},
                  {'type':'way','id':4,'nodes':[1,2,3],'tags':{'highway':'residential'}}]
        asset={'name':'WorldPop fixture','catalog_url':'https://api.stac.worldpop.org','url':'https://data.worldpop.org/fixture.tif'}
        with patch('international.global_demand',return_value=(demand,asset)),patch('providers.osm_data',return_value={'elements':elements}),patch('providers.census_demand',side_effect=AssertionError('International used Census')):
            dataset=live_dataset(AREA,'drive',lambda *_:None)
        self.assertEqual(dataset['population_model'],'worldpop-grid')
        self.assertLess(dataset['baseline'][0],240)
        self.assertTrue(any('unavailable' in warning for warning in dataset['warnings']))


if __name__=='__main__':unittest.main()
