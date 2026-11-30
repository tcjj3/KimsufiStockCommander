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


# Real upstream list semantics: exit 1 means "nothing currently available",
# not "catalog retrieval failed". The printed sold-out catalog must survive.
with tempfile.TemporaryDirectory() as td:
    app_root = Path(td)
    (app_root / "ui").mkdir()
    c = mod.Commander(app_root, demo=True)
    c.settings["categories"] = ["soyoustart"]
    c.settings["category"] = "soyoustart"
    original = c.run_cli

    def sold_out_list(args, *a, **kw):
        r = original(args, *a, **kw)
        if args and args[0] == "list":
            return mod.CommandResult(1, r.output, r.args)
        return r

    c.run_cli = sold_out_list
    c.refresh_catalog()
    assert c.catalog, "exit=1 list output must still populate catalog"
    assert {row["categoryKey"] for row in c.catalog} == {"soyoustart"}
    assert c.last_catalog_error is None

# Category display names with spaces must remain a single column.
parsed = mod.parse_list_output(
    "planCode          category      name          price        status         datacenters\n"
    "--------          --------      ----          -----        ------         -----------\n"
    "26sysdemo         So you Start  SYS-DEMO      29.99 EUR    unavailable\n"
)
assert len(parsed) == 1 and parsed[0]["category"] == "So you Start", parsed

# Upstream order can prompt on stdin for unresolved required configurations.
cfg = mod.parse_required_configurations_output(
    "> cart created id=abc\n"
    "> cart item added id=123\n"
    "item-configuration\n"
    "------------------\n"
    "dedicated_datacenter=gra\n"
    "dedicated_datacenter=rbx\n"
    "region=europe\n"
    "network_profile=public\n"
    "network_profile=private\n"
)
assert cfg["dedicated_datacenter"] == ["gra", "rbx"]
assert cfg["network_profile"] == ["public", "private"]
assert "> cart created id" not in cfg

with tempfile.TemporaryDirectory() as td:
    app_root = Path(td)
    (app_root / "ui").mkdir()
    c = mod.Commander(app_root, demo=True)
    safe = c.preflight_order_configurations("27sys01")
    assert safe["safe"] is True and safe["status"] == "safe", safe

    original = c.run_cli
    def interactive_config(args, *a, **kw):
        if args and args[0] == "order" and "--list-configurations" in args:
            return mod.CommandResult(
                0,
                "item-configuration\n------------------\n"
                "dedicated_datacenter=gra\n"
                "region=europe\n"
                "network_profile=public\n"
                "network_profile=private\n",
                args,
            )
        return original(args, *a, **kw)

    c.run_cli = interactive_config
    blocked = c.preflight_order_configurations("27sys01")
    assert blocked["safe"] is False
    assert blocked["status"] == "manual_required"
    assert "network_profile" in blocked["manualConfigurations"]

print("v0.22 live compatibility regression: OK")
