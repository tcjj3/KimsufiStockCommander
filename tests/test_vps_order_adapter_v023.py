from pathlib import Path
import tempfile
import importlib.util
import sys
import os

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ksc_vps_order_v023", root / "KimsufiStockCommander.py")
mod = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)

with tempfile.TemporaryDirectory() as td:
    app = Path(td)
    (app / "ui").mkdir()
    c = mod.Commander(app, demo=True)
    c.settings["productFamilies"] = ["eco", "vps"]
    c.settings["budgetPolicy"]["enabled"] = True
    c.settings["budgetPolicy"]["totalLimit"] = 1000.0
    c.settings["orderDefaults"]["priceDuration"] = "P1M"
    c.settings["orderDefaults"]["priceMode"] = "default"
    c.settings["dcStrategy"]["mode"] = "any"
    c.product_catalogs["vps"] = [{
        "id":"vps|vps-demo","productFamily":"vps","planCode":"vps-demo","name":"VPS Demo",
        "monthlyPrice":5.0,"currency":"EUR","osChoices":["Debian 13"],
        "datacenters":["waw"],"datacenterRules":[{"code":"waw","rawCode":"WAW","status":"available","available":True}],
    }]
    c._vps_datacenter_rules = lambda plan, os_name="": {
        "availableDatacenters":["waw"],
        "datacenters":[{"code":"waw","rawCode":"WAW","status":"available","available":True}],
    }
    c.public_product_pricing = lambda product, plan, force=False: {
        "planCode":plan,"productFamily":product,
        "prices":[{"duration":"P1M","mode":"default","amount":5.0,"currency":"EUR","price":"5.00 EUR"}],
        "options":[],
    }
    t=c.upsert_vps_target({"productFamily":"vps","planCode":"vps-demo","vpsOs":"Debian 13","watch":True,"autoOrder":False})
    assert t["id"]=="vps|vps-demo" and t["productFamily"]=="vps"

    c.poll_target(t["id"])
    assert c.targets[t["id"]]["lastState"]=="available"
    assert c.targets[t["id"]]["eligibleDatacenter"]=="waw"

    # Full order path is exercised only against mocks. No live OVH call is made.
    for key,val in {"OVH_APP_KEY":"ak","OVH_APP_SECRET":"as","OVH_CONSUMER_KEY":"ck"}.items():
        os.environ[key]=val
    c.targets[t["id"]]["autoOrder"]=True
    c.targets[t["id"]]["autoPay"]=True
    c.targets[t["id"]]["resolvedVpsOptions"]=[]
    c.targets[t["id"]]["vpsDatacenterRules"]=[{"code":"waw","rawCode":"WAW"}]
    mod.atomic_write_json(c.targets_path,c.targets)

    public_calls=[]
    signed_calls=[]
    def public(method,path,query=None,body=None,timeout=45):
        public_calls.append((method,path,body))
        if method=="POST" and path=="/order/cart": return {"cartId":"cart1"}
        if method=="DELETE": return {}
        raise AssertionError((method,path,query,body))
    def signed(method,path,query=None,body=None,timeout=45):
        signed_calls.append((method,path,query,body))
        if path.endswith("/assign"): return {}
        if method=="POST" and path=="/order/cart/cart1/vps": return {"itemId":77}
        if method=="POST" and path.startswith("/order/cart/cart1/item/"): return {}
        if method=="POST" and path=="/order/cart/cart1/vps/options": return {}
        if path=="/me/payment/method": return [42]
        if path.endswith("/checkout"): return {"orderId":12345}
        if path=="/me/order/12345/pay": return {}
        raise AssertionError((method,path,query,body))
    c._ovh_public_json=public
    c._ovh_signed_json=signed
    c._perform_single_vps_order(t["id"],"waw","P1M","default",{
        "baseAmount":5.0,"reservedAmount":5.5,"currency":"EUR",
    })
    assert c.targets[t["id"]]["completedQty"]==1
    assert c.targets[t["id"]]["lastOrderId"]=="12345"
    assert signed_calls[0][1].endswith("/assign")
    assert any(path=="/order/cart/cart1/vps" for _,path,_,_ in signed_calls)
    assert any(path.endswith("/checkout") for _,path,_,_ in signed_calls)
    assert any(path=="/me/order/12345/pay" for _,path,_,_ in signed_calls)
    assert len(c._receipt_glob(t["id"]))==1

html=(root/"ui"/"index.html").read_text(encoding="utf-8")
js=(root/"ui"/"app.js").read_text(encoding="utf-8")
assert 'id="vpsTargetDialog"' in html
assert "openVpsTarget" in js and "productFamily:'vps'" in js
print("v0.23 VPS target/order adapter regression: OK")
