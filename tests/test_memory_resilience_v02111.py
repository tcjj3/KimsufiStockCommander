from pathlib import Path

root = Path(__file__).resolve().parents[1]
py = (root / "KimsufiStockCommander.py").read_text(encoding="utf-8-sig")
js = (root / "ui" / "app.js").read_text(encoding="utf-8")
ps = (root / "start-live.ps1").read_text(encoding="utf-8-sig")

assert 'APP_VERSION = "0.25.8-dev"' in py
assert 'PYTHON_BITS = struct.calcsize("P") * 8' in py
assert 'json.JSONEncoder(ensure_ascii=False, separators=(",", ":"))' in py
assert 'for chunk in encoder.iterencode(obj):' in py
assert '"Connection", "close"' in py
assert 'def light_snapshot(self)' in py
assert 'qs.get("light")' in py
assert 'self.commander.light_snapshot() if light else self.commander.snapshot()' in py
assert 'def _mark_memory_fault' in py
assert 'self.settings["autoOrderArmed"] = False' in py
assert 'self.snapshot_cache = None' in py
assert 'stockHistoryCacheEntries' in py
assert 'return self._stock_history_cache' in py
assert "api('/api/state/core'" in js
assert 'const ecoChanged=' in js and 'const productsChanged=' in js
assert '32-bit Python' in js
assert '-3-64' in ps
assert '"-d", datacenter,' in py
assert '"--datacenter", datacenter,' not in py
print("v0.21.11 memory resilience regression: OK")

# Behavioral check: MemoryError must fail closed and free the heavyweight snapshot.
import importlib.util, tempfile, sys
spec = importlib.util.spec_from_file_location("ksc_v02111", root / "KimsufiStockCommander.py")
mod = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)
with tempfile.TemporaryDirectory() as td:
    app_root = Path(td)
    (app_root / "ui").mkdir()
    c = mod.Commander(app_root, demo=True)
    c.settings["autoOrderArmed"] = True
    c.snapshot_cache = {"catalog": [{"x": "y"}]}
    c.snapshot_cache_at = 1.0
    c.snapshot_cache_generation = 0
    c._mark_memory_fault(MemoryError(), "test-memory")
    assert c.settings["autoOrderArmed"] is False
    assert c.memory_degraded is True
    assert c.memory_autoorder_disarmed is True
    assert c.snapshot_cache is None
    light = c.light_snapshot()
    assert light["light"] is True
    assert "catalog" not in light
    assert light["runtime"]["memoryDegraded"] is True
print("v0.21.11 memory fail-closed behavior: OK")
