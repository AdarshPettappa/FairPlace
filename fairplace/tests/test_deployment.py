from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import app as application
from job_store import JobStore,InstanceLease
from runtime_config import settings,proxy_settings


class PersistentJobTests(unittest.TestCase):
    def test_status_and_results_survive_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'jobs.sqlite3'
            first=JobStore(path)
            first['x']={'id':'x','status':'queued','inputs':{'settings':{'mode':'walk'}}}
            first['x'].update(status='running',message='routing')
            first['x'].update(status='complete',result={'models':{'equity':{'selected':[1]}}})
            again=JobStore(path)
            self.assertEqual(again['x']['status'],'complete')
            self.assertEqual(again['x']['result']['models']['equity']['selected'],[1])

    def test_retention_and_payload_bounds_keep_pending_jobs(self):
        with tempfile.TemporaryDirectory() as directory:
            store=JobStore(Path(directory)/'jobs.sqlite3',max_jobs=2,max_bytes=1000)
            store['active']={'status':'running'}
            store['old']={'status':'complete'}
            store['new']={'status':'cancelled'}
            self.assertIn('active',store);self.assertNotIn('old',store)
            with self.assertRaises(ValueError):store['huge']={'result':'x'*1001}
            self.assertNotIn('huge',store)
            with patch('job_store.time.time',return_value=10**12):store.prune()
            self.assertEqual(list(store),['active'])

    def test_rate_limit_is_atomic_persistent_and_expires(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'jobs.sqlite3';store=JobStore(path)
            with ThreadPoolExecutor(max_workers=8) as pool:
                retries=list(pool.map(lambda _:store.rate_limit('search',6,now=100),range(12)))
            self.assertEqual(retries.count(0),6)
            self.assertGreater(JobStore(path).rate_limit('search',6,now=101),0)
            self.assertEqual(store.rate_limit('search',6,now=121),0)

    def test_second_process_lease_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'worker.lock'
            lease=InstanceLease(path).acquire()
            try:
                with self.assertRaises(RuntimeError):InstanceLease(path).acquire()
            finally:lease.close()
            again=InstanceLease(path).acquire();again.close()

    def test_restart_recovers_only_pending_and_honors_cancellation(self):
        with tempfile.TemporaryDirectory() as directory:
            store=JobStore(Path(directory)/'jobs.sqlite3')
            inputs={'settings':{'mode':'walk'},'area':{'id':'frozen-area'}}
            for identity,status in [('running','running'),('queued','queued'),('complete','complete'),('cancel','running')]:
                store[identity]={'id':identity,'status':status,'inputs':inputs,'cancel_requested':identity=='cancel'}
            with patch.object(application,'jobs',store),patch.object(application,'runtime_started',False),patch.object(application,'instance_lease',None),patch.dict(application.RUNTIME,{'DATA_DIR':Path(directory)}),patch.object(application.executor,'submit') as submit:
                try:
                    application.start_runtime()
                    self.assertEqual(submit.call_count,2)
                    self.assertEqual(store['cancel']['status'],'cancelled')
                    self.assertEqual(store['complete']['status'],'complete')
                    self.assertEqual(store['running']['status'],'queued')
                    application.start_runtime();self.assertEqual(submit.call_count,2)
                finally:application.instance_lease.close()


class ProductionRequestTests(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory();self.addCleanup(self.directory.cleanup)
        self.store=JobStore(Path(self.directory.name)/'jobs.sqlite3')
        self.jobs_patch=patch.object(application,'jobs',self.store);self.jobs_patch.start();self.addCleanup(self.jobs_patch.stop)
        self.config_patch=patch.dict(application.app.config,{'PRODUCTION':True,'ALLOWED_HOSTS':['demo.example'],
                                    'REQUIRE_HTTPS':True,'RATE_LIMITS_ENABLED':True})
        self.config_patch.start();self.addCleanup(self.config_patch.stop)
        self.client=application.app.test_client()

    def test_hosts_https_origin_and_cross_site_checks(self):
        self.assertEqual(self.client.get('/api/health',base_url='https://demo.example').status_code,200)
        self.assertEqual(self.client.get('/api/health',base_url='https://evil.example').status_code,403)
        self.assertEqual(self.client.get('/api/areas/example',base_url='http://demo.example').status_code,400)
        self.assertEqual(self.client.get('/api/health',base_url='http://demo.example').status_code,200)
        self.assertEqual(self.client.get('/api/health',base_url='http://demo.example',environ_overrides={'REMOTE_ADDR':'192.0.2.1'}).status_code,400)
        response=self.client.post('/api/analyses',base_url='https://demo.example',json={'area_token':'example'},headers={'Origin':'https://evil.example'})
        self.assertEqual(response.status_code,403)
        response=self.client.post('/api/analyses',base_url='https://demo.example',json={'area_token':'example'},headers={'Sec-Fetch-Site':'cross-site'})
        self.assertEqual(response.status_code,403)
        response=self.client.get('/',base_url='https://demo.example')
        self.assertIn('max-age',response.headers['Strict-Transport-Security']);response.close()

    def test_search_limit_cannot_be_bypassed_with_untrusted_headers(self):
        for i in range(6):
            response=self.client.get('/api/areas/search?q=x',base_url='https://demo.example',headers={'X-Forwarded-For':f'192.0.2.{i}'})
            self.assertEqual(response.status_code,400)
        response=self.client.get('/api/areas/search?q=x',base_url='https://demo.example')
        self.assertEqual(response.status_code,429);self.assertGreater(int(response.headers['Retry-After']),0)
        self.assertEqual(self.client.get('/api/health',base_url='https://demo.example').status_code,200)

    def test_slow_searches_do_not_consume_all_http_threads(self):
        application.search_slots.acquire();application.search_slots.acquire()
        try:
            response=self.client.get('/api/areas/search?q=Dearborn',base_url='https://demo.example')
            self.assertEqual(response.status_code,429)
            self.assertEqual(response.headers['Retry-After'],'5')
            self.assertEqual(self.client.get('/api/health',base_url='https://demo.example').status_code,200)
        finally:application.search_slots.release();application.search_slots.release()

    def test_submission_persists_inputs_but_status_does_not_expose_them(self):
        with patch.object(application.executor,'submit'):
            response=self.client.post('/api/analyses',base_url='https://demo.example',json={'area_token':'example'})
        self.assertEqual(response.status_code,202)
        identity=response.json['id']
        self.assertIn('inputs',self.store[identity])
        status=self.client.get('/api/analyses/'+identity,base_url='https://demo.example')
        self.assertNotIn('inputs',status.json)
        self.assertNotIn('fingerprint',status.json)


class DeploymentConfigTests(unittest.TestCase):
    def test_fail_closed_configuration_and_explicit_proxy_trust(self):
        with self.assertRaises(ValueError):settings({'FAIRPLACE_ENV':'production'})
        valid={'FAIRPLACE_ENV':'production','FAIRPLACE_SECRET':'fixture-only-0123456789abcdef-abcdefgh',
               'FAIRPLACE_ALLOWED_HOSTS':'demo.example','FAIRPLACE_DATA_DIR':'data/test-production'}
        self.assertTrue(settings(valid)['REQUIRE_HTTPS'])
        for host in ('*','https://demo.example','demo.example:8080'):
            with self.assertRaises(ValueError):settings({**valid,'FAIRPLACE_ALLOWED_HOSTS':host})
        with self.assertRaises(ValueError):proxy_settings({'FAIRPLACE_TRUSTED_PROXY':'*'})
        self.assertEqual(proxy_settings({}),{})
        self.assertEqual(proxy_settings({'FAIRPLACE_TRUSTED_PROXY':'127.0.0.1'})['trusted_proxy_count'],1)
        with self.assertRaises(ValueError):proxy_settings({'FAIRPLACE_PROXY_COUNT':'0'})


if __name__=='__main__':unittest.main()
