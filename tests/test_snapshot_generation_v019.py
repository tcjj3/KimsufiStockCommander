import sys, tempfile, threading
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from KimsufiStockCommander import Commander


def make_commander(td):
    r = Path(td)
    (r / "ui").mkdir()
    c = Commander(r, demo=True)
    c.catalog = [{"id":"p|m|s","planCode":"p","name":"P","memory":"m","storage":"s","price":1.0,"currency":"EUR","datacenters":[]}]
    c.catalog_row_orderability = lambda row: {"status":"orderable","orderable":True,"reason":"ok"}
    c.estimate_catalog_row_price = lambda *a, **k: {"complete":True,"amount":1,"currency":"EUR","duration":"P1M","mode":"default","baseAmount":1,"optionAmount":0}
    return c


def test_generation_increments_and_next_snapshot_sees_save():
    with tempfile.TemporaryDirectory() as td:
        c = make_commander(td)
        c.snapshot()
        rev0 = c.snapshot_generation
        c.upsert_target({"planCode":"p","name":"P","memory":"m","storage":"s","price":1,"watch":True,"autoOrder":False,"desiredQty":1})
        assert c.snapshot_generation > rev0
        b = c.snapshot()
        assert b["targets"]["p|m|s"]["watch"] is True
        assert b["stateRevision"] == c.snapshot_generation


def test_inflight_old_snapshot_cannot_overwrite_newer_revision():
    with tempfile.TemporaryDirectory() as td:
        c = make_commander(td)
        c.upsert_target({"planCode":"p","name":"P","memory":"m","storage":"s","price":1,"watch":False,"autoOrder":False,"desiredQty":1})

        original_build = c._build_snapshot
        first_candidate_ready = threading.Event()
        release_first = threading.Event()
        build_calls = {"n": 0}

        def controlled_build():
            build_calls["n"] += 1
            candidate = original_build()
            if build_calls["n"] == 1:
                # Candidate now contains the old watch=False state. Hold it here
                # while a real mutating API advances snapshot_generation.
                first_candidate_ready.set()
                assert release_first.wait(3)
            return candidate

        c._build_snapshot = controlled_build
        result = {}
        error = {}

        def build_in_background():
            try:
                result["snapshot"] = c.snapshot()
            except Exception as e:
                error["error"] = e

        t = threading.Thread(target=build_in_background)
        t.start()
        assert first_candidate_ready.wait(3)

        old_generation = c.snapshot_generation
        c.upsert_target({"planCode":"p","name":"P","memory":"m","storage":"s","price":1,"watch":True,"autoOrder":False,"desiredQty":1})
        assert c.snapshot_generation > old_generation
        release_first.set()
        t.join(timeout=5)
        assert not t.is_alive()
        assert "error" not in error, error

        snap = result["snapshot"]
        assert build_calls["n"] >= 2, build_calls
        assert snap["targets"]["p|m|s"]["watch"] is True, snap
        assert snap["stateRevision"] == c.snapshot_generation, snap
        assert c.snapshot_cache_generation == c.snapshot_generation
        assert c.snapshot_cache["targets"]["p|m|s"]["watch"] is True


if __name__ == "__main__":
    test_generation_increments_and_next_snapshot_sees_save()
    test_inflight_old_snapshot_cannot_overwrite_newer_revision()
    print("v0.25.8 snapshot generation/race regression: OK")
