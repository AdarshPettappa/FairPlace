from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import app,signer
from providers import live_dataset
from service_inventory import source_inventory,merge_inventory,nearby_match

AREA={'id':'ann-arbor-test','name':'Ann Arbor','supported':True,
      'bbox':[42.222668,-83.799572,42.3238941,-83.675807],
      'geometry':{'type':'Polygon','coordinates':[[[-83.799572,42.222668],[-83.675807,42.222668],
          [-83.675807,42.3238941],[-83.799572,42.3238941],[-83.799572,42.222668]]]}}


class InventoryTests(unittest.TestCase):
    def test_seven_documented_geocoded_records_and_restrictions(self):
        records=source_inventory(AREA)
        self.assertEqual(len(records),7)
        self.assertEqual(sum(s['baseline_eligible'] for s in records),5)
        by_id={r['id']:r for r in records}
        self.assertFalse(by_id['directory-st-andrews']['baseline_eligible'])
        self.assertFalse(by_id['directory-maize-blue']['baseline_eligible'])
        self.assertEqual(by_id['directory-bryant']['eligible_county_prefix'],'26161')
        self.assertTrue(all(r.get('geocoding') and r.get('source_url') for r in records))
        self.assertTrue(all(not r['verified'] for r in records))

    def test_unrelated_areas_do_not_receive_ann_arbor_sites(self):
        self.assertEqual(source_inventory({'bbox':[40,-75,40.1,-74.9]}),[])

    def test_building_aliases_deduplicated_without_matching_distant_same_name(self):
        records=source_inventory(AREA)
        backdoor=next(s for s in records if s['id']=='directory-back-door')
        duplicate={'id':'osm-test','name':"St. Clare's Episcopal Church",
                   'lat':backdoor['lat']+.0001,'lon':backdoor['lon']}
        other={'id':'new','name':'Unrelated library','lat':42.30,'lon':-83.79}
        baseline,context,candidates=merge_inventory(AREA,[duplicate],[duplicate,other])
        self.assertEqual(len(baseline),5)
        self.assertEqual(len(context),2)
        self.assertEqual(candidates,[other])
        main=next(s for s in records if s['id']=='directory-packard-main')
        west=next(s for s in records if s['id']=='directory-packard-west')
        self.assertFalse(nearby_match({'name':'Packard Health','lat':west['lat'],'lon':west['lon']},main))

    def test_live_analysis_uses_inventory_with_no_osm_food_tags(self):
        records=source_inventory(AREA)
        demand=[{'id':'26161000100','name':'Test tract','lat':42.265,'lon':-83.75,
                 'population':100,'no_vehicle_share':.2}]
        nodes=[{'type':'node','id':i+1,'lat':r['lat'],'lon':r['lon']} for i,r in enumerate(records)]
        nodes.append({'type':'node','id':8,'lat':42.265,'lon':-83.75,'tags':{'amenity':'library','name':'Fixture library'}})
        elements=nodes+[{'type':'way','id':100,'nodes':list(range(1,9)),'tags':{'highway':'residential'}}]
        with patch('providers.census_demand',return_value=demand),patch('providers.osm_data',return_value={'elements':elements}):
            result=live_dataset(deepcopy(AREA),'drive',lambda *_:None)
        self.assertEqual(len(result['existing']),5)
        self.assertEqual(len(result['context_services']),2)
        self.assertLess(result['baseline'][0],240)
        self.assertEqual(result['baseline_service_type'],'grocery_pickup')
        self.assertTrue(any('foodgatherers.org' in s['url'] for s in result['sources']))

    def test_preview_works_without_census_key_or_network(self):
        with app.test_client() as client:
            response=client.post('/api/services/preview',json={'area_token':signer.dumps(AREA)})
        self.assertEqual(response.status_code,200)
        self.assertEqual(len(response.json['services']),7)
        self.assertEqual(response.json['baseline_service_type'],'grocery_pickup')


if __name__=='__main__':
    unittest.main()
