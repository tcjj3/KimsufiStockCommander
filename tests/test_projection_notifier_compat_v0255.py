from pathlib import Path
import tempfile
import sys

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from KimsufiStockCommander import Commander, CommandResult

with tempfile.TemporaryDirectory() as td:
    app_root = Path(td)
    (app_root / "ui").mkdir()
    c = Commander(app_root, demo=True)

    # VPS 2027-style product: checkout exposes only monthly/default while the
    # global UI asks for P1Y/upfront12. The UI still deserves a useful reference
    # estimate, but order preflight must not treat it as a supported checkout profile.
    c.product_catalogs["vps"] = [{
        "id": "vps|vps-2027-model1",
        "productFamily": "vps",
        "planCode": "vps-2027-model1",
        "monthlyPrice": 4.49,
        "currency": "EUR",
    }]
    c.public_product_pricing = lambda product, plan, force=False: {
        "planCode": plan,
        "productFamily": product,
        "prices": [{
            "duration": "P1M", "mode": "default",
            "amount": 4.49, "currency": "EUR", "price": "4.49 EUR",
        }],
        "options": [],
    }
    estimate = c.estimate_product_checkout(
        "vps", "vps-2027-model1", "P1Y", "upfront12", force=False
    )
    assert estimate["complete"] is False
    assert estimate["estimateOnly"] is True
    assert estimate["reason"] == "checkout_profile_unavailable_projected"
    assert abs(float(estimate["amount"]) - 53.88) < 1e-9
    assert estimate["projectionMonths"] == 12.0
    assert estimate["projectionSourceDuration"] == "P1M"
    assert estimate["projectionSourceMode"] == "default"

with tempfile.TemporaryDirectory() as td:
    app_root = Path(td)
    (app_root / "ui").mkdir()
    c = Commander(app_root, demo=True)
    row = {
        "id": "vps|timeout-plan",
        "productFamily": "vps",
        "planCode": "timeout-plan",
        "monthlyPrice": 4.49,
        "currency": "EUR",
    }
    c.product_catalogs["vps"] = [row]
    c.settings["productFamilies"] = ["eco", "vps"]
    c.settings["orderDefaults"]["priceDuration"] = "P1Y"
    c.settings["orderDefaults"]["priceMode"] = "upfront12"
    c.refresh_public_product_pricing = lambda family, plans, force=False: {
        plan: "timed out creating public pricing cart" for plan in plans
    }
    c.estimate_product_checkout = lambda *args, **kwargs: (_ for _ in ()).throw(
        TimeoutError("simulated cart timeout")
    )
    result = c.product_pricing_estimates({"ids": [row["id"]]})
    estimate = result["estimates"][row["id"]]
    assert estimate["complete"] is False
    assert estimate["estimateOnly"] is True
    assert estimate["reason"] == "pricing_backend_unavailable_catalog_projection"
    assert abs(float(estimate["amount"]) - 53.88) < 1e-9
    assert estimate["optionEstimateComplete"] is False
    assert estimate["incompleteOptionFamilies"] == ["pricing_options_unavailable"]
    assert "simulated cart timeout" in estimate["pricingError"]
    # This is display-only fallback data. It must never masquerade as a checkout-confirmed price.
    assert estimate["complete"] is False

with tempfile.TemporaryDirectory() as td:
    app_root = Path(td)
    (app_root / "ui").mkdir()
    c = Commander(app_root, demo=True)
    tid = "ksb-demo"
    c.targets[tid] = {
        "id": tid, "planCode": "25skb01", "name": "KS-B",
        "orderMemoryOption": "ram-32g-ecc-1333-25skb01",
        "orderStorageOption": "noraid-1x120ssd-25skb01",
        "autoPay": True, "autoOrder": True, "review": False,
    }
    transcript = """> cart created id=9083b32b-f0e4-455e-9477-dae7c2c746dc
> cart item added id=663956668
> cart item configured: dedicated_datacenter=gra
> cart item configured: dedicated_os=none_64.en
> cart item configured: region=europe
> item options: 3 [ram-32g-ecc-1333-25skb01 noraid-1x120ssd-25skb01 bandwidth-500-25sk]
> datacenter(s): 1
> combinations: 1
> cart assigned
> cart option set: memory=ram-32g-ecc-1333-25skb01
> cart option set: storage=noraid-1x120ssd-25skb01
> cart option set: bandwidth=bandwidth-500-25sk
> datacenter gra configured
> error: OVHcloud API error (status code 400): Client::BadRequest: "Custom field dedicated_datacenter is duplicated for product 25skb01"
"""
    c.run_cli = lambda args, timeout=180: CommandResult(0, transcript, args)
    c._perform_single_order(
        tid, "gra", "P1Y", "upfront12",
        {"reservedAmount": 0, "currency": "EUR", "baseAmount": 0},
    )
    t = c.targets[tid]
    assert t["review"] is False
    assert t["autoOrder"] is False
    assert t["lastOrderResult"] == "upstream_configuration_rejected"
    assert t["upstreamCompatibilityIssue"] == "kimsufi_notifier_duplicate_dedicated_datacenter"
    assert not c._active_order_path(tid).exists()
    assert not c._review_lock_path(tid).exists()

js = (root / "ui" / "app.js").read_text(encoding="utf-8")
patcher = (root / "fix-kimsufi-notifier-datacenter.ps1").read_text(encoding="utf-8")
assert "estimate?.estimateOnly" in js
assert "参考估算" in js
assert "不代表可按" in js
assert "ConfigurationLabelDatacenter" in patcher
assert "gofmt -w" in patcher
assert "go build -trimpath" in patcher

print("v0.25.7 product projection + timeout fallback + notifier datacenter compatibility: OK")
