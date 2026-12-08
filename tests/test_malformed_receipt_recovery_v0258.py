from pathlib import Path
import tempfile
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import KimsufiStockCommander as ksc

Commander=ksc.Commander
atomic_write_json=ksc.atomic_write_json
durable_write_text=ksc.durable_write_text


def seed_legacy_partial_receipt(root, *, tid, persisted_completed=0):
    c=Commander(root,demo=True)
    c.settings["autoOrderArmed"]=True
    c.targets[tid]={
        "id":tid,"productFamily":"eco","category":"kimsufi",
        "planCode":"legacy","name":"Legacy partial receipt",
        "memory":"ram","storage":"disk",
        "watch":True,"autoOrder":True,"review":False,
        "desiredQty":1,"completedQty":persisted_completed,
        "resolvedPriceAmount":10.0,"resolvedPriceCurrency":"EUR",
    }
    atomic_write_json(c.settings_path,c.settings)
    atomic_write_json(c.targets_path,c.targets)
    durable_write_text(
        c._active_order_path(tid),
        "ACTIVE ORDER\n"
        "Started=2026-11-19T12:00:00+00:00\n"
        f"Target={tid}\nDatacenter=gra\nPrice=P1M/default\n"
        "BudgetReserve=11.00 EUR\n"
    )
    # Simulate the old pre-atomic receipt writer crashing after part of the file
    # reached the final path. It includes budget fields but lacks the final\n    # Confirmation/OrderId success proof.
    partial=c.data/"receipts"/f"{c._target_hash(tid)}-success-001.txt"
    partial.write_text(
        "SUCCESS\n"
        "Time=2026-11-19T12:00:01+00:00\n"
        f"Target={tid}\nCurrency=EUR\nBudgetReserve=11.00\n",
        encoding="utf-8",
    )
    return partial


def seed_stale_legacy_ledger(root, receipt_name, tid):
    atomic_write_json(
        root/"data"/"budget-ledger.json",
        [{
            "receipt":receipt_name,
            "time":"2026-11-19T12:00:01+00:00",
            "targetId":tid,
            "currency":"EUR",
            "baseAmount":10.0,
            "reservedAmount":11.0,
            "priceDuration":"P1M",
            "priceMode":"default",
        }],
    )


def test_legacy_partial_receipt_forces_review_and_global_disarm():
    with tempfile.TemporaryDirectory() as td:
        root=Path(td);(root/"ui").mkdir()
        tid="legacy-partial|ram|disk"
        partial=seed_legacy_partial_receipt(root,tid=tid)
        restarted=Commander(root,demo=True)
        t=restarted.targets[tid]
        assert t["completedQty"]==0,t
        assert t["review"] is True,t
        assert t["autoOrder"] is False,t
        assert t["lastOrderResult"]=="review",t
        assert restarted.settings["autoOrderArmed"] is False
        assert restarted._review_lock_path(tid).exists()
        assert restarted._active_order_path(tid).exists()
        assert partial.exists()
        assert not any(x.get("receipt")==partial.name for x in restarted.budget_ledger)


def test_readding_target_cannot_treat_malformed_receipt_as_quota():
    with tempfile.TemporaryDirectory() as td:
        root=Path(td);(root/"ui").mkdir()
        tid="legacy-readd|ram|disk"
        c=Commander(root,demo=True)
        c.settings["autoOrderArmed"]=True
        atomic_write_json(c.settings_path,c.settings)
        partial=c.data/"receipts"/f"{c._target_hash(tid)}-success-001.txt"
        partial.write_text(
            "SUCCESS\nTime=2026-11-19T12:00:01+00:00\n"
            f"Target={tid}\nCurrency=EUR\nBudgetReserve=11.00\n",
            encoding="utf-8",
        )

        t=c.upsert_target({
            "planCode":"legacy-readd","name":"Legacy re-add",
            "memory":"ram","storage":"disk",
            "watch":True,"autoOrder":True,"desiredQty":1,
        })
        assert t["completedQty"]==0,t
        assert t["review"] is True,t
        assert t["autoOrder"] is False,t
        assert c.settings["autoOrderArmed"] is False
        assert c._review_lock_path(tid).exists()


def test_confirmed_legacy_partial_receipt_is_quarantined_and_rebuilt():
    with tempfile.TemporaryDirectory() as td:
        root=Path(td);(root/"ui").mkdir()
        tid="legacy-confirmed|ram|disk"
        partial=seed_legacy_partial_receipt(root,tid=tid)
        seed_stale_legacy_ledger(root,partial.name,tid)
        c=Commander(root,demo=True)
        assert any(x.get("receipt")==partial.name for x in c.budget_ledger)
        result=c.clear_review(tid,"order_confirmed")

        assert result["completedQty"]==1,result
        assert result["review"] is False,result
        assert result["autoOrder"] is False,result
        quarantined=list((c.data/"receipts").glob(partial.name+".review-order_confirmed-*.invalid"))
        assert len(quarantined)==1,quarantined
        qtext=quarantined[0].read_text(encoding="utf-8")
        assert "BudgetReserve=11.00" in qtext
        assert "Confirmation=" not in qtext
        receipts=c._receipt_glob(tid)
        assert len(receipts)==1,receipts
        assert receipts[0].name==partial.name
        assert c._success_receipt_validation_error(receipts[0],tid)==""
        rebuilt=receipts[0].read_text(encoding="utf-8")
        assert "ManualReviewResolution=order_confirmed" in rebuilt
        assert len(c.budget_ledger)==1,c.budget_ledger
        assert c.budget_ledger[0].get("receipt")==receipts[0].name,c.budget_ledger
        assert abs(float(c.budget_ledger[0].get("reservedAmount",0))-11.0)<1e-9
        assert c.budget_ledger[0].get("time")!="2026-11-19T12:00:01+00:00",c.budget_ledger
        assert not c._review_lock_path(tid).exists()
        assert not c._active_order_path(tid).exists()


def test_no_order_legacy_partial_receipt_is_quarantined_without_success():
    with tempfile.TemporaryDirectory() as td:
        root=Path(td);(root/"ui").mkdir()
        tid="legacy-no-order|ram|disk"
        partial=seed_legacy_partial_receipt(root,tid=tid,persisted_completed=1)
        seed_stale_legacy_ledger(root,partial.name,tid)
        c=Commander(root,demo=True)
        assert c.targets[tid]["completedQty"]==1, c.targets[tid]
        result=c.clear_review(tid,"no_order")

        assert result["completedQty"]==0,result
        assert result["review"] is False,result
        assert c._receipt_glob(tid)==[]
        quarantined=list((c.data/"receipts").glob(partial.name+".review-no_order-*.invalid"))
        assert len(quarantined)==1,quarantined
        assert c.budget_ledger==[]
        assert not any(x.get("receipt")==partial.name for x in c.budget_ledger)
        assert not c._review_lock_path(tid).exists()
        assert not c._active_order_path(tid).exists()


if __name__=="__main__":
    test_legacy_partial_receipt_forces_review_and_global_disarm()
    test_readding_target_cannot_treat_malformed_receipt_as_quota()
    test_confirmed_legacy_partial_receipt_is_quarantined_and_rebuilt()
    test_no_order_legacy_partial_receipt_is_quarantined_without_success()
    print("v0.25.8 malformed historical receipt recovery regression: OK")
