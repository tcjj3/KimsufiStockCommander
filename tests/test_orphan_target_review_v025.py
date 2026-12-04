from pathlib import Path
from types import SimpleNamespace
import importlib.util
import sys
import tempfile

root=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("ksc_orphan_review_v025",root/"KimsufiStockCommander.py")
mod=importlib.util.module_from_spec(spec);sys.modules[spec.name]=mod;spec.loader.exec_module(mod)

def new_commander(td):
    app=Path(td);(app/"ui").mkdir(exist_ok=True)
    return mod.Commander(app,demo=True)

# A target that disappeared from the current Eco catalog may still receive rows
# from the independent availability endpoint. Monitoring stays alive, but those
# rows must not trigger unattended ordering.
with tempfile.TemporaryDirectory() as td:
    c=new_commander(td)
    tid="legacy-ks-le-6-config"
    c.targets[tid]={
        "planCode":"27skle06-v1","name":"KS-LE-6",
        "memory":"ram-128g-ecc-2400","storage":"softraid-3x1000nvme",
        "watch":True,"autoOrder":True,"desiredQty":1,"completedQty":0,
        "category":"kimsufi","productFamily":"eco",
    }
    c.settings["autoOrderArmed"]=True
    c.catalog=[]
    c._ovh_public_json=lambda *a,**k:[{
        "planCode":"27skle06-v1","memory":"ram-128g-ecc-2400","storage":"softraid-3x1000nvme",
        "datacenters":[
            {"datacenter":"bhs","availability":"unknown"},
            {"datacenter":"gra","availability":"unknown"},
        ],
    }]
    calls=[]
    c.maybe_order=lambda target_id,dc:calls.append((target_id,dc))
    c.poll_target(tid)
    assert calls==[],calls
    assert c.targets[tid]["lastState"]=="unavailable"
    assert c.targets[tid]["lastDatacenters"]==[]
    assert c.targets[tid]["rawAvailabilityClass"]=="unknown"
    assert c.targets[tid]["catalogPresent"] is False
    assert c.targets[tid]["lastOrderResult"]=="catalog_missing"

# Once the exact target returns to the current catalog, availability may again
# flow into the normal order path.
with tempfile.TemporaryDirectory() as td:
    c=new_commander(td)
    tid="current-config"
    c.targets[tid]={
        "planCode":"27skle06-v1","name":"KS-LE-6",
        "memory":"ram-128g-ecc-2400","storage":"softraid-3x1000nvme",
        "watch":True,"autoOrder":True,"desiredQty":1,"completedQty":0,
        "category":"kimsufi","productFamily":"eco",
    }
    c.settings["autoOrderArmed"]=True
    c.catalog=[{
        "id":tid,"planCode":"27skle06-v1",
        "memory":"ram-128g-ecc-2400","storage":"softraid-3x1000nvme",
    }]
    c._ovh_public_json=lambda *a,**k:[{
        "planCode":"27skle06-v1","memory":"ram-128g-ecc-2400","storage":"softraid-3x1000nvme",
        "datacenters":[{"datacenter":"gra","availability":"1H-low"}],
    }]
    c.catalog_row_orderability=lambda row:{"status":"orderable","orderable":True,"reason":"ok"}
    calls=[]
    c.maybe_order=lambda target_id,dc:calls.append((target_id,dc))
    c.poll_target(tid)
    assert calls==[(tid,"gra")],calls
    assert c.targets[tid]["lastState"]=="available"
    assert c.targets[tid]["lastDatacenters"]==["gra"]
    assert c.targets[tid]["rawAvailabilityClass"]=="immediate"
    assert c.targets[tid]["catalogPresent"] is True

# CLI failure before "> cart assigned" is provably pre-checkout. It must clear
# the active marker and stop auto-order without creating a financial REVIEW.
with tempfile.TemporaryDirectory() as td:
    c=new_commander(td)
    tid="precheckout"
    c.targets[tid]={
        "planCode":"retired-plan","name":"Retired Plan",
        "watch":True,"autoOrder":True,"desiredQty":1,"completedQty":0,
    }
    c.run_cli=lambda *a,**k: SimpleNamespace(
        code=1,output="> cart created id=demo\nError: plan retired or not found\n"
    )
    c._perform_single_order(tid,"gra","P1M","default",{
        "reservedAmount":0.0,"currency":"EUR","baseAmount":0.0,
    })
    assert not c.targets[tid].get("review")
    assert c.targets[tid]["autoOrder"] is False
    assert c.targets[tid]["lastOrderResult"]=="precheckout_error"
    assert not c._active_order_path(tid).exists()
    assert not c._review_lock_path(tid).exists()

# Once the cart was assigned to the account, an unknown checkout result remains
# genuinely ambiguous and still enters REVIEW.
with tempfile.TemporaryDirectory() as td:
    c=new_commander(td)
    tid="ambiguous"
    c.targets[tid]={
        "planCode":"current-plan","name":"Current Plan",
        "watch":True,"autoOrder":True,"desiredQty":1,"completedQty":0,
    }
    c.run_cli=lambda *a,**k: SimpleNamespace(
        code=1,output="> cart created id=demo\n> cart assigned\n> error: connection closed during checkout\n"
    )
    c._perform_single_order(tid,"gra","P1M","default",{
        "reservedAmount":0.0,"currency":"EUR","baseAmount":0.0,
    })
    assert c.targets[tid]["review"] is True
    assert c.targets[tid]["autoOrder"] is False
    assert c._active_order_path(tid).exists()
    assert c._review_lock_path(tid).exists()

# A live OVH checkout can explicitly reject a retired plan after the cart has
# already been assigned. This is deterministic (no order created), so it must
# clear the active marker without creating REVIEW.
with tempfile.TemporaryDirectory() as td:
    c=new_commander(td)
    tid="catalog-rejected"
    c.targets[tid]={
        "planCode":"27skle06-v1","name":"Retired KS-LE-6",
        "watch":True,"autoOrder":True,"desiredQty":1,"completedQty":0,
    }
    c.run_cli=lambda *a,**k: SimpleNamespace(
        code=0,
        output=(
            "> cart created id=demo\n"
            "> cart assigned\n"
            "> datacenter bhs configured\n"
            "> error: OVHcloud API error (status code 400): Client::BadRequest: "
            "\"the plan '27skle06-v1' was not found in the catalog 'ecoProd' id:'9959'\"\n"
        ),
    )
    c._perform_single_order(tid,"bhs","P1M","default",{
        "reservedAmount":0.0,"currency":"EUR","baseAmount":0.0,
    })
    assert not c.targets[tid].get("review")
    assert c.targets[tid]["autoOrder"] is False
    assert c.targets[tid]["lastOrderResult"]=="catalog_rejected"
    assert c.targets[tid]["catalogPresent"] is False
    assert not c._active_order_path(tid).exists()
    assert not c._review_lock_path(tid).exists()

js=(root/"ui"/"app.js").read_text(encoding="utf-8")
assert "function orphanTargetRows()" in js
assert "⚠ 当前产品目录已无此目标" in js
assert "审核 / 设置" in js
assert "availability ≠ 当前可购买" in js
assert "目录外 raw availability 仅作诊断，不计入当前库存" in js
assert "✓ 订单配置有效" in js
assert "removeOrphanTarget" in js
print("v0.25 orphan target / review regression: OK")
