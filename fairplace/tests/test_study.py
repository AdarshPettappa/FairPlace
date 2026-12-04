from pathlib import Path
import sys
import unittest
import json
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from study import catalog, best, perturb, pareto_indices, screened_dataset, np
from optimizer import solve, metrics


class StudyTests(unittest.TestCase):
    def test_walking_correction_preserves_study_scope_and_original_archive(self):
        directory=Path(__file__).resolve().parents[1]/'data/studies/dearborn'
        old=json.loads((directory/'revisions/before-walking-correction/walk-snapshot.json').read_text())
        new=json.loads((directory/'walk-snapshot.json').read_text())
        for field in ('demand','candidates','existing','area'):
            self.assertEqual(old[field],new[field])
        self.assertEqual(sum(d['population'] for d in new['demand']),107423)
        self.assertTrue(any(min(row+[baseline])>=240 for row,baseline in zip(old['matrix'],old['baseline'])))
        self.assertTrue(all(min(row+[baseline])<240 for row,baseline in zip(new['matrix'],new['baseline'])))
        import hashlib
        self.assertEqual(hashlib.sha256((directory/'walk-road-elements.json.gz').read_bytes()).hexdigest(),
                         new['study']['road_elements_sha256'])
        self.assertEqual((directory/'drive-snapshot.json').read_bytes(),
                         (directory/'revisions/before-walking-correction/drive-snapshot.json').read_bytes())
    def test_generated_research_report_and_download_routes(self):
        from app import app
        with app.test_client() as client:
            for filename in ('','tradeoffs.png','stability.png','comparison-maps.png',
                             'nominal.csv','robustness.csv','sensitivities.csv','results.json'):
                response=client.get('/research/dearborn/'+filename)
                self.assertEqual(response.status_code,200,filename)
                response.close()
            self.assertEqual(client.get('/research/dearborn/../../.env').status_code,404)
            blog=client.get('/blog')
            self.assertIn(b'/research/dearborn/',blog.data)
            blog.close()
        result=json.loads((Path(__file__).resolve().parents[1]/'data/studies/dearborn/results/results.json').read_text())
        self.assertEqual(len(result['nominal']),56)
        self.assertEqual(len(result['robustness']),120)
        self.assertTrue(all(r['replicates']==50 for r in result['robustness']))

    def test_source_screening_rebuilds_baseline_without_modifying_raw_snapshot(self):
        raw={'existing':[{'id':'study-pantry'},{'id':'osm-warehouse'}],
             'existing_matrix':[[10,1],[12,2]], 'baseline':[1,2]}
        data=screened_dataset(raw)
        self.assertEqual(data['baseline'],[10,12])
        self.assertEqual(data['existing_matrix'],[[10],[12]])
        self.assertEqual(raw['baseline'],[1,2])
        self.assertEqual(len(data['excluded_unconfirmed_services']),1)
    def test_vectorized_catalog_matches_independent_optimizer(self):
        rng = np.random.default_rng(19)
        for p in (1,2,3):
            matrix = rng.uniform(1,30,(7,5)).tolist()
            existing = rng.uniform(5,40,7).tolist()
            demand = [{'population':float(w)} for w in [1,2,7,11,15,30,91]]
            table = catalog(matrix,existing,demand,p)
            for eq in (0,.25,.5,.75,1):
                selected,score = best(table,eq)
                reference = solve(matrix,existing,demand,p,eq,15)['models']['equity']
                self.assertEqual(list(selected),reference['selected'])
                self.assertAlmostEqual(score,(1-eq)*reference['metrics']['mean']+eq*reference['metrics']['cvar90'])
            for i,times in enumerate(table['times']):
                self.assertAlmostEqual(table['cvar90'][i],metrics(times,demand,15)['cvar90'])

    def test_perturbations_preserve_population_and_unreachable_routes(self):
        data={'demand':[{'population':10},{'population':90}],
              'matrix':[[1,240],[5,8]], 'existing_matrix':[[240,10],[20,240]]}
        first = perturb(data,np.random.default_rng(598))
        second = perturb(data,np.random.default_rng(598))
        self.assertTrue(np.array_equal(first[0],second[0]))
        self.assertAlmostEqual(sum(d['population'] for d in first[2]),100)
        self.assertEqual(first[0][0,1],240)
        self.assertEqual(data['demand'][0]['population'],10)
        self.assertTrue((first[0]>=0).all())

    def test_pareto_keeps_tradeoffs_and_duplicates(self):
        rows=[{'mean':a,'cvar90':b} for a,b in [(1,4),(2,3),(3,5),(1,4)]]
        self.assertEqual(pareto_indices(rows),[0,1,3])

    def test_rejects_invalid_catalog(self):
        with self.assertRaises(ValueError):
            catalog([[1]], [2], [{'population':-1}], 1)


if __name__=='__main__': unittest.main()
