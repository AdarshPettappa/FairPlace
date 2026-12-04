"""Cross-feature unit, API integration, and deterministic system regression tests."""
import copy
import csv
from html.parser import HTMLParser
import io
import itertools
import math
import os
from pathlib import Path
import sys
import tempfile
import unittest
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import app as application
from local_config import load_local_key
from optimizer import solve
from providers import DataError, example_area
from road_cache import TileCache
from service_inventory import parse_inventory_csv


def dataset(mode,progress):
    progress('routing','Deterministic system fixture')
    demand=[{'id':str(i),'name':f'Group {i}','lat':42.26+i*.001,'lon':-83.75,
             'population':10+i,'no_vehicle_share':.2 if i%2 else .05} for i in range(4)]
    candidates=[{'id':str(i),'name':f'Site {i}','lat':42.26+i*.001,'lon':-83.75,
                 'kind':'Synthetic venue','verified':False} for i in range(6)]
    factor=3 if mode=='walk' else 1
    return {'area':example_area(),'demand':demand,'candidates':candidates,
            'existing':[{'id':'old','name':'Existing fixture','lat':42.26,'lon':-83.75}],
            'matrix':[[factor*(2+abs(i-j)) for j in range(6)] for i in range(4)],
            'baseline':[factor*20]*4,'source_mode':'example','warnings':['Synthetic fixture'],
            'sources':[{'name':'Test fixture','url':None}],'travel_model':'Test fixture'}


class Markup(HTMLParser):
    def __init__(self):
        super().__init__(); self.ids=[]; self.assets=[]; self.links=[]; self.dialogs=0
    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if 'id' in attrs:self.ids.append(attrs['id'])
        if tag=='dialog':self.dialogs+=1
        if tag=='a':self.links.append(attrs.get('href',''))
        if tag in ('script','link'):
            url=attrs.get('src',attrs.get('href',''))
            if url.startswith('/static/'):self.assets.append(url)


class InterfaceContractTests(unittest.TestCase):
    def test_every_page_navigation_theme_assets_ids_and_no_popups(self):
        client=application.app.test_client()
        for route in ('/','/blog','/how-it-works','/our-approach'):
            with self.subTest(route=route):
                response=client.get(route); self.assertEqual(response.status_code,200)
                page=Markup();page.feed(response.text)
                response.close()
                self.assertEqual(len(page.ids),len(set(page.ids)))
                self.assertEqual(page.dialogs,0)
                self.assertIn('theme-toggle',page.ids)
                self.assertIn('header-example',page.ids)
                for href in ('/blog','/how-it-works','/our-approach'):self.assertIn(href,page.links)
                for asset in page.assets:
                    asset_response=client.get(asset)
                    self.assertEqual(asset_response.status_code,200,asset)
                    asset_response.close()

    def test_template_csv_and_api_headers(self):
        client=application.app.test_client()
        template=client.get('/static/service-inventory-template.csv')
        self.assertEqual(template.status_code,200)
        self.assertIn('source_url',template.text)
        template.close()
        response=client.get('/api/health')
        self.assertEqual(response.headers['Cache-Control'],'no-store')
        self.assertEqual(response.headers['X-Content-Type-Options'],'nosniff')
        self.assertNotIn('CENSUS_API_KEY',response.text)
        self.assertEqual(client.get('/.env').status_code,404)
        self.assertEqual(client.get('/static/.env').status_code,404)


