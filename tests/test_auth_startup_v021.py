import json, os, shutil, socket, subprocess, sys, tempfile, time, urllib.request, urllib.error
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

def free_port():
    s=socket.socket();s.bind(('127.0.0.1',0));p=s.getsockname()[1];s.close();return p

def request(url,token=None,method='GET',payload=None):
    data=json.dumps(payload).encode() if payload is not None else None
    r=urllib.request.Request(url,data=data,method=method)
    if data:r.add_header('Content-Type','application/json')
    if token:r.add_header('Authorization','Bearer '+token)
    try:
        with urllib.request.urlopen(r,timeout=3) as x:return x.status,json.loads(x.read().decode())
    except urllib.error.HTTPError as e:return e.code,json.loads(e.read().decode())

def make_root(td):
    dst=Path(td)/'ksc';dst.mkdir()
    shutil.copy2(ROOT/'KimsufiStockCommander.py',dst/'KimsufiStockCommander.py')
    shutil.copytree(ROOT/'ui',dst/'ui')
    (dst/'KimsufiServer.json').write_text(json.dumps({
        'authEnabled':True,
        'readTokenEnv':'KSC_READ_TOKEN',
        'adminTokenEnv':'KSC_ADMIN_TOKEN',
        'authTokenEnv':'KSC_API_TOKEN',
    }),encoding='utf-8')
    return dst

def start_case(td,tokens):
    root=make_root(td);port=free_port();env=os.environ.copy();env['LOCALAPPDATA']=str(Path(td)/'local')
    for name in ('KSC_READ_TOKEN','KSC_ADMIN_TOKEN','KSC_API_TOKEN'):env.pop(name,None)
    env.update(tokens)
    proc=subprocess.Popen(
        [sys.executable,str(root/'KimsufiStockCommander.py'),'--demo','--host','127.0.0.1','--port',str(port)],
        env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,
    )
    base=f'http://127.0.0.1:{port}'
    for _ in range(80):
        if proc.poll() is not None:
            out,err=proc.communicate(timeout=2)
            raise AssertionError(f'server exited rc={proc.returncode}\nstdout={out}\nstderr={err}')
        try:
            c,h=request(base+'/api/health')
            if c==200:return proc,base,h
        except Exception:
            time.sleep(.1)
    proc.terminate();proc.wait(timeout=5)
    raise AssertionError('server did not start')

def stop(proc):
    proc.terminate()
    try:proc.wait(timeout=5)
    except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=5)

def main():
    # authEnabled=true but no credentials means trusted/no-auth full access.
    with tempfile.TemporaryDirectory() as td:
        proc,base,h=start_case(td,{})
        try:
            assert h['authRequired'] is False,h
            c,s=request(base+'/api/state');assert c==200 and 'catalog' in s
            c,w=request(base+'/api/settings',method='POST',payload={'country':'IE'});assert c==200,w
        finally:stop(proc)

    # No Admin token => Read token is the single full-control token.
    with tempfile.TemporaryDirectory() as td:
        token='R'*32;proc,base,h=start_case(td,{'KSC_READ_TOKEN':token})
        try:
            assert h['authRequired'] is True,h
            c,a=request(base+'/api/auth/check',token)
            assert c==200 and a['role']=='admin' and a['adminAvailable'] is True and a['authMode']=='legacy-single',a
            c,w=request(base+'/api/settings',token,'POST',{'country':'IE'});assert c==200,w
        finally:stop(proc)

    # If Read is absent, legacy KSC_API_TOKEN takes its place; without Admin it
    # therefore also becomes the single full-control token.
    with tempfile.TemporaryDirectory() as td:
        token='L'*32;proc,base,h=start_case(td,{'KSC_API_TOKEN':token})
        try:
            c,a=request(base+'/api/auth/check',token)
            assert c==200 and a['role']=='admin' and a['authMode']=='legacy-single',a
            c,w=request(base+'/api/settings',token,'POST',{'country':'IE'});assert c==200,w
        finally:stop(proc)

    # Admin present enables the only real split. If Read is missing, API token
    # is the Read credential and Admin remains the elevation credential.
    with tempfile.TemporaryDirectory() as td:
        read='L'*32;admin='A'*32;proc,base,h=start_case(td,{'KSC_API_TOKEN':read,'KSC_ADMIN_TOKEN':admin})
        try:
            c,a=request(base+'/api/auth/check',read)
            assert c==200 and a['role']=='read' and a['adminAvailable'] is True and a['authMode']=='read-admin',a
            c,e=request(base+'/api/settings',read,'POST',{'country':'IE'})
            assert c==403 and e['error']=='admin_required' and e['adminAvailable'] is True,e
            c,a2=request(base+'/api/auth/check',admin);assert c==200 and a2['role']=='admin',a2
            c,w=request(base+'/api/settings',admin,'POST',{'country':'IE'});assert c==200,w
        finally:stop(proc)

    # Equal Read/Admin values collapse to one full-control token instead of
    # pretending to provide separation or refusing startup.
    with tempfile.TemporaryDirectory() as td:
        token='S'*32;proc,base,h=start_case(td,{'KSC_READ_TOKEN':token,'KSC_ADMIN_TOKEN':token})
        try:
            c,a=request(base+'/api/auth/check',token)
            assert c==200 and a['role']=='admin' and a['authMode']=='legacy-single',a
        finally:stop(proc)

    print('v0.21 auth fallback/full-access integration: OK')

if __name__=='__main__':main()
