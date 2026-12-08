from pathlib import Path
import errno
import tempfile
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import KimsufiStockCommander as ksc

Commander = ksc.Commander


def with_marker_failure(fn, *, disk_full=False):
    original = ksc.durable_write_text
    err = OSError(errno.ENOSPC, "simulated disk full") if disk_full else OSError("simulated marker I/O failure")
    ksc.durable_write_text = lambda *a, **k: (_ for _ in ()).throw(err)
    try:
        fn()
    finally:
        ksc.durable_write_text = original


def test_eco_active_marker_failure_never_enters_checkout_or_review():
    with tempfile.TemporaryDirectory() as td:
        app=Path(td); (app/"ui").mkdir()
        c=Commander(app,demo=True)
        tid="eco|ram|disk"
        c.targets[tid]={
            "id":tid,"productFamily":"eco","planCode":"eco","name":"Eco",
            "memory":"ram","storage":"disk","autoOrder":True,"review":False,
            "desiredQty":1,"completedQty":0,
        }
        calls=[]
        c.run_cli=lambda *a,**k: calls.append(a) or (_ for _ in ()).throw(AssertionError("checkout must not run"))
        with_marker_failure(lambda: c._perform_single_order(
            tid,"gra","P1M","default",{"reservedAmount":10.0,"currency":"EUR","baseAmount":10.0}
        ))
        assert calls==[]
        assert c.targets[tid]["autoOrder"] is False
        assert c.targets[tid]["lastOrderResult"]=="active_marker_write_failed"
        assert c.targets[tid].get("review") is False
        assert not c._review_lock_path(tid).exists()
        assert not c._active_order_path(tid).exists()


def test_vps_active_marker_failure_never_creates_cart_or_review():
    with tempfile.TemporaryDirectory() as td:
        app=Path(td); (app/"ui").mkdir()
        c=Commander(app,demo=True)
        tid="vps|marker"
        c.targets[tid]={
            "id":tid,"productFamily":"vps","planCode":"vps-marker","name":"VPS",
            "vpsOs":"Debian 13","resolvedVpsOptions":[],"autoOrder":True,"review":False,
            "desiredQty":1,"completedQty":0,
        }
        calls=[]
        c._create_public_pricing_cart=lambda: calls.append("cart") or "impossible"
        with_marker_failure(lambda: c._perform_single_vps_order(
            tid,"waw","P1M","default",{"reservedAmount":5.0,"currency":"EUR","baseAmount":5.0}
        ))
        assert calls==[]
        assert c.targets[tid]["autoOrder"] is False
        assert c.targets[tid]["lastOrderResult"]=="active_marker_write_failed"
        assert c.targets[tid].get("review") is False
        assert not c._review_lock_path(tid).exists()


def test_baremetal_active_marker_failure_never_creates_cart_or_review():
    with tempfile.TemporaryDirectory() as td:
        app=Path(td); (app/"ui").mkdir()
        c=Commander(app,demo=True)
        tid="baremetalServers|marker.ram.disk"
        c.product_catalogs["baremetalServers"]=[{
            "id":tid,"planCode":"bm-marker","regionChoices":["europe"],
        }]
        c.targets[tid]={
            "id":tid,"productFamily":"baremetalServers","planCode":"bm-marker","name":"BM",
            "dedicatedOs":"none_64.en","resolvedBaremetalOptions":[],"autoOrder":True,"review":False,
            "desiredQty":1,"completedQty":0,
        }
        calls=[]
        c._create_public_pricing_cart=lambda: calls.append("cart") or "impossible"
        with_marker_failure(lambda: c._perform_single_baremetal_order(
            tid,"gra","P1M","default",{"reservedAmount":100.0,"currency":"EUR","baseAmount":100.0}
        ))
        assert calls==[]
        assert c.targets[tid]["autoOrder"] is False
        assert c.targets[tid]["lastOrderResult"]=="active_marker_write_failed"
        assert c.targets[tid].get("review") is False
        assert not c._review_lock_path(tid).exists()


def test_eco_precheckout_order_log_failure_never_runs_notifier_or_review():
    with tempfile.TemporaryDirectory() as td:
        app=Path(td); (app/"ui").mkdir()
        c=Commander(app,demo=True)
        tid="eco-logfail|ram|disk"
        c.targets[tid]={
            "id":tid,"productFamily":"eco","planCode":"eco","name":"Eco",
            "memory":"ram","storage":"disk","autoOrder":True,"review":False,
            "desiredQty":1,"completedQty":0,
        }
        # Point orders_path at an existing directory so the pre-run append fails
        # deterministically before run_cli can start.
        c.orders_path = c.data
        calls=[]
        c.run_cli=lambda *a,**k: calls.append(a) or (_ for _ in ()).throw(
            AssertionError("notifier must not run after local precheckout log failure")
        )

        c._perform_single_order(
            tid,"gra","P1M","default",
            {"reservedAmount":10.0,"currency":"EUR","baseAmount":10.0},
        )

        assert calls==[]
        assert c.targets[tid]["autoOrder"] is False
        assert c.targets[tid]["lastOrderResult"]=="precheckout_log_write_failed"
        assert c.targets[tid].get("review") is False
        assert not c._review_lock_path(tid).exists()
        assert not c._active_order_path(tid).exists()


def test_disk_full_marker_failure_enters_storage_degraded_not_financial_review():
    with tempfile.TemporaryDirectory() as td:
        app=Path(td); (app/"ui").mkdir()
        c=Commander(app,demo=True)
        tid="eco-diskfull|ram|disk"
        c.settings["autoOrderArmed"]=True
        c.targets[tid]={
            "id":tid,"productFamily":"eco","planCode":"eco","name":"Eco",
            "memory":"ram","storage":"disk","autoOrder":True,"review":False,
            "desiredQty":1,"completedQty":0,
        }
        with_marker_failure(lambda: c._perform_single_order(
            tid,"gra","P1M","default",{"reservedAmount":10.0,"currency":"EUR","baseAmount":10.0}
        ), disk_full=True)
        assert c.storage_writable is False
        assert c.settings["autoOrderArmed"] is False
        assert c.targets[tid].get("review") is False
        assert not c._review_lock_path(tid).exists()


if __name__=="__main__":
    test_eco_active_marker_failure_never_enters_checkout_or_review()
    test_vps_active_marker_failure_never_creates_cart_or_review()
    test_baremetal_active_marker_failure_never_creates_cart_or_review()
    test_eco_precheckout_order_log_failure_never_runs_notifier_or_review()
    test_disk_full_marker_failure_enters_storage_degraded_not_financial_review()
    print("v0.25.8 precheckout active-marker failure classification: OK")