class ConfigurationAndValidationTests(unittest.TestCase):
    def test_road_http_concurrency_stays_at_four_across_cache_instances(self):
        class Response(io.BytesIO):
            status=200;headers={}
        barrier=threading.Barrier(4)
        lock=threading.Lock()
        active=peak=0
        def download(*args,**kwargs):
            nonlocal active,peak
            with lock:
                active+=1;peak=max(peak,active)
            try:
                barrier.wait(timeout=5)
                time.sleep(.03)
                return Response(json.dumps({'elements':[]}).encode())
            finally:
                with lock:active-=1
        with tempfile.TemporaryDirectory() as directory,patch('road_cache.urllib.request.urlopen',side_effect=download):
            def request(i):
                return TileCache(directory,'https://example.test').get({'id':str(i),'bbox':[42+i*.001,-84,42.001+i*.001,-83.99]})
            with ThreadPoolExecutor(max_workers=8) as pool:list(pool.map(request,range(8)))
        self.assertEqual(peak,4)

    def test_local_key_loading_quotes_missing_file_and_environment_precedence(self):
        with tempfile.TemporaryDirectory() as directory,patch.dict(os.environ,{},clear=True):
            path=Path(directory)/'.env'
            load_local_key(path);self.assertNotIn('CENSUS_API_KEY',os.environ)
            path.write_text('# comment\nOTHER=ignored\nCENSUS_API_KEY="fixture-only-key"\n')
            load_local_key(path);self.assertEqual(os.environ['CENSUS_API_KEY'],'fixture-only-key')
            path.write_text('CENSUS_API_KEY=changed')
            load_local_key(path);self.assertEqual(os.environ['CENSUS_API_KEY'],'fixture-only-key')

    def test_provider_and_mode_cache_isolation(self):
        with tempfile.TemporaryDirectory() as directory:
            tile={'id':'a','bbox':[42,-84,42.01,-83.99]}
            cache=TileCache(directory,'https://one.example',transport=lambda q:{'elements':[]})
            cache.get(tile)
            for endpoint,mode in [('https://two.example','drive'),('https://one.example','walk')]:
                with self.assertRaises(FileNotFoundError):
                    TileCache(directory,endpoint,mode=mode).get(tile,allow_network=False)

    def test_csv_restrictions_deduplication_and_invalid_cases(self):
        area={'bbox':[42,-84,42.1,-83.9]}
        header='name,latitude,longitude,source_url,service_type,access_group\n'
        rows=('Public,42.01,-83.99,https://example.org/public,grocery_pickup,general_public\n'
              'Meals,42.02,-83.98,https://example.org/meals,prepared_meals,general_public\n'
              'Restricted,42.03,-83.97,https://example.org/restricted,grocery_pickup,restricted\n')
        result=parse_inventory_csv(header+rows+rows,area)
        self.assertEqual(len(result),3)
        self.assertEqual(sum(r['baseline_eligible'] for r in result),1)
        invalid=['',header, 'name\nOnly a name\n',header+rows.replace('42.01','nan'),
                 header+rows.replace('grocery_pickup','not-a-type'),header+'x'*50001]
        for text in invalid:
            with self.subTest(text=text[:40]),self.assertRaises(ValueError):parse_inventory_csv(text,area)

    def test_optimizer_rejects_nonfinite_population(self):
        for population in (float('nan'),float('inf'),-1,0):
            with self.subTest(population=population),self.assertRaises(ValueError):
                solve([[1]],[2],[{'population':population,'no_vehicle_share':None}],1,.5,15)


