import itertools
import os
import sys
from pathlib import Path
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import app
from optimizer import access, cvar, solve, weighted_quantile
from providers import build_graph, shortest_paths, inside, live_dataset, census_demand, osm_data, DataError


class OptimizationTests(unittest.TestCase):
    def test_weighted_fractional_tail(self):
        # Tail mass=1 resident: 0.5 at 100 min plus 0.5 of the residents at 10 min.
        self.assertAlmostEqual(cvar([0,10,100],[8,1.5,.5]),55)
        self.assertEqual(weighted_quantile([0,10,100],[8,1.5,.5],.9),10)

    def test_equity_changes_selection_and_existing_stays_available(self):
        demand=[{'population':90,'no_vehicle_share':0},{'population':10,'no_vehicle_share':.3}]
        matrix=[[0,10],[100,20]]
        solution=solve(matrix,[50,100],demand,1,1,15)
        self.assertEqual(solution['models']['median']['selected'],[0])
        self.assertEqual(solution['models']['equity']['selected'],[1])
        self.assertEqual(solution['models']['equity']['metrics']['cvar90'],20)
        self.assertEqual(access([[100,1]],[5],[0]),[5])

    def test_zero_equity_matches_median_and_more_sites_never_worsen(self):
        demand=[{'population':w,'no_vehicle_share':0} for w in [1,5,2]]
        matrix=[[4,12,9],[10,3,6],[20,10,2]]
        one=solve(matrix,[15,15,15],demand,1,0,10)
        two=solve(matrix,[15,15,15],demand,2,0,10)
        self.assertEqual(one['models']['median']['selected'],one['models']['equity']['selected'])
        self.assertLessEqual(two['models']['median']['metrics']['mean'],one['models']['median']['metrics']['mean'])

    def test_matches_independent_brute_force_and_fractional_population(self):
        demand=[{'population':w,'no_vehicle_share':.2} for w in [7,20,11]]
        matrix=[[3,7,11,15],[13,4,6,9],[8,10,4,6]]
        existing=[12,12,12]
        result=solve(matrix,existing,demand,2,.5,5)
        scores=[]
        for selection in itertools.combinations(range(4),2):
            times=[min(existing[i],*(matrix[i][j] for j in selection)) for i in range(3)]
            # Every demand weight exceeds the 3.8-resident tail, so CVaR equals maximum.
            score=.5*sum(t*d['population'] for t,d in zip(times,demand))/38+.5*max(times)
            scores.append((score,selection))
        self.assertEqual(result['models']['equity']['selected'],list(min(scores)[1]))

    def test_rejects_bad_inputs(self):
        with self.assertRaises(ValueError):
            solve([[float('nan')]],[1],[{'population':1}],1,.5,15)


