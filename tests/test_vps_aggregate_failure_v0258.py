from pathlib import Path
import tempfile
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from KimsufiStockCommander import Commander


def plan(code):
    return {
        "planCode": code,
        "invoiceName": code.upper(),
        "pricingType": "rental",
        "blobs": {"tags": ["order-funnel:show"]},
        "pricings": [{
            "mode": "default", "interval": 1, "intervalUnit": "month",
            "type": "rental", "price": 500000000,
        }],
        "configurations": [
            {"name": "vps_datacenter", "values": ["WAW", "GRA"]},
            {"name": "vps_os", "values": ["Debian 13"]},
        ],
    }


def test_vps_aggregate_failure_never_fans_out_per_plan():
    with tempfile.TemporaryDirectory() as td:
        app = Path(td)
        (app / "ui").mkdir()
        c = Commander(app, demo=True)
        calls = []

        def public(method, path, query=None, body=None, timeout=45):
            calls.append((method, path, query))
            if path == "/order/catalog/public/vps":
                return {
                    "locale": {"currencyCode": "EUR"},
                    "plans": [plan("vps-a"), plan("vps-b"), plan("vps-c")],
                }
            if path == "/v1/vps/order/rule/datacenter/aggregated":
                raise TimeoutError("simulated aggregate availability timeout")
            if path == "/v1/vps/order/rule/datacenter":
                raise AssertionError("catalog refresh must never fan out to single-plan availability")
            raise AssertionError((method, path, query, body))

        c._ovh_public_json = public
        rows = c.refresh_vps_catalog()

        assert len(rows) == 3, rows
        assert all(row["status"] == "unknown" for row in rows), rows
        assert all("simulated aggregate availability timeout" in row["availabilityError"] for row in rows), rows
        assert sum(1 for _, path, _ in calls if path == "/v1/vps/order/rule/datacenter/aggregated") == 1
        assert not any(path == "/v1/vps/order/rule/datacenter" for _, path, _ in calls)


if __name__ == "__main__":
    test_vps_aggregate_failure_never_fans_out_per_plan()
    print("v0.25.8 VPS aggregate failure no-fanout regression: OK")
