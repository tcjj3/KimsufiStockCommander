from pathlib import Path
import tempfile
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from KimsufiStockCommander import Commander


def fail_ledger(*args, **kwargs):
    raise OSError("simulated persistence failure after confirmed payment")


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
        c._append_budget_entry = fail_ledger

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
        c._perform_single_vps_order(
            tid, "waw", "P1M", "default",
            {"baseAmount": 5.0, "reservedAmount": 5.5, "currency": "EUR"},
        )

        assert len(c._receipt_glob(tid)) == 1, "confirmed payment evidence must survive"
        assert c._active_order_path(tid).exists(), "active marker must remain after persistence failure"
        assert c._review_lock_path(tid).exists(), "post-payment failure must enter persistent REVIEW"
        assert c.targets[tid]["review"] is True
        assert c.targets[tid]["autoOrder"] is False
        assert c.settings["autoOrderArmed"] is False
        assert c.targets[tid]["completedQty"] == 0, "quota cannot be claimed durable when target persistence did not complete"

        # While REVIEW exists, the ambiguity gate wins and blocks all retries.
        allowed, synced = c._sync_persistent_order_state(tid)
        assert allowed is False
        assert synced["review"] is True

        # After the operator clears REVIEW, durable receipts are reconciled before
        # any new checkout can occur, so the confirmed order closes the quota.
        c.clear_review(tid)
        c.settings["autoOrderArmed"] = True
        c.targets[tid]["autoOrder"] = True
        allowed, synced = c._sync_persistent_order_state(tid)
        assert allowed is False
        assert synced["review"] is True

        c.clear_review(tid)
        c.settings["autoOrderArmed"] = True
        c.targets[tid]["autoOrder"] = True
        allowed, synced = c._sync_persistent_order_state(tid)
        assert allowed is False
        assert synced["completedQty"] >= 1
        assert synced["autoOrder"] is False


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
        c._append_budget_entry = fail_ledger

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
        c._perform_single_baremetal_order(
            tid, "gra", "P1M", "default",
            {"baseAmount": 110.0, "reservedAmount": 121.0, "currency": "EUR"},
        )

        assert len(c._receipt_glob(tid)) == 1
        assert c._active_order_path(tid).exists()
        assert c._review_lock_path(tid).exists()
        assert c.targets[tid]["review"] is True
        assert c.targets[tid]["autoOrder"] is False
        assert c.settings["autoOrderArmed"] is False
        assert c.targets[tid]["completedQty"] == 0

        allowed, synced = c._sync_persistent_order_state(tid)
        assert allowed is False
        assert synced["completedQty"] >= 1
        assert synced["autoOrder"] is False


if __name__ == "__main__":
    test_vps_postpayment_persistence_failure_stays_fail_closed()
    print("ok VPS post-payment persistence fail-closed")
    test_baremetal_postpayment_persistence_failure_stays_fail_closed()
    print("ok Bare Metal post-payment persistence fail-closed")