class GeographyTests(unittest.TestCase):
    def test_road_provider_uses_cached_sequential_downloader(self):
        area={'bbox':[42,-84,43,-83]}
        with patch('road_cache.download_area',return_value={'elements':[]}) as downloader:
            self.assertEqual(osm_data(area,'walk'),{'elements':[]})
        self.assertEqual(downloader.call_args.args[0:2],(area,'walk'))

    def test_census_joins_matching_tract_ids_and_vehicle_share(self):
        geometry={'type':'Polygon','coordinates':[[[-84,41],[-82,41],[-82,43],[-84,43],[-84,41]]]}
        area={'bbox':[41,-84,43,-82],'geometry':geometry}
        geography={'features':[{'attributes':{'GEOID':'26161000100','STATE':'26','COUNTY':'161',
                   'TRACT':'000100','CENTLAT':'42','CENTLON':'-83'}}]}
        acs=[['NAME','B01003_001E','B08201_001E','B08201_002E','state','county','tract'],
             ['Tract 1','4000','2000','500','26','161','000100']]
        with patch('providers.fetch',side_effect=[geography,acs]) as fetcher,patch.dict(os.environ,{'CENSUS_API_KEY':'test-key'}):
            result=census_demand(area)
        self.assertEqual(result[0]['population'],4000)
        self.assertEqual(result[0]['no_vehicle_share'],.25)
        self.assertEqual(fetcher.call_args_list[1].args[1]['key'],'test-key')

    def test_polygon_holes_and_multipolygon(self):
        outer=[[0,0],[4,0],[4,4],[0,4],[0,0]]
        hole=[[1,1],[3,1],[3,3],[1,3],[1,1]]
        geometry={'type':'Polygon','coordinates':[outer,hole]}
        self.assertTrue(inside(.5,.5,geometry))
        self.assertFalse(inside(2,2,geometry))
        self.assertFalse(inside(5,5,geometry))
        self.assertTrue(inside(.5,.5,{'type':'MultiPolygon','coordinates':[[outer,hole]]}))

    def test_oneway_and_walk_network(self):
        elements=[{'type':'node','id':1,'lat':42,'lon':-83},
                  {'type':'node','id':2,'lat':42,'lon':-82.999},
                  {'type':'way','id':3,'nodes':[1,2],
                   'tags':{'highway':'residential','oneway':'yes','maxspeed':'30 mph'}}]
        drive,_=build_graph(elements,'drive')
        walk,_=build_graph(elements,'walk')
        self.assertIn(2,shortest_paths(drive,1))
        self.assertNotIn(1,shortest_paths(drive,2))
        self.assertIn(1,shortest_paths(walk,2))
        self.assertGreater(shortest_paths(walk,1)[2],shortest_paths(drive,1)[2])

    def test_golf_cart_paths_require_explicit_pedestrian_access(self):
        nodes=[{'type':'node','id':1,'lat':42,'lon':-83},
               {'type':'node','id':2,'lat':42,'lon':-82.999},
               {'type':'node','id':3,'lat':42,'lon':-82.998}]
        street={'type':'way','id':10,'nodes':[2,3],'tags':{'highway':'residential'}}
        cart={'type':'way','id':11,'nodes':[1,2],'tags':{'highway':'path','golf':'cartpath'}}
        graph,_=build_graph(nodes+[street,cart],'walk')
        self.assertNotIn(1,graph)
        for permission in ('yes','designated','permissive'):
            allowed={**cart,'tags':{**cart['tags'],'foot':permission}}
            graph,_=build_graph(nodes+[street,allowed],'walk')
            self.assertIn(3,shortest_paths(graph,1))
        denied={**cart,'tags':{**cart['tags'],'foot':'no'}}
        graph,_=build_graph(nodes+[street,denied],'walk')
        self.assertNotIn(1,graph)

    def test_demand_does_not_snap_to_isolated_golf_cart_path(self):
        area={'supported':True,'bbox':[41.99,-83.01,42.01,-82.98],
              'geometry':{'type':'Polygon','coordinates':[[[-83.01,41.99],[-82.98,41.99],[-82.98,42.01],[-83.01,42.01],[-83.01,41.99]]]}}
        demand=[{'id':'d','lat':42,'lon':-83,'population':100,'no_vehicle_share':.2}]
        elements=[{'type':'node','id':1,'lat':42,'lon':-83},
                  {'type':'node','id':2,'lat':42.0001,'lon':-83},
                  {'type':'node','id':3,'lat':42,'lon':-82.9999},
                  {'type':'node','id':4,'lat':42,'lon':-82.999,'tags':{'amenity':'library','name':'Library'}},
                  {'type':'node','id':5,'lat':42,'lon':-82.998,'tags':{'social_facility':'food_bank','name':'Food bank'}},
                  {'type':'way','id':10,'nodes':[1,2],'tags':{'highway':'path','golf':'cartpath'}},
                  {'type':'way','id':11,'nodes':[3,4,5],'tags':{'highway':'residential'}}]
        with patch('providers.census_demand',return_value=demand),patch('providers.osm_data',return_value={'elements':elements}):
            result=live_dataset(area,'walk',lambda *_:None,include_existing_matrix=True)
        self.assertLess(result['matrix'][0][0],240)
        self.assertLess(result['baseline'][0],240)
        self.assertEqual(result['existing_matrix'][0][0],result['baseline'][0])

    def test_live_adapter_routes_actual_fixture_and_never_synthesizes(self):
        area={'supported':True,'bbox':[41.99,-83.01,42.01,-82.98],
              'geometry':{'type':'Polygon','coordinates':[[[-83.01,41.99],[-82.98,41.99],[-82.98,42.01],[-83.01,42.01],[-83.01,41.99]]]}}
        demand=[{'id':'d','name':'Tract','lat':42,'lon':-83,'population':100,'no_vehicle_share':.2}]
        elements=[{'type':'node','id':1,'lat':42,'lon':-83},
                  {'type':'node','id':2,'lat':42,'lon':-82.999,'tags':{'amenity':'library','name':'Library'}},
                  {'type':'node','id':3,'lat':42,'lon':-82.99,'tags':{'social_facility':'food_bank','name':'Food bank'}},
                  {'type':'way','id':4,'nodes':[1,2,3],'tags':{'highway':'residential'}}]
        with patch('providers.census_demand',return_value=demand),patch('providers.osm_data',return_value={'elements':elements}):
            result=live_dataset(area,'drive',lambda *_:None)
        self.assertEqual(result['source_mode'],'live')
        self.assertEqual(len(result['candidates']),1)
        self.assertLess(result['matrix'][0][0],result['baseline'][0])
        with patch('providers.census_demand',return_value=demand),patch('providers.osm_data',side_effect=DataError('Offline')):
            with self.assertRaisesRegex(DataError,'Offline'):
                live_dataset(area,'drive',lambda *_:None)


