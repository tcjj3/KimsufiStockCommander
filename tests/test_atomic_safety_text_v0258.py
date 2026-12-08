from pathlib import Path
import tempfile
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import KimsufiStockCommander as ksc


def tmp_siblings(path):
    return list(path.parent.glob(path.name + ".tmp.*"))


def test_safety_text_replace_failure_never_publishes_partial_record():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        path = root / "receipt-success-001.txt"
        path.write_text("OLD COMPLETE\n", encoding="utf-8")

        original_replace = ksc.os.replace
        def fail_replace(src, dst):
            raise OSError("simulated crash/failure before atomic publish")
        ksc.os.replace = fail_replace
        try:
            try:
                ksc.durable_write_text(path, "NEW COMPLETE\nBudgetReserve=10.00 EUR\n")
                raise AssertionError("replace failure must propagate")
            except OSError as e:
                assert "atomic publish" in str(e)
        finally:
            ksc.os.replace = original_replace

        assert path.read_text(encoding="utf-8") == "OLD COMPLETE\n"
        assert tmp_siblings(path) == []


def test_new_safety_record_is_absent_if_atomic_publish_fails():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        path = root / "new-success-001.txt"
        original_replace = ksc.os.replace
        ksc.os.replace = lambda src, dst: (_ for _ in ()).throw(OSError("replace failed"))
        try:
            try:
                ksc.durable_write_text(path, "SUCCESS\nBudgetReserve=10.00 EUR\n")
                raise AssertionError("replace failure must propagate")
            except OSError:
                pass
        finally:
            ksc.os.replace = original_replace

        assert not path.exists()
        assert tmp_siblings(path) == []


def test_successful_safety_publish_is_complete():
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "complete-success-001.txt"
        payload = "SUCCESS\nCurrency=EUR\nBudgetReserve=12.34\n"
        ksc.durable_write_text(path, payload)
        assert path.read_text(encoding="utf-8") == payload
        assert tmp_siblings(path) == []


if __name__ == "__main__":
    test_safety_text_replace_failure_never_publishes_partial_record()
    test_new_safety_record_is_absent_if_atomic_publish_fails()
    test_successful_safety_publish_is_complete()
    print("v0.25.8 atomic safety text persistence regression: OK")