class APIIntegrationAndSystemTests(unittest.TestCase):
    def setUp(self):
        self.jobs_patch=patch.dict(application.jobs,{},clear=True);self.jobs_patch.start()
        self.submit_patch=patch.object(application.executor,'submit');self.submit=self.submit_patch.start()
        self.addCleanup(self.submit_patch.stop);self.addCleanup(self.jobs_patch.stop)
        self.client=application.app.test_client()

    def run_example(self,settings):
        payload={'area_token':'example',**settings}
        response=self.client.post('/api/analyses',json=payload)
        self.assertEqual(response.status_code,202,response.text)
        job=response.json['id']
        validated,area=application.validate(payload)
        with patch('app.example_dataset',side_effect=dataset):
            application.run_job(job,validated,area)
        status=self.client.get('/api/analyses/'+job).json
        self.assertEqual(status['status'],'complete',status)
        return job,self.client.get('/api/analyses/'+job+'/results').json

    def test_all_48_budget_mode_priority_threshold_combinations(self):
        for budget,mode,priority,threshold in itertools.product((1,2,3,5),('drive','walk'),(0,.5,1),(5,60)):
            with self.subTest(budget=budget,mode=mode,priority=priority,threshold=threshold):
                _,result=self.run_example({'sites':budget,'mode':mode,'equity':priority,'threshold':threshold})
                for model in result['models'].values():
                    self.assertEqual(len(model['selected']),budget)
                    self.assertEqual(len(set(model['selected'])),budget)
                    self.assertEqual(len(model['assignments']),len(result['demand']))
                    self.assertLessEqual(model['metrics']['mean'],result['before']['mean'])
                means=[r['metrics']['mean'] for r in result['models'].values()]
                self.assertAlmostEqual(result['models']['median']['metrics']['mean'],min(means))

    def test_queue_limit_cancellation_and_result_state_errors(self):
        first=self.client.post('/api/preparations',json={'area_token':'example'}).json['id']
        for budget in (1,2):
            self.assertEqual(self.client.post('/api/analyses',json={'area_token':'example','sites':budget}).status_code,202)
        self.assertEqual(self.client.post('/api/analyses',json={'area_token':'example','sites':5}).status_code,429)
        self.assertEqual(self.client.get('/api/analyses/'+first+'/results').status_code,409)
        self.assertEqual(self.client.post('/api/preparations/'+first+'/cancel').json['status'],'cancelled')
        self.assertEqual(self.client.post('/api/analyses',json={'area_token':'example','sites':5}).status_code,202)
        self.assertEqual(self.client.post('/api/preparations/missing/cancel').status_code,404)

    def test_running_cancellation_stops_preparation_without_running_pipeline(self):
        job=self.client.post('/api/preparations',json={'area_token':'example'}).json['id']
        application.jobs[job]['status']='running'
        self.client.post('/api/preparations/'+job+'/cancel')
        settings,area=application.validate({'area_token':'example'})
        with patch('app.example_dataset',side_effect=AssertionError('Cancelled task executed')):
            application.run_job(job,settings,area)
        self.assertEqual(application.jobs[job]['status'],'cancelled')

    def test_pipeline_failure_is_visible_and_no_synthetic_fallback(self):
        area={'id':'international-failure','country_code':'gb','supported':True}
        payload={'area_token':application.signer.dumps(area)}
        job=self.client.post('/api/analyses',json=payload).json['id']
        settings,area=application.validate(payload)
        with patch('app.prepare',side_effect=DataError('No documented existing inventory')),patch('app.example_dataset',side_effect=AssertionError('Synthetic fallback')),self.assertLogs('app',level='ERROR'):
            application.run_job(job,settings,area)
        response=self.client.get('/api/analyses/'+job).json
        self.assertEqual(response['status'],'failed')
        self.assertIn('existing inventory',response['message'])
        self.assertEqual(self.client.get('/api/analyses/'+job+'/results').status_code,409)

    def test_preparation_has_no_results_and_pending_analysis_has_no_results(self):
        prep=self.client.post('/api/preparations',json={'area_token':'example'}).json['id']
        settings,area=application.validate({'area_token':'example'})
        with patch('app.example_dataset',side_effect=dataset):application.run_job(prep,settings,area)
        self.assertEqual(self.client.get('/api/analyses/'+prep+'/results').status_code,409)
        job=self.client.post('/api/analyses',json={'area_token':'example'}).json['id']
        self.assertEqual(self.client.get('/api/analyses/'+job+'/results').status_code,409)

    def test_exports_csv_formula_protection_json_download(self):
        job,_=self.run_example({})
        selected_index=application.jobs[job]['result']['models']['equity']['selected'][0]
        site=application.jobs[job]['result']['candidates'][selected_index]
        site['name']='=HYPERLINK("https://example.org")'
        response=self.client.get('/api/analyses/'+job+'/results?format=csv')
        rows=list(csv.DictReader(io.StringIO(response.text)))
        selected=[r for r in rows if r['site_id']==site['id']]
        self.assertTrue(selected)
        self.assertTrue(all(r['name'].startswith("'") for r in selected))
        download=self.client.get('/api/analyses/'+job+'/results?download=1')
        self.assertIn('attachment',download.headers['Content-Disposition'])
        self.assertNotIn('CENSUS_API_KEY',download.text)

    def test_invalid_payloads_signatures_bounds_and_oversized_body(self):
        cases=[{'sites':0},{'sites':4},{'threshold':4},{'threshold':61},{'equity':-1},
               {'equity':2},{'equity':True},{'threshold':float('inf')},{'mode':'fly'}]
        for case in cases:
            with self.subTest(case=case):
                self.assertEqual(self.client.post('/api/analyses',json={'area_token':'example',**case}).status_code,400)
        for token in ('invalid',None,123):
            self.assertEqual(self.client.post('/api/analyses',json={'area_token':token}).status_code,400)
        self.assertEqual(self.client.post('/api/analyses',data='x'*160000,content_type='application/json').status_code,413)


if __name__=='__main__':unittest.main()
