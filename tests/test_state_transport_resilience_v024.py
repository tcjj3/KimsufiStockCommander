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
assert "api('/api/state/core'" in js
assert "api('/api/catalog/eco'" in js
assert "/api/catalog/products?family=" in js
assert "api('/api/pricing/eco'" in js
assert "api('/api/pricing/products'" in js
assert "api('/api/state','GET'" not in js
assert "if(!d?.runtime||!d?.settings)return;" in js
assert "product_catalog_snapshot = dict(self.product_catalogs)" in py
assert "atomic_write_json(self.product_catalog_path, product_catalog_snapshot)" in py

# light_snapshot must read the cached datacenter set rather than walking the
# full Eco/Bare Metal/VPS catalogs while a large refresh is being serialized.
class PoisonList(list):
    def __iter__(self):
        raise AssertionError("light snapshot rescanned a large catalog")

import tempfile
with tempfile.TemporaryDirectory() as td:
    app_root=Path(td); (app_root/"ui").mkdir()
    commander=mod.Commander(app_root,demo=True)
    commander.catalog=PoisonList([{"datacenters":["gra"]}])
    commander.product_catalogs={"vps":PoisonList([{"datacenters":["waw"]}])}
    commander._known_datacenters_cache=["bhs","gra","waw"]
    snap=commander.light_snapshot()
    assert snap["light"] is True
    assert snap["runtime"]["knownDatacenters"] == ["bhs","gra","waw"]

print("v0.25.3 split state transport regression: OK")
