from pathlib import Path
import json

root=Path(__file__).resolve().parents[1]
py=(root/'KimsufiStockCommander.py').read_text(encoding='utf-8')
cfg=json.loads((root/'KimsufiServer.json').read_text(encoding='utf-8'))

assert 'hmac.compare_digest' in py and 'minimum 24 characters' in py
assert 'single-full-control' in py and 'KSC_API_TOKEN' in py
assert '"readTokenEnv": str(raw.get("readTokenEnv", "") or "").strip()' in py
assert '"adminTokenEnv": str(raw.get("adminTokenEnv", "") or "").strip()' in py
assert 'configuredCredentialSources' in py
assert 'API auth requested by config:' in py
assert cfg['authEnabled'] is False
assert cfg['authTokenEnv']=='KSC_API_TOKEN'
assert 'readTokenEnv' not in cfg and 'adminTokenEnv' not in cfg
print('v0.25.6 server auth single-boundary config tests: OK')
