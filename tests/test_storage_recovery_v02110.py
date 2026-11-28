import errno
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from KimsufiStockCommander import Commander, _storage_capacity_error


def make_commander():
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    (root / "ui").mkdir()
    c = Commander(root, demo=True)
    return td, c


def test_disk_full_classifier():
    assert _storage_capacity_error(OSError(errno.ENOSPC, "disk full"))
    assert not _storage_capacity_error(OSError(errno.ENOENT, "missing"))


def test_log_error_never_raises_when_disk_full():
    td, c = make_commander()
    c.settings["autoOrderArmed"] = True
    class BadPath:
        def open(self, *args, **kwargs):
            raise OSError(errno.ENOSPC, "disk full")
    c.error_path = BadPath()
    c.log_error("simulated")
    assert c.storage_writable is False
    assert c.settings["autoOrderArmed"] is False
    assert c.storage_autoorder_disarmed is True
    td.cleanup()


def test_storage_recovery_keeps_autoorder_disarmed():
    td, c = make_commander()
    c.settings["autoOrderArmed"] = True
    c._mark_storage_fault(OSError(errno.ENOSPC, "disk full"), "test")
    assert c.storage_writable is False
    assert c.settings["autoOrderArmed"] is False
    assert c._probe_storage_recovery() is True
    assert c.storage_writable is True
    assert c.settings["autoOrderArmed"] is False
    assert c.storage_recovered_at
    td.cleanup()


def test_health_exposes_worker_and_storage_state():
    td, c = make_commander()
    h = c.health_status()
    assert "workerAlive" in h
    assert "storageWritable" in h
    assert "storageError" in h
    td.cleanup()


def test_maybe_order_is_blocked_while_storage_degraded():
    td, c = make_commander()
    c.storage_writable = False
    c.settings["autoOrderArmed"] = True
    tid = "plan|ram|disk"
    c.targets[tid] = {"autoOrder": True, "review": False, "desiredQty": 1, "completedQty": 0}
    called = {"n": 0}
    def bad(*args, **kwargs):
        called["n"] += 1
        raise AssertionError("checkout path must not run")
    c.catalog_row_orderability = bad
    c.maybe_order(tid, "gra")
    assert called["n"] == 0
    td.cleanup()


def test_live_worker_survives_disk_full_and_resumes():
    import time
    td, c = make_commander()
    tid = "plan|ram|disk"
    c.targets[tid] = {"watch": True, "autoOrder": False, "orderPriority": 50}
    c.catalog = [{"id": tid}]
    c.refresh_catalog = lambda: None
    calls = {"n": 0}

    def flaky_poll(target_id):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError(errno.ENOSPC, "disk full during poll")

    c.poll_target = flaky_poll
    c.start_worker()
    c.force_poll_event.set()
    deadline = time.time() + 6.0
    while time.time() < deadline and calls["n"] < 2:
        time.sleep(0.05)
    assert calls["n"] >= 2, calls
    assert c.worker_thread is not None and c.worker_thread.is_alive()
    assert c.storage_writable is True
    assert c.settings["autoOrderArmed"] is False
    c.stop_event.set()
    c.worker_thread.join(timeout=2.0)
    td.cleanup()

if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)

