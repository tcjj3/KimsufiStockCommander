from pathlib import Path
import tempfile
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from KimsufiStockCommander import Commander, CommandResult


def test_unknown_configuration_monthly_price_blocks_checkout_when_cap_enabled():
    with tempfile.TemporaryDirectory() as td:
        app = Path(td)
        (app / "ui").mkdir()
        c = Commander(app, demo=True)
        tid = "price-unknown|ram-x|disk-x"
        c.settings["autoOrderArmed"] = True
        c.settings["orderDefaults"]["catalogMonthlyPriceCap"] = 25.0
        c.targets[tid] = {
            "id": tid, "productFamily": "eco", "category": "kimsufi",
            "planCode": "price-unknown", "name": "Unknown configured price",
            "memory": "ram-x", "storage": "disk-x",
            "watch": True, "autoOrder": True,
            "desiredQty": 1, "completedQty": 0, "review": False,
        }
        c.catalog = [{
            "id": tid, "planCode": "price-unknown",
            "memory": "ram-x", "storage": "disk-x",
        }]
        c.catalog_row_orderability = lambda row: {
            "status": "orderable", "orderable": True, "reason": "ok",
        }
        c.estimate_catalog_row_price = lambda *a, **k: {
            "complete": False,
            "amount": None,
            "currency": "EUR",
            "reason": "option_price_missing:storage",
        }

        calls = []
        c.run_cli = lambda args, timeout=180: (
            calls.append(args) or CommandResult(0, "> order completed: impossible\n", args)
        )

        c.maybe_order(tid, "gra")

        assert calls == [], calls
        t = c.targets[tid]
        assert t["lastOrderResult"] == "monthly_price_unknown", t
        assert t["monthlyPriceValidation"] == "blocked", t
        assert "option_price_missing:storage" in t["monthlyPriceValidationReason"], t
        assert not c._active_order_path(tid).exists()


if __name__ == "__main__":
    test_unknown_configuration_monthly_price_blocks_checkout_when_cap_enabled()
    print("v0.25.8 unknown configured monthly price cap regression: OK")
