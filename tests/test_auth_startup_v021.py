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

def make_root(td, legacy_aliases=False):
    dst=Path(td)/'ksc';dst.mkdir()
    shutil.copy2(ROOT/'KimsufiStockCommander.py',dst/'KimsufiStockCommander.py')
    shutil.copytree(ROOT/'ui',dst/'ui')
    cfg={'authEnabled':True,'authTokenEnv':'KSC_API_TOKEN'}
    if legacy_aliases:
        cfg.update({'readTokenEnv':'KSC_READ_TOKEN','adminTokenEnv':'KSC_ADMIN_TOKEN'})
    (dst/'KimsufiServer.json').write_text(json.dumps(cfg),encoding='utf-8')
    return dst

def start_case(td,tokens,legacy_aliases=False):
    root=make_root(td,legacy_aliases=legacy_aliases);port=free_port();env=os.environ.copy();env['LOCALAPPDATA']=str(Path(td)/'local')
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
    # authEnabled=true but no configured credential => trusted/no-auth full access.
    with tempfile.TemporaryDirectory() as td:
        proc,base,h=start_case(td,{})
        try:
            assert h['authRequired'] is False,h
            assert h['authConfigRequested'] is True,h
            assert h['configuredCredentialSources']==[],h
        finally:stop(proc)

    # Critical v0.25.6 rule: stale legacy variables are ignored by new configs.
    with tempfile.TemporaryDirectory() as td:
        proc,base,h=start_case(td,{'KSC_READ_TOKEN':'R'*32,'KSC_ADMIN_TOKEN':'A'*32})
        try:
            assert h['authRequired'] is False,h
            assert h['configuredCredentialSources']==[],h
        finally:stop(proc)

    # New single-token configuration.
    with tempfile.TemporaryDirectory() as td:
        token='L'*32;proc,base,h=start_case(td,{'KSC_API_TOKEN':token})
        try:
            assert h['authRequired'] is True,h
            assert h['configuredCredentialSources']==['KSC_API_TOKEN'],h
            c,a=request(base+'/api/auth/check',token)
            assert c==200 and a['role']=='admin' and a['authMode']=='single-full-control',a
            c,w=request(base+'/api/settings',token,'POST',{'country':'IE'});assert c==200,w
        finally:stop(proc)

    # Explicit old config names remain backward compatible.
    with tempfile.TemporaryDirectory() as td:
        read='R'*32;admin='A'*32
        proc,base,h=start_case(td,{'KSC_READ_TOKEN':read,'KSC_ADMIN_TOKEN':admin},legacy_aliases=True)
        try:
            assert h['authRequired'] is True,h
            assert set(h['configuredCredentialSources'])=={'KSC_READ_TOKEN','KSC_ADMIN_TOKEN'},h
            for token in (read,admin):
                c,a=request(base+'/api/auth/check',token)
                assert c==200 and a['role']=='admin' and a['adminAvailable'] is True,a
        finally:stop(proc)

    print('v0.25.6 auth single-boundary startup integration: OK')

if __name__=='__main__':main()
