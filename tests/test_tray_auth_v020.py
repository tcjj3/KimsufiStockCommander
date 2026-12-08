from pathlib import Path
import json

root=Path(__file__).resolve().parents[1]
ps=(root/'KimsufiTray.ps1').read_text(encoding='utf-8-sig')
cfg=json.loads((root/'KimsufiTray.json').read_text(encoding='utf-8'))
server=json.loads((root/'KimsufiServer.json').read_text(encoding='utf-8'))

assert cfg['apiTokenEnv']=='KSC_API_TOKEN'
assert 'Bearer $token' in ps
assert "Start-CommanderGetAsync '/api/state/core'" in ps
assert "Start-CommanderGetAsync '/api/state'" not in ps
assert "Properties['authRequired']" in ps
assert '已连接 · API 全权限' in ps
assert '已连接 · Read' not in ps
assert '需要 Admin' not in ps
assert 'function Show-AdminElevationDialog' not in ps
assert server['authEnabled'] is False
assert server['authTokenEnv']=='KSC_API_TOKEN'
assert 'readTokenEnv' not in server and 'adminTokenEnv' not in server
print('v0.25.6 Tray single-token auth tests: OK')
