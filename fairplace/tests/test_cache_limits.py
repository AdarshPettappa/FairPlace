from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cache_limits import mark_used, trim_cache, write_entry, expiry_for, entry_is_fresh
from road_cache import TileCache
from prepared_data import save_prepared, read_prepared


class CacheLimitTests(unittest.TestCase):
    def test_expiry_jitter_bounds_and_legacy_entries(self):
        for jitter in (0, 1800, 3600):
            with patch('cache_limits.random.uniform', return_value=jitter):
                expiry = expiry_for(100000, 86400)
            self.assertEqual(expiry, 100000+86400-jitter)
            stored = {'created_at':100000, 'expires_at':expiry}
            self.assertTrue(entry_is_fresh(stored,'created_at',86400,expiry-1))
            self.assertFalse(entry_is_fresh(stored,'created_at',86400,expiry))
        self.assertTrue(entry_is_fresh({'created_at':100000},'created_at',86400,186399))
        self.assertFalse(entry_is_fresh({'created_at':100000},'created_at',86400,186400))

    def test_individual_road_and_prepared_expiries_persist_across_reads(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache = TileCache(root/'roads','https://example.test', transport=lambda q:{'elements':[]})
            tiles = [{'id':str(i),'bbox':[42+i*.01,-84,42+(i+1)*.01,-83.99]} for i in range(2)]
            with patch('cache_limits.random.uniform', side_effect=[0,3600]):
                for tile in tiles:
                    cache.get(tile)
            entries = [json.loads(p.read_text()) for p in (root/'roads').glob('*.json')]
            durations = sorted(round(e['expires_at']-e['fetched_at']) for e in entries)
            self.assertEqual(durations,[82800,86400])
            area = {'id':'one','bbox':[42,-84,42.1,-83.9]}
            with patch('cache_limits.random.uniform', return_value=1800):
                save_prepared(area,'drive',{'matrix':[[1]]},root/'prepared')
            path = next((root/'prepared').glob('*.json'))
            before = json.loads(path.read_text())
            self.assertEqual(before['expires_at']-before['created_at'],84600)
            with patch('cache_limits.random.uniform', side_effect=AssertionError('Read redrew jitter')):
                for tile in tiles:
                    self.assertTrue(cache.get(tile,allow_network=False)[1])
                self.assertIsNotNone(read_prepared(area,'drive',root/'prepared'))
            self.assertEqual(json.loads(path.read_text())['expires_at'],before['expires_at'])
            with patch('prepared_data.time.time', return_value=before['expires_at']):
                self.assertIsNone(read_prepared(area,'drive',root/'prepared'))

    def test_recently_used_entry_survives_eviction(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_entry(root/'a.json', 'a'*10, 20)
            write_entry(root/'b.json', 'b'*10, 20)
            os.utime(root/'a.json', (1,1))
            os.utime(root/'b.json', (2,2))
            mark_used(root/'a.json')
            write_entry(root/'c.json', 'c'*10, 20)
            self.assertTrue((root/'a.json').exists())
            self.assertFalse((root/'b.json').exists())
            self.assertEqual(trim_cache(root, 20), 20)

    def test_oversized_entry_does_not_flush_other_entries(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_entry(root/'keep.json', 'a'*10, 20)
            self.assertFalse(write_entry(root/'large.json', 'b'*21, 20))
            self.assertEqual([p.name for p in root.iterdir()], ['keep.json'])

    def test_parallel_writes_stay_bounded_and_leave_other_directories_alone(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'other').mkdir()
            (root/'other'/'preserve.json').write_text('x'*100)
            (root/'preserve.txt').write_text('x'*100)
            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(lambda i: write_entry(root/f'{i}.json', 'x'*10, 40), range(20)))
            self.assertLessEqual(sum(p.stat().st_size for p in root.glob('*.json')), 40)
            self.assertEqual(list(root.glob('*.tmp')), [])
            self.assertTrue((root/'other'/'preserve.json').exists())
            self.assertTrue((root/'preserve.txt').exists())

    def test_road_cache_limit_and_reads_do_not_extend_ttl(self):
        with tempfile.TemporaryDirectory() as directory:
            tile = {'id':'one','bbox':[42,-84,42.01,-83.99]}
            cache = TileCache(directory,'https://example.test', transport=lambda q:{'elements':[]}, max_bytes=1000)
            cache.get(tile)
            path = next(Path(directory).glob('*.json'))
            fetched = json.loads(path.read_text())['fetched_at']
            os.utime(path, (1,1))
            cache.get(tile, allow_network=False)
            self.assertGreater(path.stat().st_mtime, 1)
            self.assertEqual(json.loads(path.read_text())['fetched_at'], fetched)
            with patch('road_cache.time.time', return_value=fetched+86401):
                with self.assertRaises(FileNotFoundError):
                    cache.get(tile, allow_network=False)
            tiny = TileCache(directory,'https://example.test', transport=lambda q:{'elements':[]}, max_bytes=1)
            body, hit = tiny.get(tile)
            self.assertEqual(body, {'elements':[]})
            self.assertFalse(hit)
            self.assertEqual(list(Path(directory).glob('*.json')), [])

    def test_prepared_cache_uses_limit_without_extending_ttl(self):
        with tempfile.TemporaryDirectory() as directory:
            area = {'id':'one','bbox':[42,-84,42.1,-83.9]}
            save_prepared(area,'drive',{'matrix':[[1]]}, directory)
            path = next(Path(directory).glob('*.json'))
            created = json.loads(path.read_text())['created_at']
            os.utime(path, (1,1))
            self.assertIsNotNone(read_prepared(area,'drive',directory))
            self.assertGreater(path.stat().st_mtime,1)
            with patch('prepared_data.time.time', return_value=created+86401):
                self.assertIsNone(read_prepared(area,'drive',directory))
            with patch('prepared_data.MAX_BYTES',1):
                save_prepared(area,'drive',{'matrix':[[1]]},directory)
                self.assertEqual(list(Path(directory).glob('*.json')), [])


if __name__ == '__main__':
    unittest.main()
