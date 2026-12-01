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
    assert c._ovh_public_url("/v1/vps/order/rule/datacenter").endswith("/v1/vps/order/rule/datacenter")
    assert "/1.0/v1/" not in c._ovh_public_url("/v1/vps/order/rule/datacenter")

    def fake(method, path, query=None, body=None, timeout=45):
        if method == "POST" and path == "/order/cart":
            return {"cartId": "demo-cart"}
        if method == "DELETE" and path.startswith("/order/cart/"):
            return None
        if path == "/order/cart/demo-cart/vps":
            return [{
                "planCode": "vps-demo-1", "productName": "VPS Demo 1", "productType": "vps",
                "prices": [{"duration":"P1M","pricingMode":"default","price":{"value":4.2,"currencyCode":"EUR","text":"4.20 EUR"}}],
            }]
        if path == "/order/catalog/public/vps":
            return {"plans":[{"planCode":"vps-demo-1","configurations":[
                {"label":"vps_datacenter","values":["WAW","GRA"]},
                {"label":"vps_os","values":["Debian 13","Ubuntu 26.04"]},
            ]}]}
        if path == "/v1/vps/order/rule/datacenter":
            return {"datacenters":[{"code":"WAW","linux":{"status":"available"}},{"code":"GRA","linux":{"status":"unavailable"}}]}
        if path == "/order/cart/demo-cart/baremetalServers":
            return [{
                "planCode":"25scale-demo","productName":"Scale Demo","productType":"server",
                "prices":[{"duration":"P1M","pricingMode":"default","price":{"value":99.0,"currencyCode":"EUR","text":"99.00 EUR"}}],
            }]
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
    assert c.product_catalogs["vps"][0]["datacenters"] == ["waw"]
    assert "Debian 13" in c.product_catalogs["vps"][0]["osChoices"]
    assert len(c.product_catalogs["baremetalServers"]) == 1
    assert c.product_catalogs["baremetalServers"][0]["range"] == "Scale"
    assert c.product_catalogs["baremetalServers"][0]["status"] == "in_stock"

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
