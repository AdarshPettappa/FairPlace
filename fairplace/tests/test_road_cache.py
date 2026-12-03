import sys
from pathlib import Path
import tempfile
import unittest
import threading
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from road_cache import TileCache, tiles_for_bbox, area_tiles, load_tiles
from providers import DataError


class TileCacheTests(unittest.TestCase):
    def test_production_layout_matches_tested_thirteen_sections(self):
        from probe_dresel_12_to_16 import partition
        bbox = [42.204668,-83.823572,42.3418941,-83.651807]
        actual = area_tiles(bbox)
        self.assertEqual(len(actual),13)
        self.assertEqual([t['bbox'] for t in actual], [t['bbox'] for t in partition(13)])
        large = area_tiles([42,-84,42.5,-83.5])
        self.assertGreater(len(large),13)
        for tile in large:
            s,w,n,e = tile['bbox']
            self.assertLessEqual(n-s,.06000001)
            self.assertLessEqual(e-w,.06000001)

    def test_four_workers_merge_and_cache_all_sections(self):
        with tempfile.TemporaryDirectory() as directory:
            barrier=threading.Barrier(4)
            lock=threading.Lock()
            active=peak=calls=0
            def transport(query):
                nonlocal active,peak,calls
                with lock:
                    calls+=1
                    identity=calls
                    active+=1
                    peak=max(peak,active)
                try:
                    barrier.wait(timeout=5)
                    return {'elements':[{'type':'node','id':identity}]}
                finally:
                    with lock:
                        active-=1
            tiles=[{'id':str(i),'bbox':[42+i*.01,-84,42+(i+1)*.01,-83.99]} for i in range(4)]
            cache=TileCache(directory,'https://example.test/api',transport=transport)
            result=load_tiles(cache,tiles,workers=4)
            self.assertEqual(peak,4)
            self.assertEqual(result['download']['network_requests'],4)
            self.assertEqual({e['id'] for e in result['elements']},{1,2,3,4})
            replay=load_tiles(TileCache(directory,'https://example.test/api'),tiles,workers=4)
            self.assertEqual(replay['download']['network_requests'],0)
            self.assertEqual(replay['download']['tiles_cached'],4)

    def test_parallel_failure_preserves_successes_and_requires_complete_coverage(self):
        with tempfile.TemporaryDirectory() as directory:
            tiles=[{'id':str(i),'bbox':[42+i*.01,-84,42+(i+1)*.01,-83.99]} for i in range(4)]
            def transport(query):
                if '42.01,' in query:
                    raise TimeoutError('Unavailable section')
                return {'elements':[{'type':'node','id':1}]}
            cache=TileCache(directory,'https://example.test/api',transport=transport)
            with self.assertRaises(DataError):
                load_tiles(cache,tiles,workers=4)
            self.assertGreater(len(list(Path(directory).glob('*.json'))),0)
            resumed=TileCache(directory,'https://example.test/api',transport=lambda q:{'elements':[]})
            result=load_tiles(resumed,tiles,workers=4)
            self.assertTrue(result['download']['complete'])
            self.assertGreater(result['download']['tiles_cached'],0)

    def test_query_budget_is_30_and_timeout_change_preserves_valid_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            tile={'id':'test','bbox':[42,-84,42.01,-83.99]}
            queries=[]
            def download(query):
                queries.append(query)
                return {'elements':[{'type':'node','id':1}]}
            cache=TileCache(directory,'https://example.test/api',transport=download)
            body,_=cache.get(tile)
            self.assertIn('[timeout:30]',queries[0])
            with patch('road_cache.QUERY_TIMEOUT_SECONDS',60):
                self.assertEqual(cache.get(tile,allow_network=False),(body,True))
            self.assertEqual(len(queries),1)

    def test_failed_download_resumes_without_refetching_successes(self):
        with tempfile.TemporaryDirectory() as directory:
            tiles=[{'id':str(i),'bbox':[42+i*.01,-84,42+(i+1)*.01,-83.99]} for i in range(2)]
            calls=[]
            def initial(query):
                calls.append(query)
                if len(calls)==2:
                    raise TimeoutError('Test timeout')
                return {'elements':[{'type':'node','id':1}]}
            cache=TileCache(directory,'https://example.test/api',transport=initial)
            with self.assertRaisesRegex(DataError,'1/2 sections are cached'):
                load_tiles(cache,tiles,pause=0)
            resumed_calls=[]
            def resumed(query):
                resumed_calls.append(query)
                return {'elements':[{'type':'node','id':2}]}
            result=load_tiles(TileCache(directory,'https://example.test/api',transport=resumed),tiles,pause=0)
            self.assertEqual(len(resumed_calls),1)
            self.assertEqual(result['download']['tiles_cached'],1)
            self.assertEqual({e['id'] for e in result['elements']},{1,2})

    def test_fully_cached_area_needs_no_network(self):
        with tempfile.TemporaryDirectory() as directory:
            tiles=[{'id':'test','bbox':[42,-84,42.01,-83.99]}]
            cache=TileCache(directory,'https://example.test/api',transport=lambda query:{'elements':[]})
            load_tiles(cache,tiles,pause=0)
            def forbidden(query):
                self.fail('Warm area called the network')
            replay=load_tiles(TileCache(directory,'https://example.test/api',transport=forbidden),tiles,pause=0)
            self.assertEqual(replay['download']['network_requests'],0)
            self.assertTrue(replay['download']['complete'])

    def test_walk_and_drive_cache_entries_are_separate(self):
        with tempfile.TemporaryDirectory() as directory:
            tile={'id':'test','bbox':[42,-84,42.01,-83.99]}
            TileCache(directory,'https://example.test/api',transport=lambda query:{'elements':[]}).get(tile)
            walk=TileCache(directory,'https://example.test/api',mode='walk')
            with self.assertRaises(FileNotFoundError):
                walk.get(tile,allow_network=False)

    def test_refresh_bypasses_reads_but_updates_the_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            tile={'id':'test','bbox':[42,-84,42.01,-83.99]}
            bodies=iter([{'elements':[{'type':'node','id':1}]},
                         {'elements':[{'type':'node','id':2}]}])
            cache=TileCache(directory,'https://example.test/api',transport=lambda query:next(bodies))
            cache.get(tile)
            body,hit=cache.get(tile,refresh=True)
            self.assertFalse(hit)
            self.assertEqual(cache.network_requests,2)
            self.assertEqual(cache.get(tile,allow_network=False),(body,True))

    def test_persistent_offline_replay_without_any_network(self):
        with tempfile.TemporaryDirectory() as directory:
            tile={'id':'test','bbox':[42,-84,42.01,-83.99]}
            body={'elements':[{'type':'node','id':1,'lat':42,'lon':-84}]}
            first=TileCache(directory,'https://example.test/api',transport=lambda query:body)
            self.assertEqual(first.get(tile),(body,False))
            def fail(query):
                self.fail('Offline replay made a network request')
            second=TileCache(directory,'https://example.test/api',transport=fail)
            self.assertEqual(second.get(tile,allow_network=False),(body,True))
            self.assertEqual(second.network_requests,0)

    def test_partial_error_responses_not_cached(self):
        with tempfile.TemporaryDirectory() as directory:
            cache=TileCache(directory,'https://example.test/api',transport=lambda query:{'elements':[],'remark':'runtime error: timed out'})
            with self.assertRaises(ValueError):
                cache.get({'id':'test','bbox':[42,-84,42.01,-83.99]})
            self.assertEqual(list(Path(directory).glob('*.json')),[])

    def test_grid_covers_exact_outer_extent_without_gaps(self):
        tiles=tiles_for_bbox([42,-84,42.05,-83.94])
        self.assertEqual(len(tiles),9)
        self.assertEqual(tiles[0]['bbox'][:2],[42,-84])
        self.assertEqual(tiles[-1]['bbox'][2:],[42.05,-83.94])
        for first,second in zip(tiles[:2],tiles[1:3]):
            self.assertEqual(first['bbox'][3],second['bbox'][1])

    def test_corrupted_cache_is_rejected_offline(self):
        with tempfile.TemporaryDirectory() as directory:
            tile={'id':'test','bbox':[42,-84,42.01,-83.99]}
            cache=TileCache(directory,'https://example.test/api',transport=lambda query:{'elements':[]})
            cache.get(tile)
            next(Path(directory).glob('*.json')).write_text('{}')
            with self.assertRaises(FileNotFoundError):
                cache.get(tile,allow_network=False)


if __name__=='__main__':
    unittest.main()