class APITests(unittest.TestCase):
    def setUp(self):
        self.client=app.test_client()

    def test_example_job_to_results_and_exports(self):
        response=self.client.post('/api/analyses',json={'area_token':'example','sites':3,'mode':'drive','equity':.5,'threshold':15})
        self.assertEqual(response.status_code,202)
        job_id=response.json['id']
        for _ in range(100):
            status=self.client.get(f'/api/analyses/{job_id}').json
            if status['status'] in ('complete','failed'):
                break
            time.sleep(.02)
        self.assertEqual(status['status'],'complete',status)
        result=self.client.get(f'/api/analyses/{job_id}/results').json
        self.assertEqual(result['source_mode'],'example')
        self.assertEqual(len(result['models']['equity']['selected']),3)
        self.assertEqual(len(result['models']['equity']['assignments']),len(result['demand']))
        self.assertLessEqual(result['models']['median']['metrics']['mean'],result['before']['mean'])
        csv=self.client.get(f'/api/analyses/{job_id}/results?format=csv')
        self.assertEqual(csv.status_code,200)
        self.assertIn('attachment',csv.headers['Content-Disposition'])
        self.assertIn('source_mode,model',csv.text)
        export=self.client.get(f'/api/analyses/{job_id}/results?download=1')
        self.assertEqual(export.status_code,200)
        self.assertIn('attachment',export.headers['Content-Disposition'])

    def test_bad_requests_and_cross_origin(self):
        for payload in [None,{}, {'area_token':'fake'}, {'area_token':'example','sites':True},
                        {'area_token':'example','equity':float('nan')},{'area_token':'example','mode':'fly'}]:
            self.assertEqual(self.client.post('/api/analyses',json=payload).status_code,400)
        self.assertEqual(self.client.post('/api/analyses',json={'area_token':'example'},headers={'Origin':'https://example.com'}).status_code,403)
        self.assertEqual(self.client.get('/api/health',headers={'Host':'evil.example'}).status_code,403)
        self.assertEqual(self.client.get('/api/analyses/missing').status_code,404)

    def test_search_failure_is_visible(self):
        with patch('app.search',side_effect=DataError('Public service unavailable')):
            response=self.client.get('/api/areas/search?q=Ann%20Arbor')
        self.assertEqual(response.status_code,502)
        self.assertIn('unavailable',response.json['error'])

    def test_live_key_requirement_and_signed_area(self):
        from app import signer
        area={'id':'live','supported':True}
        with patch.dict(os.environ,{},clear=True):
            response=self.client.post('/api/analyses',json={'area_token':signer.dumps(area)})
        self.assertEqual(response.status_code,400)
        self.assertIn('free Census API key',response.json['error'])


if __name__=='__main__':
    unittest.main()
