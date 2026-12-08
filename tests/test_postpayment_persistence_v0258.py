from pathlib import Path
import tempfile
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import KimsufiStockCommander as ksc

Commander = ksc.Commander
durable_write_text = ksc.durable_write_text


def run_with_budget_write_failure(c, action):
    original_atomic = ksc.atomic_write_json

    def fail_budget_only(path, obj):
        if Path(path) == c.budget_ledger_path:
            raise OSError("simulated durable budget-ledger write failure")
        return original_atomic(path, obj)

    ksc.atomic_write_json = fail_budget_only
    try:
        action()
    finally:
        ksc.atomic_write_json = original_atomic


def assert_review_and_receipt_recovery(c, tid, expected_reserve):
    receipts = c._receipt_glob(tid)
    assert len(receipts) == 1, "confirmed payment evidence must survive"
    receipt_name = receipts[0].name
    assert not any(x.get("receipt") == receipt_name for x in c.budget_ledger)
    assert c._active_order_path(tid).exists(), "active marker must remain after persistence failure"
    assert c._review_lock_path(tid).exists(), "post-payment failure must enter persistent REVIEW"
    assert c.targets[tid]["review"] is True
    assert c.targets[tid]["autoOrder"] is False
    assert c.settings["autoOrderArmed"] is False
    assert c.targets[tid]["completedQty"] == 0

    # REVIEW is the first hard gate; no retry is allowed before operator action.
    allowed, synced = c._sync_persistent_order_state(tid)
    assert allowed is False
    assert synced["review"] is True

    # Clearing REVIEW is also a financial reconciliation boundary.  Receipt data
    # must be restored into both target quota and budget ledger before either
    # persistent safety marker is removed.
    cleared = c.clear_review(tid)
    assert cleared["review"] is False
    assert cleared["completedQty"] >= 1
    assert cleared["autoOrder"] is False
    assert not c._review_lock_path(tid).exists()
    assert not c._active_order_path(tid).exists()

    entries = [x for x in c.budget_ledger if x.get("receipt") == receipt_name]
    assert len(entries) == 1, entries
    assert abs(float(entries[0]["reservedAmount"]) - expected_reserve) < 1e-9

    # Even if somebody re-checks AutoOrder after clearing REVIEW, the durable
    # receipt-derived quota closes the checkout gate before another purchase.
    c.settings["autoOrderArmed"] = True
    c.targets[tid]["autoOrder"] = True
    allowed, synced = c._sync_persistent_order_state(tid)
    assert allowed is False
    assert synced["completedQty"] >= 1
    assert synced["autoOrder"] is False


def test_vps_postpayment_persistence_failure_stays_fail_closed():
    with tempfile.TemporaryDirectory() as td:
        app = Path(td)
        (app / "ui").mkdir()
        c = Commander(app, demo=True)
        tid = "vps|postpay"
        c.settings["autoOrderArmed"] = True
        c.targets[tid] = {
            "id": tid, "productFamily": "vps", "planCode": "vps-postpay",
            "name": "VPS post-payment", "vpsOs": "Debian 13",
            "vpsDatacenterRules": [{"code": "waw", "rawCode": "WAW"}],
            "resolvedVpsOptions": [],
            "watch": True, "autoOrder": True, "autoPay": True,
            "desiredQty": 1, "completedQty": 0, "review": False,
        }
        c._create_public_pricing_cart = lambda: "cart-vps"
        def signed(method, path, query=None, body=None, timeout=45):
            if path.endswith("/assign"):
                return {}
            if method == "POST" and path == "/order/cart/cart-vps/vps":
                return {"itemId": 77}
            if method == "POST" and path.startswith("/order/cart/cart-vps/item/"):
                return {}
            if method == "POST" and path == "/order/cart/cart-vps/vps/options":
                return {}
            if path == "/me/payment/method":
                return [42]
            if path == "/order/cart/cart-vps/checkout":
                return {"orderId": 12345}
            if path == "/me/order/12345/pay":
                return {}
            raise AssertionError((method, path, query, body))

        c._ovh_signed_json = signed
        run_with_budget_write_failure(
            c,
            lambda: c._perform_single_vps_order(
                tid, "waw", "P1M", "default",
                {"baseAmount": 5.0, "reservedAmount": 5.5, "currency": "EUR"},
            ),
        )
        # The failed atomic replace must not publish a RAM-only ledger entry.
        assert c.budget_ledger == []
        assert_review_and_receipt_recovery(c, tid, 5.5)


