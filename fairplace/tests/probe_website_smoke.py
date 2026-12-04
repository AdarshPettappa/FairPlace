"""Exercise the running website APIs and save a dated, credential-free report."""
from datetime import datetime, timezone
import argparse
import json
from pathlib import Path
import time
import urllib.parse
import urllib.request

BASE='http://127.0.0.1:5050'


def api(path,payload=None):
    request=urllib.request.Request(BASE+path,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(request,timeout=150) as response:
        return json.load(response)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--mode',choices=('drive','walk'),default='drive')
    args=parser.parse_args()
    report={'started_at':datetime.now(timezone.utc).isoformat(),'mode':args.mode,'checks':[]}
    filename='website-smoke.json' if args.mode=='drive' else 'website-smoke-walk.json'
    destination=Path(__file__).resolve().parents[1]/'data'/'diagnostics'/filename
    for label,query in [('example',None),('international','Oxford, United Kingdom'),('us','Ann Arbor, Michigan')]:
        started=time.perf_counter()
        row={'label':label,'query':query,'passed':False}
        print('START '+label,flush=True)
        try:
            if query:
                areas=api('/api/areas/search?'+urllib.parse.urlencode({'q':query}))['areas']
                area=next(a for a in areas if a['supported'] and a.get('country_code')==('gb' if label=='international' else 'us'))
                token=area['token']
            else:
                token='example'
            job=api('/api/analyses',{'area_token':token,'sites':3,'mode':args.mode,'equity':.5,'threshold':15})
            row['job_id']=job['id']
            last=None
            while time.perf_counter()-started<420:
                status=api('/api/analyses/'+job['id'])
                if status['message']!=last:
                    print(label+': '+status['message'],flush=True)
                    last=status['message']
                if status['status']=='complete':
                    result=api('/api/analyses/'+job['id']+'/results')
                    assert all(len(result['models'][name]['selected'])==3 for name in ('equity','median','greedy'))
                    assert result['before']['population']>0
                    row.update(passed=True,demand_points=len(result['demand']),
                        existing_sites=len(result['existing']),population_model=result.get('population_model','example'),
                        road_download=result.get('road_download'),warnings=result['warnings'])
                    for extension in ('csv','json'):
                        with urllib.request.urlopen(BASE+'/api/analyses/'+job['id']+'/results?format='+extension,timeout=30) as response:
                            assert response.status==200
                    row['exports_ok']=True
                    break
                if status['status'] in ('failed','cancelled'):
                    row['error']=status['message']
                    break
                time.sleep(1)
            else:
                row['error']='Smoke test stopped waiting after seven minutes; server job may still be active.'
        except Exception as exc:
            row['error']=f'{type(exc).__name__}: {exc}'
        row['seconds']=round(time.perf_counter()-started,3)
        report['checks'].append(row)
        destination.write_text(json.dumps(report,indent=2),encoding='utf-8')
        print('RESULT '+json.dumps({k:v for k,v in row.items() if k!='warnings'}),flush=True)
    report['completed_at']=datetime.now(timezone.utc).isoformat()
    destination.write_text(json.dumps(report,indent=2),encoding='utf-8')


if __name__=='__main__':main()
