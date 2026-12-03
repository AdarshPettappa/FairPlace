"""Live, source-labelled international pilot; no Census credential required."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from providers import search, live_dataset
from optimizer import solve

ROOT=Path(__file__).resolve().parents[1]


def main():
    report={'started_at':datetime.now(timezone.utc).isoformat(),'query':'Oxford, United Kingdom',
            'stages':[],'passed':False}
    destination=ROOT/'data'/'diagnostics'/'international-oxford.json'
    started=time.perf_counter()
    def progress(stage,message):
        report['stages'].append({'stage':stage,'message':message,'seconds':round(time.perf_counter()-started,3)})
        print(stage+': '+message,flush=True)
    try:
        areas=search(report['query'])
        area=next(a for a in areas if a.get('country_code')=='gb' and a['supported'])
        report['area']={k:v for k,v in area.items() if k!='geometry'}
        dataset=live_dataset(area,'drive',progress)
        p=min(3,len(dataset['candidates']))
        result=solve(dataset['matrix'],dataset['baseline'],dataset['demand'],p,.5,15)
        report.update(passed=True,population_model=dataset['population_model'],
            population_metadata=dataset['population_metadata'], demand_points=len(dataset['demand']),
            population=sum(d['population'] for d in dataset['demand']),
            candidate_sites=len(dataset['candidates']), existing_sites=len(dataset['existing']),
            existing_names=[s['name'] for s in dataset['existing']],road_download=dataset['road_download'],
            before=result['before'],after=result['models']['equity']['metrics'],
            sources=dataset['sources'],warnings=dataset['warnings'],site_budget=p)
    except Exception as exc:
        report['error']=f'{type(exc).__name__}: {exc}'
        print(report['error'],flush=True)
    report['wall_seconds']=round(time.perf_counter()-started,3)
    report['completed_at']=datetime.now(timezone.utc).isoformat()
    destination.write_text(json.dumps(report,indent=2),encoding='utf-8')
    print('SUMMARY '+json.dumps({k:v for k,v in report.items() if k not in ('stages','sources','warnings')}),flush=True)


if __name__=='__main__':main()