def test_baremetal_postpayment_persistence_failure_stays_fail_closed():
    with tempfile.TemporaryDirectory() as td:
        app = Path(td)
        (app / "ui").mkdir()
        c = Commander(app, demo=True)
        tid = "baremetalServers|postpay.ram.storage"
        c.settings["autoOrderArmed"] = True
        c.product_catalogs["baremetalServers"] = [{
            "id": tid, "productFamily": "baremetalServers", "planCode": "25adv-postpay",
            "memory": "ram-64g", "storage": "softraid-2x960nvme",
            "regionChoices": ["europe"],
        }]
        c.targets[tid] = {
            "id": tid, "productFamily": "baremetalServers", "planCode": "25adv-postpay",
            "name": "Bare Metal post-payment", "dedicatedOs": "none_64.en",
            "resolvedBaremetalOptions": [],
            "watch": True, "autoOrder": True, "autoPay": True,
            "desiredQty": 1, "completedQty": 0, "review": False,
        }
        c._create_public_pricing_cart = lambda: "cart-bm"
        def signed(method, path, query=None, body=None, timeout=45):
            if path.endswith("/assign"):
                return {}
            if method == "POST" and path == "/order/cart/cart-bm/baremetalServers":
                return {"itemId": 88}
            if method == "POST" and path.startswith("/order/cart/cart-bm/item/"):
                return {}
            if method == "POST" and path == "/order/cart/cart-bm/baremetalServers/options":
                return {}
            if path == "/me/payment/method":
                return [42]
            if path == "/order/cart/cart-bm/checkout":
                return {"orderId": 54321}
            if path == "/me/order/54321/pay":
                return {}
            raise AssertionError((method, path, query, body))

        c._ovh_signed_json = signed
        run_with_budget_write_failure(
            c,
            lambda: c._perform_single_baremetal_order(
                tid, "gra", "P1M", "default",
                {"baseAmount": 110.0, "reservedAmount": 121.0, "currency": "EUR"},
            ),
        )
        assert c.budget_ledger == []
        assert_review_and_receipt_recovery(c, tid, 121.0)


def test_clear_review_keeps_hard_stops_if_financial_reconciliation_fails():
    with tempfile.TemporaryDirectory() as td:
        app = Path(td)
        (app / "ui").mkdir()
        c = Commander(app, demo=True)
        tid = "review-reconcile-failure"
        c.targets[tid] = {
            "id": tid, "planCode": "demo", "watch": True, "autoOrder": False,
            "desiredQty": 2, "completedQty": 0, "review": True,
            "reviewReason": "simulated post-payment ambiguity",
        }
        durable_write_text(c._review_lock_path(tid), "REVIEW REQUIRED\n")
        durable_write_text(c._active_order_path(tid), "ACTIVE ORDER\n")
        c._reconcile_budget_ledger = lambda: (_ for _ in ()).throw(
            OSError("simulated budget-ledger repair failure")
        )

        try:
            c.clear_review(tid)
            raise AssertionError("clear_review must fail closed when budget reconciliation fails")
        except OSError as e:
            assert "budget-ledger repair failure" in str(e)

        assert c._review_lock_path(tid).exists()
        assert c._active_order_path(tid).exists()
        assert c.targets[tid]["review"] is True


if __name__ == "__main__":
    test_vps_postpayment_persistence_failure_stays_fail_closed()
    print("ok VPS post-payment persistence fail-closed")
    test_baremetal_postpayment_persistence_failure_stays_fail_closed()
    print("ok Bare Metal post-payment persistence fail-closed")
    test_clear_review_keeps_hard_stops_if_financial_reconciliation_fails()
    print("ok REVIEW clearance reconciliation fail-closed")
