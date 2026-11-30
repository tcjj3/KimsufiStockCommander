from pathlib import Path
import json
import tempfile
import importlib.util
import sys

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ksc_v022", root / "KimsufiStockCommander.py")
mod = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)

assert mod.normalize_categories(["Kimsufi", "So you Start", "rise", "bogus"]) == ["kimsufi", "soyoustart", "rise"]
assert mod.normalize_categories([], "rise") == ["rise"]

with tempfile.TemporaryDirectory() as td:
    app_root = Path(td)
    (app_root / "ui").mkdir()
    c = mod.Commander(app_root, demo=True)
    c.settings["categories"] = ["kimsufi", "soyoustart", "rise"]
    c.settings["category"] = "kimsufi"
    c.refresh_catalog()
    categories = {row.get("categoryKey") for row in c.catalog}
    assert categories == {"kimsufi", "soyoustart", "rise"}, categories
    ks = next(row for row in c.catalog if row.get("categoryKey") == "kimsufi")
    sysrow = next(row for row in c.catalog if row.get("categoryKey") == "soyoustart")
    rise = next(row for row in c.catalog if row.get("categoryKey") == "rise")
    assert not ks["id"].startswith("kimsufi|")
    assert sysrow["id"].startswith("soyoustart|")
    assert rise["id"].startswith("rise|")
    target = c.upsert_target({
        "planCode": sysrow["planCode"], "category": "soyoustart", "name": sysrow["name"],
        "memory": sysrow["memory"], "storage": sysrow["storage"], "price": sysrow["price"],
        "watch": True, "autoOrder": False, "desiredQty": 1,
    })
    assert target["category"] == "soyoustart"
    assert target["id"].startswith("soyoustart|")

with tempfile.TemporaryDirectory() as td:
    app_root = Path(td)
    (app_root / "ui").mkdir()
    data = app_root / "data"
    data.mkdir()
    (data / "settings.json").write_text(json.dumps({"category": "rise"}), encoding="utf-8")
    c = mod.Commander(app_root, demo=True)
    assert c.settings["categories"] == ["rise"]
    assert c.settings["category"] == "rise"

print("v0.22 multi-category regression: OK")
