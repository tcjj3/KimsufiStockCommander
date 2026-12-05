from pathlib import Path
import tempfile
import importlib.util
import sys

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ksc_product_v023", root / "KimsufiStockCommander.py")
mod = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)

assert mod.normalize_product_families(None) == ["eco"]
assert mod.normalize_product_families(["vps"]) == ["eco", "vps"]
assert mod.normalize_product_families(["baremetalServers", "eco", "vps"]) == ["baremetalServers", "eco", "vps"]

nested = mod.normalize_vps_datacenter_rules({
    "datacenters": [
        {"code": "WAW", "linux": {"status": "available"}, "windows": {"status": "unavailable"}},
        {"dcCode": "GRA", "linuxStatus": "unavailable", "windowsStatus": "available"},
        {"datacenter": "RBX", "status": "unavailable"},
    ]
})
assert nested["availableDatacenters"] == ["waw", "gra"], nested

bare = mod.normalize_baremetal_availability([{
    "fqn": "25scale-demo.ram.storage",
    "planCode": "25scale-demo",
    "memory": "ram-64g-ddr5-ecc-4800",
    "storage": "softraid-2x960nvme",
    "datacenters": [
        {"datacenter": "gra", "availability": "1H-high"},
        {"datacenter": "rbx", "availability": "72H"},
        {"datacenter": "sbg", "availability": "unavailable"},
    ],
}], plan_code="25scale-demo")
assert bare[0]["inStockDatacenters"] == ["gra"]
assert bare[0]["orderableDatacenters"] == ["gra", "rbx"]

with tempfile.TemporaryDirectory() as td:
    app_root = Path(td)
    (app_root / "ui").mkdir()
    c = mod.Commander(app_root, demo=True)
    c.settings["productFamilies"] = ["eco", "vps", "baremetalServers"]
    c.settings["country"] = "IE"
    assert c._price_cache_key("foo", "eco").endswith("|foo")
    assert "|eco|" not in c._price_cache_key("foo", "eco")
    assert c._price_cache_key("foo", "vps").endswith("|vps|foo")
    assert c._ovh_public_url("/v1/vps/order/rule/datacenter") == "https://api.eu.ovhcloud.com/v1/vps/order/rule/datacenter"
    assert c._ovh_public_url("/v2/publicCloud/project/demo") == "https://api.eu.ovhcloud.com/v2/publicCloud/project/demo"

    calls = []
    def fake(method, path, query=None, body=None, timeout=45):
        calls.append((method, path, query))
        if path == "/order/catalog/public/vps":
            return {"locale":{"currencyCode":"EUR"},"plans":[
                {
                    "planCode":"vps-demo-1","invoiceName":"VPS Demo 1","pricingType":"rental",
                    "blobs":{"tags":["order-funnel:show"],"commercial":{"line":"2027"}},
                    "pricings":[{"mode":"default","interval":1,"intervalUnit":"month","type":"rental","price":420000000}],
                    "configurations":[
                        {"name":"vps_datacenter","values":["WAW","GRA"]},
                        {"name":"vps_os","values":["Debian 13","Ubuntu 26.04"]},
                    ],
                },
                {
                    "planCode":"option-linux","invoiceName":"Linux","pricingType":"rental",
                    "blobs":{"tags":[]},
                    "pricings":[{"mode":"default","interval":1,"intervalUnit":"month","type":"rental","price":0}],
                },
                {
                    "planCode":"vps-retired","invoiceName":"Retired VPS","pricingType":"rental",
                    "blobs":{"tags":["website:show"]},
                    "pricings":[{"mode":"default","interval":1,"intervalUnit":"month","type":"rental","price":100000000}],
                },
            ]}
        if path == "/v1/vps/order/rule/datacenter/aggregated":
            assert query["planCodes"] == "vps-demo-1", query
            return {"models":[{"planCode":"vps-demo-1","datacenters":[
                {"code":"WAW","linuxStatus":"available","status":"available"},
                {"code":"GRA","linuxStatus":"unavailable","status":"unavailable"},
            ]}]}
        if path == "/v1/vps/order/rule/datacenter":
            raise AssertionError("single-plan VPS availability should not be used when aggregated succeeded")
        if path == "/order/catalog/public/baremetalServers":
            return {"locale":{"currencyCode":"EUR"},"plans":[{
                "planCode":"25scale-demo","invoiceName":"Scale Demo","pricingType":"rental",
                "pricings":[{"mode":"default","interval":1,"intervalUnit":"month","type":"rental","price":9900000000}],
                "configurations":[
                    {"name":"dedicated_os","values":["none_64.en"]},
                    {"name":"region","values":["europe"]},
                ],
            }]}
        if path == "/dedicated/server/datacenter/availabilities":
            return [{
                "fqn":"25scale-demo.ram.storage","planCode":"25scale-demo","memory":"ram-64g-ddr5-ecc-4800",
                "storage":"softraid-2x960nvme","datacenters":[
                    {"datacenter":"gra","availability":"1H-high"},
                    {"datacenter":"rbx","availability":"unavailable"},
                ],
            }]
        raise AssertionError((method,path,query,body))

    c._ovh_public_json = fake
    result = c.refresh_product_catalogs()
    assert result["errors"] == {}, result
    assert len(c.product_catalogs["vps"]) == 1
    assert c.product_catalogs["vps"][0]["planCode"] == "vps-demo-1"
    assert c.product_catalogs["vps"][0]["datacenters"] == ["waw"]
    assert c.product_catalogs["vps"][0]["monthlyPrice"] == 4.2
    assert "Debian 13" in c.product_catalogs["vps"][0]["osChoices"]
    assert not any("/order/cart/" in path for _, path, _ in calls)
    assert any(path == "/v1/vps/order/rule/datacenter/aggregated" for _, path, _ in calls)
    assert not any(path == "/v1/vps/order/rule/datacenter" for _, path, _ in calls)
    assert sum(1 for _, path, _ in calls if path == "/dedicated/server/datacenter/availabilities") == 1
    assert len(c.product_catalogs["baremetalServers"]) == 1
    assert c.product_catalogs["baremetalServers"][0]["range"] == "Scale"
    assert c.product_catalogs["baremetalServers"][0]["status"] == "in_stock"
    assert c.product_catalogs["baremetalServers"][0]["monthlyPrice"] == 99.0

html = (root / "ui" / "index.html").read_text(encoding="utf-8")
js = (root / "ui" / "app.js").read_text(encoding="utf-8")
assert 'value="vps"' in html and 'value="baremetalServers"' in html
assert 'id="productRows"' in html
assert "renderProductCatalogs" in js
print("v0.23 product adapters read-layer regression: OK")

legacy = mod.normalize_vps_datacenter_rules({
    "datacenters": [
        {"datacenter":"SGP","status":"available"},
        {"datacenter":"WAW","status":"out-of-stock"},
    ]
})
assert legacy["availableDatacenters"] == ["sgp"], legacy
assert mod.classify_baremetal_range("25adv-demo") == "Advance"


# Public Cloud without project configuration is a clean skip, not a red catalog error.
with tempfile.TemporaryDirectory() as td:
    app_root = Path(td); (app_root / "ui").mkdir()
    c = mod.Commander(app_root, demo=True)
    c.settings["productFamilies"] = ["eco", "publicCloud"]
    c.settings["cloudProjectService"] = ""
    result = c.refresh_product_catalogs()
    assert result["errors"] == {}, result
    assert c.product_catalogs.get("publicCloud") == []
