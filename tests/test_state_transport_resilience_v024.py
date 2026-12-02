from pathlib import Path
import importlib.util
import sys

root=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("ksc_state_transport_v024",root/"KimsufiStockCommander.py")
mod=importlib.util.module_from_spec(spec);sys.modules[spec.name]=mod;spec.loader.exec_module(mod)

py=(root/"KimsufiStockCommander.py").read_text(encoding="utf-8")
js=(root/"ui"/"app.js").read_text(encoding="utf-8")

assert "except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):" in py
assert "r.json().catch(()=>({}))" not in js
assert "return {ok:false,error:e,status:r.status}" in js
assert "assertStatePayload" in js
assert "状态接口响应缺少 settings" in js
assert "const stateTimeoutMs=useLight?12000:30000;" in js
assert "if(!d?.runtime||!d?.settings)return;" in js
print("v0.24 state transport abort resilience regression: OK")
