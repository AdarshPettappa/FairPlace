"""Measure two different plans against the same prepared Ann Arbor snapshot."""
from datetime import datetime, timezone
import json
from pathlib import Path
import time
import urllib.request

BASE='http://127.0.0.1:5050'


def api(path,payload=None):
    request=urllib.request.Request(BASE+path,data=json.dumps(payload).encode() if payload is not None else None,
                                   headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(request,timeout=30) as response:
        return json.load(response)


if __name__=='__main__':
    area=api('/api/areas/search?q=Ann%20Arbor%2C%20Michigan')['areas'][0]
    results=[]
    for sites,equity in [(3,.5),(2,1.0)]:
        started=time.perf_counter()
        job=api('/api/analyses',{'area_token':area['token'],'sites':sites,'mode':'drive','equity':equity,'threshold':15})
        deadline=time.monotonic()+30
        while time.monotonic()<deadline:
            status=api('/api/analyses/'+job['id'])
            if status['status']=='complete':
                break
            if status['status']=='failed':
                raise RuntimeError(status['message'])
            time.sleep(.1)
        else:
            raise RuntimeError('Analysis exceeded the warm-run test limit')
        result=api('/api/analyses/'+job['id']+'/results')
        assert result['preparation']['cache_hit'], 'Expected a previously prepared area'
        assert result['road_download']['network_requests']==0
        record={'sites':sites,'equity':equity,'api_wall_seconds':round(time.perf_counter()-started,3),
                'server_analysis_seconds':result['analysis_seconds'],'prepared_cache_hit':True,
                'road_network_requests':result['road_download']['network_requests'],
                'existing_sites':len(result['existing'])}
        results.append(record)
        print(json.dumps(record),flush=True)
    destination=Path(__file__).resolve().parents[1]/'data'/'diagnostics'/'prepared-analysis-timing.json'
    destination.parent.mkdir(parents=True,exist_ok=True)
    destination.write_text(json.dumps({'checked_at':datetime.now(timezone.utc).isoformat(),'results':results},indent=2),encoding='utf-8')
