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

    # The operator confirms the order exists. Because a durable receipt already
    # covers the active attempt, resolution must reconcile it, not count it twice.
    cleared = c.clear_review(tid, "order_confirmed")
    assert cleared["review"] is False
    assert cleared["reviewResolution"] == "order_confirmed"
    assert cleared["completedQty"] == 1
    assert cleared["autoOrder"] is False
    assert len(c._receipt_glob(tid)) == 1, "existing success receipt must not be duplicated"
    assert not c._review_lock_path(tid).exists()
    assert not c._active_order_path(tid).exists()

    entries = [x for x in c.budget_ledger if x.get("receipt") == receipt_name]
    assert len(entries) == 1, entries
    assert abs(float(entries[0]["reservedAmount"]) - expected_reserve) < 1e-9

    # Even if somebody re-checks AutoOrder after resolving REVIEW, receipt-derived
    # quota closes the checkout gate before another purchase.
    c.settings["autoOrderArmed"] = True
    c.targets[tid]["autoOrder"] = True
    allowed, synced = c._sync_persistent_order_state(tid)
    assert allowed is False
    assert synced["completedQty"] == 1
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
        # Failed atomic replace must not publish a RAM-only ledger entry.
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


def make_ambiguous_review(c, tid, *, desired=1, reserve=12.34):
    c.targets[tid] = {
        "id": tid, "productFamily": "eco", "planCode": "manual-review",
        "name": "Manual REVIEW", "watch": True, "autoOrder": False,
        "desiredQty": desired, "completedQty": 0, "review": True,
        "reviewReason": "checkout outcome ambiguous",
        "resolvedPriceAmount": 10.0, "resolvedPriceCurrency": "EUR",
    }
    durable_write_text(
        c._active_order_path(tid),
        "ACTIVE ORDER\n"
        f"Started={ksc.now_iso()}\n"
        f"Target={tid}\n"
        "Datacenter=gra\n"
        "Price=P1M/default\n"
        f"BudgetReserve={reserve:.2f} EUR\n",
    )
    durable_write_text(c._review_lock_path(tid), "REVIEW REQUIRED\n")


def test_order_confirmed_resolution_creates_missing_manual_receipt():
    with tempfile.TemporaryDirectory() as td:
        app = Path(td)
        (app / "ui").mkdir()
        c = Commander(app, demo=True)
        tid = "manual-confirmed-no-receipt"
        make_ambiguous_review(c, tid, desired=1, reserve=12.34)

        assert c._receipt_glob(tid) == []
        result = c.clear_review(tid, "order_confirmed")

        receipts = c._receipt_glob(tid)
        assert len(receipts) == 1
        text = receipts[0].read_text(encoding="utf-8")
        assert "ManualReviewResolution=order_confirmed" in text
        assert "Confirmation=operator-confirmed after REVIEW" in text
        assert result["completedQty"] == 1
        assert result["autoOrder"] is False
        assert result["lastOrderResult"] == "quota_reached"
        assert any(
            x.get("receipt") == receipts[0].name
            and abs(float(x.get("reservedAmount", 0)) - 12.34) < 1e-9
            for x in c.budget_ledger
        )
        assert not c._active_order_path(tid).exists()
        assert not c._review_lock_path(tid).exists()


def test_no_order_resolution_does_not_invent_success():
    with tempfile.TemporaryDirectory() as td:
        app = Path(td)
        (app / "ui").mkdir()
        c = Commander(app, demo=True)
        tid = "manual-no-order"
        make_ambiguous_review(c, tid, desired=2, reserve=15.0)

        result = c.clear_review(tid, "no_order")
        assert result["completedQty"] == 0
        assert result["review"] is False
        assert result["reviewResolution"] == "no_order"
        assert result["lastOrderResult"] == "review_resolved_no_order"
        assert c._receipt_glob(tid) == []
        assert c.budget_ledger == []
        assert not c._active_order_path(tid).exists()
        assert not c._review_lock_path(tid).exists()


def test_no_order_resolution_still_reconciles_preexisting_success_receipt():
    with tempfile.TemporaryDirectory() as td:
        app = Path(td)
        (app / "ui").mkdir()
        c = Commander(app, demo=True)
        tid = "manual-no-order-with-receipt"
        make_ambiguous_review(c, tid, desired=2, reserve=9.0)
        receipt = c.data / "receipts" / f"{c._target_hash(tid)}-success-001.txt"
        durable_write_text(
            receipt,
            "SUCCESS\n"
            f"Time={ksc.now_iso()}\n"
            f"Target={tid}\n"
            "PriceDuration=P1M\nPriceMode=default\n"
            "BasePrice=8.00\nCurrency=EUR\nBudgetReserve=9.00\n"
            "Confirmation=preexisting durable success\n",
        )

        result = c.clear_review(tid, "no_order")
        assert result["review"] is False
        assert result["reviewResolution"] == "no_order"
        assert result["completedQty"] == 1, result
        assert len(c._receipt_glob(tid)) == 1
        assert any(x.get("receipt") == receipt.name for x in c.budget_ledger)


def test_clear_review_requires_explicit_financial_resolution():
    with tempfile.TemporaryDirectory() as td:
        app = Path(td)
        (app / "ui").mkdir()
        c = Commander(app, demo=True)
        tid = "manual-resolution-required"
        make_ambiguous_review(c, tid)

        try:
            c.clear_review(tid)
            raise AssertionError("missing REVIEW resolution must be rejected")
        except ValueError as e:
            assert "resolution is required" in str(e)

        assert c._active_order_path(tid).exists()
        assert c._review_lock_path(tid).exists()
        assert c.targets[tid]["review"] is True


def test_clear_review_keeps_hard_stops_if_financial_reconciliation_fails():
    with tempfile.TemporaryDirectory() as td:
        app = Path(td)
        (app / "ui").mkdir()
        c = Commander(app, demo=True)
        tid = "review-reconcile-failure"
        make_ambiguous_review(c, tid, desired=2)
        c._reconcile_budget_ledger = lambda: (_ for _ in ()).throw(
            OSError("simulated budget-ledger repair failure")
        )

        try:
            c.clear_review(tid, "no_order")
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
    test_order_confirmed_resolution_creates_missing_manual_receipt()
    print("ok missing success receipt can be manually reconciled")
    test_no_order_resolution_does_not_invent_success()
    print("ok no-order REVIEW resolution")
    test_no_order_resolution_still_reconciles_preexisting_success_receipt()
    print("ok no-order resolution preserves preexisting success evidence")
    test_clear_review_requires_explicit_financial_resolution()
    print("ok explicit REVIEW resolution required")
    test_clear_review_keeps_hard_stops_if_financial_reconciliation_fails()
    print("ok REVIEW reconciliation failure stays fail-closed")
