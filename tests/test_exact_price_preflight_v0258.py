from pathlib import Path
import tempfile
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from KimsufiStockCommander import Commander, CommandResult


def test_exact_price_profile_blocks_checkout_before_cli_order():
    with tempfile.TemporaryDirectory() as td:
        app = Path(td)
        (app / "ui").mkdir()
        c = Commander(app, demo=True)
        tid = "plan-v1|ram-x|disk-x"
        c.settings["autoOrderArmed"] = True
        c.settings["orderDefaults"]["autoPay"] = True
        c.settings["orderDefaults"]["catalogMonthlyPriceCap"] = 0.0
        c.settings["budgetPolicy"].update({
            "enabled": True, "totalLimit": 1000.0,
            "baselineReserved": 0.0, "perOrderReserveCap": 1000.0,
            "bufferPercent": 0.0, "bufferFixed": 0.0,
            "requireFiniteForAutoPay": True,
        })
        c.targets[tid] = {
            "id": tid, "productFamily": "eco", "category": "kimsufi",
            "planCode": "plan-v1", "name": "Exact profile",
            "memory": "ram-x", "storage": "disk-x",
            "watch": True, "autoOrder": True,
            "desiredQty": 1, "completedQty": 0,
            "review": False,
            "inheritPrice": False,
            "priceDuration": "P1Y", "priceMode": "upfront12",
            "autoPay": True,
            "orderMemoryIncluded": True,
            "orderStorageIncluded": True,
            "orderMemoryOption": "",
            "orderStorageOption": "",
        }
        c.catalog = [{"id": tid, "planCode":"plan-v1","memory":"ram-x","storage":"disk-x"}]
        c.catalog_row_orderability = lambda row: {
            "status": "orderable", "orderable": True, "reason": "ok",
        }
        c.auth_ready = lambda: (True, [])
        # Upstream exposes only the monthly default combination. The historical
        # bug class was silently falling back to this instead of honoring the
        # requested P1Y/upfront12 checkout contract.
        c.list_prices = lambda plan, force=True: [{
            "duration":"P1M","mode":"default","amount":10.0,
            "currency":"EUR","price":"10.00 EUR","description":"",
        }]

        calls = []
        c.run_cli = lambda args, timeout=180: (
            calls.append(args) or CommandResult(0, "> order completed: impossible\n", args)
        )

        c.maybe_order(tid, "gra")

        assert calls == [], calls
        t = c.targets[tid]
        assert t["priceValidation"] == "blocked", t
        assert t["lastOrderResult"] == "price_config_unsupported", t
        assert "P1Y/upfront12" in t["priceValidationMessage"], t


if __name__ == "__main__":
    test_exact_price_profile_blocks_checkout_before_cli_order()
    print("v0.25.8 exact duration/mode checkout preflight regression: OK")
