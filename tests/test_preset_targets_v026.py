from pathlib import Path
from types import SimpleNamespace
import importlib.util
import subprocess
import sys
import tempfile

root=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("ksc_v026",root/"KimsufiStockCommander.py")
mod=importlib.util.module_from_spec(spec);sys.modules[spec.name]=mod;spec.loader.exec_module(mod)

def new_commander(td):
    app=Path(td);(app/"ui").mkdir(exist_ok=True)
    c=mod.Commander(app,demo=False)
    c.settings["exe"]="fake-kimsufi-notifier.exe"
    return c

# TimeoutExpired must preserve partial upstream stdout instead of collapsing
# directly into a traceback-only REVIEW.
with tempfile.TemporaryDirectory() as td:
    c=new_commander(td)
    old_run=mod.subprocess.run
    try:
        def fake_run(*a,**k):
            raise subprocess.TimeoutExpired(a[0],180,output=b"> cart created id=x\n> cart assigned\n")
        mod.subprocess.run=fake_run
        r=c.run_cli(["order","--plan-code","demo"],timeout=180)
        assert r.code==124
        assert r.timed_out is True
        assert "> cart assigned" in r.output
        assert "commander timeout after 180s" in r.output
    finally:
        mod.subprocess.run=old_run

# Timeout before cart assignment is deterministic pre-checkout and must not
# create REVIEW or leave an active-order marker.
with tempfile.TemporaryDirectory() as td:
    c=new_commander(td)
    tid="future-plan|ram-x|disk-y"
    c.targets[tid]={"id":tid,"planCode":"future-plan","name":"Future","memory":"ram-x","storage":"disk-y","watch":True,"autoOrder":True,"desiredQty":1,"completedQty":0}
    c.run_cli=lambda *a,**k: mod.CommandResult(124,"> cart created id=x\n> commander timeout after 180s\n",a[0] if a else [],True)
    c._perform_single_order(tid,"gra","P1Y","upfront12",{"reservedAmount":0.0,"currency":"EUR","baseAmount":0.0})
    assert not c.targets[tid].get("review")
    assert c.targets[tid]["lastOrderResult"]=="precheckout_error"
    assert not c._active_order_path(tid).exists()

# Timeout after cart assignment remains genuinely ambiguous and therefore
# keeps REVIEW + active marker.
with tempfile.TemporaryDirectory() as td:
    c=new_commander(td)
    tid="assigned|ram-x|disk-y"
    c.targets[tid]={"id":tid,"planCode":"assigned","name":"Assigned","memory":"ram-x","storage":"disk-y","watch":True,"autoOrder":True,"desiredQty":1,"completedQty":0}
    c.run_cli=lambda *a,**k: mod.CommandResult(124,"> cart created id=x\n> cart assigned\n> commander timeout after 180s\n",a[0] if a else [],True)
    c._perform_single_order(tid,"gra","P1Y","upfront12",{"reservedAmount":0.0,"currency":"EUR","baseAmount":0.0})
    assert c.targets[tid].get("review") is True
    assert c._active_order_path(tid).exists()

# A future/temporarily removed Kimsufi config can be armed before it appears
# in the current catalog. Option resolution must be deferred until it returns.
with tempfile.TemporaryDirectory() as td:
    c=new_commander(td)
    c.catalog=[]
    calls=[]
    c.resolve_order_options=lambda tid:calls.append(tid)
    t=c.upsert_target({
        "productFamily":"eco","category":"kimsufi","planCode":"future-plan","name":"Future Activity",
        "memory":"ram-128g","storage":"softraid-4x960ssd","watch":True,"autoOrder":True,
        "desiredQty":2,"orderPriority":88,
    })
    assert t["watch"] is True and t["autoOrder"] is True
    assert t["lastOrderResult"]=="armed_waiting_catalog"
    assert t["catalogPresent"] is False
    assert calls==[]

js=(root/"ui"/"app.js").read_text(encoding="utf-8")
html=(root/"ui"/"index.html").read_text(encoding="utf-8")
assert "$(\"#serverRows\").innerHTML=catalogRowsHtml+orphanHtml" not in js  # selector uses single quotes
assert "$('#serverRows').innerHTML=catalogRowsHtml+orphanHtml;" in js
assert "修改目录外目标监控状态" in js
assert "已预设；等待目录恢复" in js
assert "function ecoTargetSource(id)" in js
assert "function updateProductTargetField" in js
assert "product-watch" in js and "product-auto" in js
assert "openManualEcoTarget" in js and "saveManualEcoTarget" in js
assert "预设 / 添加 Eco 目标" in html
assert "<th>监控</th>\n          <th>自动下单</th>\n          <th>优先级</th>\n          <th>目标 / 完成</th>\n          <th>预算占用</th>\n          <th>状态</th>\n          <th>高级</th>" in html
assert "id=\"vpsTargetConfig\"" in html
print("v0.26 preset targets / timeout / unified product controls: OK")
