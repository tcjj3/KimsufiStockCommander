from pathlib import Path
import tempfile
import importlib.util
import sys
import os

root=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("ksc_bm_v023",root/"KimsufiStockCommander.py")
mod=importlib.util.module_from_spec(spec);sys.modules[spec.name]=mod;spec.loader.exec_module(mod)

with tempfile.TemporaryDirectory() as td:
    app=Path(td);(app/"ui").mkdir();c=mod.Commander(app,demo=True)
    c.settings["budgetPolicy"]["enabled"]=True;c.settings["budgetPolicy"]["totalLimit"]=5000.0
    c.settings["orderDefaults"]["priceDuration"]="P1M";c.settings["orderDefaults"]["priceMode"]="default"
    c.settings["dcStrategy"]["mode"]="any"
    row={
      "id":"baremetalServers|25adv-demo.ram.storage","productFamily":"baremetalServers","planCode":"25adv-demo",
      "name":"Advance Demo","range":"Advance","memory":"ram-64g-ecc-4800","storage":"softraid-2x960nvme",
      "systemStorage":"","datacenters":["gra"],"osChoices":["none_64.en"],"regionChoices":["europe"],
    }
    c.product_catalogs["baremetalServers"]=[row]
    options=[
      {"family":"memory","planCode":"ram-64g-ecc-4800-25adv-demo","name":"64 GB","mandatory":True,
       "prices":[{"duration":"P1M","mode":"default","amount":0.0,"currency":"EUR"}]},
      {"family":"storage","planCode":"softraid-2x960nvme-25adv-demo","name":"2x960 NVMe","mandatory":True,
       "prices":[{"duration":"P1M","mode":"default","amount":10.0,"currency":"EUR"}]},
      {"family":"bandwidth","planCode":"bandwidth-1g-25adv-demo","name":"1 Gbps","mandatory":True,
       "prices":[{"duration":"P1M","mode":"default","amount":0.0,"currency":"EUR"}]},
    ]
    c.public_product_pricing=lambda product,plan,force=False:{
      "planCode":plan,"productFamily":product,
      "prices":[{"duration":"P1M","mode":"default","amount":100.0,"currency":"EUR","price":"100.00 EUR"}],
      "options":options,
    }
    c._ovh_public_json=lambda method,path,query=None,body=None,timeout=45: [{
      "fqn":"25adv-demo.ram.storage","planCode":"25adv-demo","memory":"ram-64g-ecc-4800","storage":"softraid-2x960nvme",
      "datacenters":[{"datacenter":"gra","availability":"1H-high"},{"datacenter":"rbx","availability":"unavailable"}],
    }] if path=="/dedicated/server/datacenter/availabilities" else (_ for _ in ()).throw(AssertionError(path))

    t=c.upsert_baremetal_target({"productFamily":"baremetalServers","catalogId":row["id"],"dedicatedOs":"none_64.en","watch":True,"autoOrder":False})
    assert t["id"]==row["id"] and t["productFamily"]=="baremetalServers"
    c.poll_target(t["id"]);assert c.targets[t["id"]]["eligibleDatacenter"]=="gra"

    estimate=c._estimate_baremetal_checkout(row,"P1M","default",force=True)
    assert estimate["complete"] is True and abs(estimate["amount"]-110.0)<1e-9,estimate
    assert {x["family"] for x in estimate["options"]}=={"memory","storage","bandwidth"}

    for key,val in {"OVH_APP_KEY":"ak","OVH_APP_SECRET":"as","OVH_CONSUMER_KEY":"ck"}.items():os.environ[key]=val
    c.targets[t["id"]]["autoOrder"]=True;c.targets[t["id"]]["autoPay"]=True
    c.targets[t["id"]]["resolvedBaremetalOptions"]=estimate["options"];mod.atomic_write_json(c.targets_path,c.targets)
    public_calls=[];signed_calls=[]
    def public(method,path,query=None,body=None,timeout=45):
      public_calls.append((method,path,body))
      if method=="POST" and path=="/order/cart":return {"cartId":"cartbm"}
      if method=="DELETE":return {}
      raise AssertionError((method,path,query,body))
    def signed(method,path,query=None,body=None,timeout=45):
      signed_calls.append((method,path,query,body))
      if path.endswith("/assign"):return {}
      if method=="POST" and path=="/order/cart/cartbm/baremetalServers":return {"itemId":88}
      if method=="POST" and path.startswith("/order/cart/cartbm/item/"):return {}
      if method=="POST" and path=="/order/cart/cartbm/baremetalServers/options":return {}
      if path=="/me/payment/method":return [42]
      if path.endswith("/checkout"):return {"orderId":54321}
      if path=="/me/order/54321/pay":return {}
      raise AssertionError((method,path,query,body))
    c._ovh_public_json=public;c._ovh_signed_json=signed
    c._perform_single_baremetal_order(t["id"],"gra","P1M","default",{"baseAmount":110.0,"reservedAmount":121.0,"currency":"EUR"})
    assert c.targets[t["id"]]["completedQty"]==1 and c.targets[t["id"]]["lastOrderId"]=="54321"
    assert any(path=="/order/cart/cartbm/baremetalServers" for _,path,_,_ in signed_calls)
    assert len(c._receipt_glob(t["id"]))==1

html=(root/"ui"/"index.html").read_text(encoding="utf-8")
js=(root/"ui"/"app.js").read_text(encoding="utf-8")
assert 'id="baremetalTargetDialog"' in html
assert "openBaremetalTarget" in js and "productFamily:'baremetalServers'" in js
print("v0.23 Bare Metal target/order adapter regression: OK")

# Delayed delivery is visible but is not eligible for automatic purchasing by
# default. The opt-in flag deliberately changes only the eligibility decision.
with tempfile.TemporaryDirectory() as td:
    app=Path(td);(app/"ui").mkdir();c=mod.Commander(app,demo=True)
    c.settings["dcStrategy"]["mode"]="any"
    row={
      "id":"baremetalServers|25adv-delay.ram.storage","productFamily":"baremetalServers","planCode":"25adv-delay",
      "name":"Advance Delayed","range":"Advance","memory":"ram-64g-ecc-4800","storage":"softraid-2x960nvme",
      "systemStorage":"","datacenters":["eu-west-par-a"],"osChoices":["none_64.en"],"regionChoices":["europe"],
    }
    c.product_catalogs["baremetalServers"]=[row]
    t=c.upsert_baremetal_target({
      "productFamily":"baremetalServers","catalogId":row["id"],"dedicatedOs":"none_64.en",
      "watch":True,"autoOrder":False,"allowDelayedAvailability":False,
    })
    c._ovh_public_json=lambda method,path,query=None,body=None,timeout=45: [{
      "fqn":"25adv-delay.ram.storage","planCode":"25adv-delay","memory":"ram-64g-ecc-4800","storage":"softraid-2x960nvme",
      "datacenters":[{"datacenter":"eu-west-par-a","availability":"72H"}],
    }] if path=="/dedicated/server/datacenter/availabilities" else (_ for _ in ()).throw(AssertionError(path))

    assert "eu-west-par-a" in c.known_datacenters()
    c.poll_target(t["id"])
    assert c.targets[t["id"]]["lastState"]=="available"
    assert c.targets[t["id"]]["eligibleDatacenter"]==""
    assert c.targets[t["id"]]["dcDecision"]=="delayed_only_blocked"

    c.targets[t["id"]]["allowDelayedAvailability"]=True
    mod.atomic_write_json(c.targets_path,c.targets)
    c.poll_target(t["id"])
    assert c.targets[t["id"]]["eligibleDatacenter"]=="eu-west-par-a"
