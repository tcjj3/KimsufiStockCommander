from pathlib import Path
import tempfile
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from KimsufiStockCommander import Commander


def test_eco_catalog_refresh_uses_one_aggregate_availability_request():
    with tempfile.TemporaryDirectory() as td:
        app = Path(td)
        (app / "ui").mkdir()
        c = Commander(app, demo=True)
        c.settings["productFamilies"] = ["eco"]

        calls = []
        def public(method, path, query=None, body=None, timeout=45):
            calls.append((method, path, query))
            if path == "/dedicated/server/datacenter/availabilities":
                # Return enough data for a couple of demo plans. Missing plans are
                # allowed to stay unavailable; this test is about request shape.
                return [
                    {
                        "planCode":"26skle01","memory":"ram-16g-ecc-1333",
                        "storage":"softraid-2x480ssd",
                        "datacenters":[{"datacenter":"gra","availability":"1H-high"}],
                    },
                    {
                        "planCode":"26skle02","memory":"ram-32g-ecc-1333",
                        "storage":"softraid-2x480ssd",
                        "datacenters":[{"datacenter":"sbg","availability":"unavailable"}],
                    },
                ]
            raise AssertionError((method, path, query, body))

        c._ovh_public_json = public
        c.refresh_catalog()

        av_calls = [x for x in calls if x[1] == "/dedicated/server/datacenter/availabilities"]
        assert len(av_calls) == 1, av_calls
        assert av_calls[0][2] is None, av_calls
        assert c.catalog, "demo catalog should still be built"


if __name__ == "__main__":
    test_eco_catalog_refresh_uses_one_aggregate_availability_request()
    print("v0.25.8 Eco catalog aggregate availability regression: OK")
