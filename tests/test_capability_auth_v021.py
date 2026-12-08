import json, threading, urllib.request, urllib.error, tempfile
from pathlib import Path
from http.server import ThreadingHTTPServer
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from KimsufiStockCommander import Handler

class FakeCommander:
    def __init__(self,root):
        self.ui=Path(root)/'ui';self.ui.mkdir(parents=True,exist_ok=True);(self.ui/'index.html').write_text('ok',encoding='utf-8');self.notification_history=[]
        self.settings={}
    def health_status(self):return {'ok':True,'secretMetric':7}
    def snapshot(self):return {'secretState':'readable'}
    def update_settings(self,p):self.settings.update(p);return dict(self.settings)
    def strategy_replay(self,p):return {'replay':True}

def req(base,path,token=None,method='GET',payload=None):
    data=None
    if payload is not None:data=json.dumps(payload).encode()
    r=urllib.request.Request(base+path,data=data,method=method)
    if data is not None:r.add_header('Content-Type','application/json')
    if token:r.add_header('Authorization','Bearer '+token)
    try:
        with urllib.request.urlopen(r,timeout=3) as x:return x.status,json.loads(x.read().decode())
    except urllib.error.HTTPError as e:return e.code,json.loads(e.read().decode())

def main():
    token='T'*32
    with tempfile.TemporaryDirectory() as td:
        Handler.commander=FakeCommander(td)
        Handler.auth_enabled=True
        Handler.read_token=''
        Handler.admin_token=''
        Handler.legacy_token=token
        Handler.auth_mode='single-full-control'
        Handler.auth_config_requested=True
        Handler.configured_credential_sources=('KSC_API_TOKEN',)
        srv=ThreadingHTTPServer(('127.0.0.1',0),Handler);threading.Thread(target=srv.serve_forever,daemon=True).start()
        base=f'http://127.0.0.1:{srv.server_address[1]}'
        try:
            c,h=req(base,'/api/health')
            assert c==200 and h['authRequired'] is True and h['authenticated'] is False
            assert h['configuredCredentialSources']==['KSC_API_TOKEN']
            c,a=req(base,'/api/auth/check',token)
            assert c==200 and a['role']=='admin' and 'settings:write' in a['capabilities']
            c,x=req(base,'/api/state',token);assert c==200 and x['secretState']=='readable'
            c,x=req(base,'/api/settings',None,'POST',{'country':'IE'});assert c==401
            c,x=req(base,'/api/settings',token,'POST',{'country':'IE'});assert c==200
            c,x=req(base,'/api/settings',token,'POST',{'autoOrderArmed':True});assert c==200
        finally:srv.shutdown();srv.server_close()

    print('v0.25.6 single full-control token HTTP tests: OK')

if __name__=='__main__':main()
