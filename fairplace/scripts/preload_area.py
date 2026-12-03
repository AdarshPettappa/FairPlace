"""Prepare an area before a demonstration, using the running local server.

python scripts/preload_area.py "Ann Arbor, Michigan" --mode drive
The Census key stays in the server's environment, never this command.
"""
import argparse
import json
import time
import urllib.parse
import urllib.request


def api(path,payload=None):
    request=urllib.request.Request('http://127.0.0.1:5050'+path,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(request,timeout=120) as response:
        return json.load(response)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('area',nargs='?',default='Ann Arbor, Michigan')
    parser.add_argument('--mode',choices=['drive','walk'],default='drive')
    args=parser.parse_args()
    areas=api('/api/areas/search?q='+urllib.parse.quote(args.area))['areas']
    area=next((a for a in areas if a['supported']),None)
    if not area:
        raise SystemExit('No supported area boundary found.')
    print('Preparing '+area['name']+' ('+args.mode+')',flush=True)
    job=api('/api/preparations',{'area_token':area['token'],'mode':args.mode})
    previous=None
    deadline=time.monotonic()+720
    while time.monotonic()<deadline:
        status=api('/api/analyses/'+job['id'])
        if status['message']!=previous:
            print(status['message'],flush=True)
            previous=status['message']
        if status['status']=='complete':
            break
        if status['status'] in ('failed','cancelled'):
            raise SystemExit(1)
        time.sleep(1.5)
    else:
        raise SystemExit('Preparation is still running; check the website for progress.')
