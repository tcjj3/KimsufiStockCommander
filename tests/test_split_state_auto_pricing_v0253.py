from pathlib import Path
import tempfile
import sys

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from KimsufiStockCommander import Commander

with tempfile.TemporaryDirectory() as td:
    app_root = Path(td)
    (app_root / "ui").mkdir()
    c = Commander(app_root, demo=True)

    c.catalog = [{
        "id": "eco-demo", "planCode": "eco-demo",
        "memory": "ram-demo", "storage": "storage-demo",
    }]
    c.catalog_row_orderability = lambda row: {
        "status": "orderable", "orderable": True, "reason": "ok",
    }
    c.estimate_catalog_row_price = lambda row, duration, mode, **kwargs: {
        "complete": True, "planCode": row["planCode"], "duration": duration, "mode": mode,
        "amount": 12.0, "baseAmount": 10.0, "optionAmount": 2.0, "currency": "EUR",
    }
    c.payment_profile_snapshot = lambda rows=None: {"profiles": [], "byPlan": {}}

    eco = c.eco_catalog_section()
    assert len(eco["catalog"]) == 1
    assert eco["orderability"]["eco-demo"]["status"] == "orderable"
    assert "configurationPricePreviews" not in eco

    pricing = c.eco_pricing_section()
    assert pricing["configurationPricePreviews"]["eco-demo"]["amount"] == 12.0
    assert pricing["configurationMonthlyPricePreviews"]["eco-demo"]["duration"] == "P1M"

    c.product_catalogs = {
        "vps": [{
            "id": "vps|vps-demo", "productFamily": "vps", "planCode": "vps-demo",
            "name": "VPS Demo",
        }],
        "baremetalServers": [{
            "id": "baremetalServers|bm-demo.ram.storage", "productFamily": "baremetalServers",
            "planCode": "bm-demo", "memory": "ram", "storage": "storage",
        }],
        "publicCloud": [{"id": "publicCloud|demo", "productFamily": "publicCloud"}],
    }
    calls = []
    c.refresh_public_product_pricing = lambda family, plans, force=False: calls.append((family, tuple(plans), force)) or {}

    # Disabled product families must not silently perform pricing I/O.
    disabled = c.product_pricing_estimates({
        "ids": ["vps|vps-demo", "baremetalServers|bm-demo.ram.storage"]
    })
    assert disabled["estimates"] == {}
    assert calls == []

    c.settings["productFamilies"] = ["eco", "vps", "baremetalServers"]
    c.estimate_product_checkout = lambda family, plan, duration, mode, force=False: {
        "complete": True, "amount": 20.0, "currency": "EUR", "baseAmount": 20.0,
        "optionAmount": 0.0, "options": [],
    }
    c._estimate_baremetal_checkout = lambda row, duration, mode, force=False: {
        "complete": True, "amount": 99.0, "currency": "EUR", "baseAmount": 80.0,
        "optionAmount": 19.0, "options": [],
    }
    result = c.product_pricing_estimates({
        "ids": ["vps|vps-demo", "baremetalServers|bm-demo.ram.storage"]
    })
    assert result["estimates"]["vps|vps-demo"]["amount"] == 20.0
    assert result["estimates"]["baremetalServers|bm-demo.ram.storage"]["amount"] == 99.0
    assert any(x[0] == "vps" for x in calls)
    assert any(x[0] == "baremetalServers" for x in calls)

    # A background cart-creation failure is data, not an HTTP-500-worthy exception.
    fail_root = app_root / "pricing-failure"
    fail_root.mkdir()
    (fail_root / "ui").mkdir()
    c_fail = Commander(fail_root, demo=False)
    c_fail._create_public_pricing_cart = lambda: (_ for _ in ()).throw(RuntimeError("simulated cart timeout"))
    errs = c_fail.refresh_public_product_pricing("vps", ["vps-new"], force=False)
    assert "vps-new" in errs and "simulated cart timeout" in errs["vps-new"]

js = (root / "ui" / "app.js").read_text(encoding="utf-8")
py = (root / "KimsufiStockCommander.py").read_text(encoding="utf-8")

assert "api('/api/state/core'" in js
assert "api('/api/catalog/eco'" in js
assert "/api/catalog/products?family=" in js
assert "api('/api/pricing/eco'" in js
assert "api('/api/pricing/products'" in js
assert "api('/api/state','GET'" not in js
assert "function refreshProductPricingEstimates" in js
assert "自动估算" in js
assert "single-full-control" in py
assert "return await showAdminDialog(action||adminActionLabel(path),capability)" not in js
assert "self._stock_episodes()" in py

print("v0.25.4 split APIs + gated automatic pricing + single auth boundary: OK")
