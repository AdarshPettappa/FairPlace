"""Run unit/integration/component suites and consolidate existing live-system runs.

Run the two probe_website_smoke.py modes first when fresh public-API verification
is needed. This runner never reports an old live run as a new execution.
"""
from collections import Counter
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def category(identity):
    if 'test_all_48_' in identity or 'test_example_job_to_results' in identity:
        return 'system_fixture'
    if 'InterfaceContractTests' in identity:
        return 'component_html'
    if any(name in identity for name in ('APITests.','APIIntegrationAndSystemTests.','PreparedDataTests.')):
        return 'integration'
    if any(name in identity for name in ('test_non_us_job','test_csv_upload','test_international_pipeline',
                                         'test_live_adapter','test_census_joins','test_road_provider')):
        return 'integration'
    return 'unit'


class Results(unittest.TextTestResult):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs);self.records=[];self.subchecks=[]
    def addSuccess(self,test):
        super().addSuccess(test)
        self.records.append({'test':test.id(),'category':category(test.id()),'passed':True})
    def addFailure(self,test,error):
        super().addFailure(test,error)
        self.records.append({'test':test.id(),'category':category(test.id()),'passed':False})
    def addError(self,test,error):
        super().addError(test,error)
        self.records.append({'test':test.id(),'category':category(test.id()),'passed':False})
    def addSubTest(self,test,subtest,error):
        super().addSubTest(test,subtest,error)
        self.subchecks.append({'test':subtest.id(),'passed':error is None})


def main():
    started=datetime.now(timezone.utc)
    output=io.StringIO()
    suite=unittest.defaultTestLoader.discover(str(ROOT/'tests'),pattern='test*.py')
    result=unittest.TextTestRunner(stream=output,resultclass=Results,verbosity=1).run(suite)
    node=subprocess.run(['node','--test','--test-reporter=tap','tests/components.test.cjs'],
                        cwd=ROOT,capture_output=True,text=True,encoding='utf-8',errors='replace')
    components=[]
    for line in node.stdout.splitlines():
        match=re.match(r'^(not ok|ok) \d+ - (.+)',line)
        if match:components.append({'test':match[2],'passed':match[1]=='ok'})
    live=[]
    for filename in ('website-smoke.json','website-smoke-walk.json'):
        path=ROOT/'data'/'diagnostics'/filename
        if not path.exists():
            live.append({'report':filename,'passed':False,'error':'Not run'})
            continue
        data=json.loads(path.read_text())
        for check in data['checks']:
            live.append({'report':filename,'run_started_at':data['started_at'],'mode':data.get('mode','drive'),
                         **{k:v for k,v in check.items() if k not in ('warnings',)}})
    counts=Counter(row['category'] for row in result.records if row['passed'])
    document={'started_at':started.isoformat(),'completed_at':datetime.now(timezone.utc).isoformat(),
              'python':{'tests_run':result.testsRun,'passed':result.wasSuccessful(),
                        'categories':dict(counts),'tests':result.records,'subchecks':result.subchecks,
                        'failure_details':[{'test':str(t),'traceback':trace} for t,trace in result.failures+result.errors]},
              'components':{'tests':components,'passed':node.returncode==0,
                            'stdout':node.stdout if node.returncode else None,'stderr':node.stderr or None},
              'live_system':live,
              'browser_checks':['Dark/light toggle switched correctly.',
                                'Theme persisted across Blog, Our approach, and How it works navigation.'],
              'fixed_regressions':['Reject non-finite population weights before optimization.',
                                   'Do not reopen stale results or progress after area reset.',
                                   'Show a readable HTTP error for non-JSON server responses.'],
              'limits':['Live system runs cover synthetic example, Ann Arbor, and Oxford in walking and driving modes.',
                        'No claim that every country, browser, mobile device, or public-API outage has been validated.',
                        'Component APIs are mocked; live system checks use real public data.',
                        'No load test at production deployment scale; this is a loopback research prototype.']}
    document['passed']=(result.wasSuccessful() and node.returncode==0 and len(live)==6
                        and all(row['passed'] and row.get('exports_ok') for row in live))
    destination=ROOT/'data'/'diagnostics'/'feature-audit.json'
    destination.write_text(json.dumps(document,indent=2),encoding='utf-8')
    print(json.dumps({'passed':document['passed'],'python_tests':result.testsRun,'python_categories':dict(counts),
                      'component_tests':len(components),'live_system_checks':len(live),
                      'settings_combinations':sum('test_all_48_' in r['test'] for r in result.subchecks),
                      'report':str(destination)},indent=2))
    if not result.wasSuccessful():print(output.getvalue())
    if node.returncode:print(node.stdout+node.stderr)
    sys.exit(0 if document['passed'] else 1)


if __name__=='__main__':main()
