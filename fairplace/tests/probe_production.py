"""Real Waitress restart check on loopback; no paid APIs or live data requests."""
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from job_store import JobStore
from providers import example_area
from itsdangerous import URLSafeSerializer


def request(base,path,payload=None,headers=None):
    req=urllib.request.Request(base+path,data=json.dumps(payload).encode() if payload is not None else None,
                              headers={'Content-Type':'application/json',**(headers or {})})
    try:
        with urllib.request.urlopen(req,timeout=10) as response:return response.status,json.load(response),dict(response.headers)
    except urllib.error.HTTPError as exc:return exc.code,json.load(exc),dict(exc.headers)


def wait_complete(base,identity):
    deadline=time.monotonic()+30
    while time.monotonic()<deadline:
        code,row,_=request(base,'/api/analyses/'+identity)
        if row.get('status')=='complete':return
        if row.get('status')=='failed':raise AssertionError(row['message'])
        time.sleep(.1)
    raise AssertionError('Analysis did not complete')


def main():
    with tempfile.TemporaryDirectory(prefix='fairplace-production-') as directory:
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        base=f'http://127.0.0.1:{port}'
        secret=secrets.token_urlsafe(48)
        env={**os.environ,'FAIRPLACE_ENV':'production','FAIRPLACE_ALLOWED_HOSTS':'127.0.0.1',
             'FAIRPLACE_SECRET':secret,'FAIRPLACE_DATA_DIR':directory,'FAIRPLACE_REQUIRE_HTTPS':'0',
             'HOST':'127.0.0.1','PORT':str(port)}
        for name in ('FAIRPLACE_TRUSTED_PROXY','FAIRPLACE_PROXY_COUNT','FAIRPLACE_PRIVATE_INGRESS','CENSUS_API_KEY'):
            env.pop(name,None)
        inputs={'settings':{'mode':'drive','sites':3,'equity':.5,'threshold':15,'example':True},'area':example_area()}
        JobStore(Path(directory)/'jobs.sqlite3')['interrupted']={'id':'interrupted','kind':'analysis',
            'status':'running','inputs':inputs,'stage':'routing','message':'Simulated interrupted task'}
        token=URLSafeSerializer(secret,salt='area').dumps(example_area())
        log_path=Path(directory)/'server.log'
        process=None
        with log_path.open('ab') as log:
            def launch():
                proc=subprocess.Popen([sys.executable,'serve.py'],cwd=ROOT,env=env,stdout=log,stderr=log)
                deadline=time.monotonic()+15
                while time.monotonic()<deadline:
                    if proc.poll() is not None:raise AssertionError('Production server exited; inspect the smoke log')
                    try:
                        code,health,_=request(base,'/api/health')
                        if code==200:
                            assert health['persistent_jobs'] and health['request_limits']
                            return proc
                    except (OSError,urllib.error.URLError):pass
                    time.sleep(.1)
                proc.terminate();proc.wait(timeout=10)
                raise AssertionError('Production server did not become ready')
            try:
                process=launch();wait_complete(base,'interrupted')
                code,row,_=request(base,'/api/analyses',{'area_token':'example','sites':2})
                assert code==202,row
                identity=row['id'];wait_complete(base,identity)
                code,before,_=request(base,'/api/analyses/'+identity+'/results');assert code==200
                assert request(base,'/api/services/preview',{'area_token':token})[0]==200
                process.terminate();process.wait(timeout=10);process=launch()
                code,after,_=request(base,'/api/analyses/'+identity+'/results');assert code==200 and before==after
                assert request(base,'/api/services/preview',{'area_token':token})[0]==200
                assert request(base,'/api/health',headers={'Host':'evil.example'})[0]==403
                assert request(base,'/api/analyses',{'area_token':'example'},headers={'Origin':'https://evil.example'})[0]==403
                for i in range(6):
                    assert request(base,'/api/areas/search?q=x',headers={'X-Forwarded-For':f'192.0.2.{i}'})[0]==400
                code,_,headers=request(base,'/api/areas/search?q=x')
                assert code==429 and int(headers['Retry-After'])>0
                process.terminate();process.wait(timeout=10)
                env.update(FAIRPLACE_REQUIRE_HTTPS='1',FAIRPLACE_TRUSTED_PROXY='127.0.0.1',FAIRPLACE_PROXY_COUNT='1')
                process=launch()
                proxy_headers={'X-Forwarded-Proto':'https','X-Forwarded-For':'198.51.100.1'}
                assert request(base,'/api/areas/example')[0]==400
                code,_,headers=request(base,'/api/areas/example',headers=proxy_headers)
                assert code==200 and 'max-age' in headers['Strict-Transport-Security']
                assert request(base,'/api/health',headers={**proxy_headers,'X-Forwarded-Host':'evil.example'})[0]==403
                for _ in range(6):assert request(base,'/api/areas/search?q=x',headers=proxy_headers)[0]==400
                assert request(base,'/api/areas/search?q=x',headers=proxy_headers)[0]==429
                assert request(base,'/api/areas/search?q=x',headers={**proxy_headers,'X-Forwarded-For':'198.51.100.2'})[0]==400
                print('PASS: real Waitress startup, interrupted-job recovery, API analysis, persisted results after restart, stable signed tokens, host/origin rejection, rate limiting, and trusted-proxy HTTPS/client-IP handling.')
            finally:
                if process and process.poll() is None:process.terminate();process.wait(timeout=10)


if __name__=='__main__':main()
