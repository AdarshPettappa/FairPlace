import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import app as application
from prepared_data import cache_key,save_prepared,read_prepared,prepare

AREA={'id':'test','bbox':[42,-84,42.1,-83.9]}


class PreparedDataTests(unittest.TestCase):
    def test_persistent_snapshot_reuse_and_mode_separation(self):
        with tempfile.TemporaryDirectory() as directory:
            data={'matrix':[[1,2]],'baseline':[4],'demand':[{'population':10}]}
            save_prepared(AREA,'drive',data,directory)
            self.assertEqual(read_prepared(AREA,'drive',directory)[0],data)
            self.assertIsNone(read_prepared(AREA,'walk',directory))
            self.assertNotEqual(cache_key(AREA,'drive'),cache_key({**AREA,'id':'other'},'drive'))

    def test_stale_or_corrupted_snapshot_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            save_prepared(AREA,'drive',{'matrix':[[1]]},directory)
            path=next(Path(directory).glob('*.json'))
            body=json.loads(path.read_text());body['data']['matrix']=[[999]]
            path.write_text(json.dumps(body))
            self.assertIsNone(read_prepared(AREA,'drive',directory))
            save_prepared(AREA,'drive',{'matrix':[[1]]},directory)
            body=json.loads(path.read_text());body['created_at']=0
            path.write_text(json.dumps(body))
            self.assertIsNone(read_prepared(AREA,'drive',directory))

    def test_warm_snapshot_skips_population_roads_and_routing(self):
        with tempfile.TemporaryDirectory() as directory,patch('prepared_data.DIRECTORY',Path(directory)):
            data={'matrix':[[1]],'baseline':[3],'road_download':{'tiles_total':49,'network_requests':49}}
            save_prepared(AREA,'drive',data)
            with patch('providers.live_dataset',side_effect=AssertionError('Live rebuild should not happen')):
                result=prepare(AREA,'drive',lambda *_:None)
            self.assertTrue(result['preparation']['cache_hit'])
            self.assertEqual(result['road_download']['network_requests'],0)
            self.assertEqual(result['matrix'],[[1]])

    def test_duplicate_analyses_share_one_queued_task(self):
        with patch.dict(application.jobs,{},clear=True),patch.object(application.executor,'submit') as submit:
            client=application.app.test_client()
            payload={'area_token':'example','sites':3}
            first=client.post('/api/analyses',json=payload)
            second=client.post('/api/analyses',json=payload)
            self.assertEqual(first.json['id'],second.json['id'])
            self.assertTrue(second.json['reused'])
            self.assertEqual(submit.call_count,1)

    def test_superseded_preparation_is_cancelled_without_cancelling_analysis(self):
        with patch.dict(application.jobs,{},clear=True),patch.object(application.executor,'submit'):
            client=application.app.test_client()
            first=client.post('/api/preparations',json={'area_token':'example','mode':'drive'})
            duplicate=client.post('/api/preparations',json={'area_token':'example','mode':'drive','previous_id':first.json['id']})
            self.assertEqual(duplicate.json['id'],first.json['id'])
            client.post('/api/preparations',json={'area_token':'example','mode':'walk','previous_id':first.json['id']})
            self.assertEqual(application.jobs[first.json['id']]['status'],'cancelled')


if __name__=='__main__':
    unittest.main()
