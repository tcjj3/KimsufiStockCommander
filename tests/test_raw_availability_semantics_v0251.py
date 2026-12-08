import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from KimsufiStockCommander import (
    find_eco_availability_config,
    classify_availability_config,
)

RAW = [
    {
        "planCode": "24ska012-sgp",
        "memory": "ram-32g-noecc-2133",
        "storage": "softraid-1x480ssd",
        "datacenters": [
            {"datacenter": "sgp", "availability": "1H-low"},
        ],
    },
    {
        "planCode": "24sk50-v1",
        "memory": "ram-64g-ecc-2400",
        "storage": "softraid-2x450nvme",
        "datacenters": [
            {"datacenter": dc, "availability": "unavailable"}
            for dc in ("bhs", "fra", "gra", "lon", "rbx", "sbg", "waw")
        ],
    },
    {
        "planCode": "24sk50-v1",
        "memory": "ram-64g-ecc-2400",
        "storage": "softraid-3x4000sa",
        "datacenters": [
            {"datacenter": dc, "availability": "unknown"}
            for dc in ("bhs", "fra", "gra", "lon", "rbx", "sbg", "waw")
        ],
    },
    {
        "planCode": "24sk50-v1",
        "memory": "ram-64g-ecc-2400",
        "storage": "softraid-2x960nvme",
        "datacenters": [
            {"datacenter": "gra", "availability": "72H"},
        ],
    },
]


def main():
    ks_a = find_eco_availability_config(
        RAW, plan_code="24ska012-sgp",
        memory="ram-32g-noecc-2133", storage="softraid-1x480ssd",
    )
    assert ks_a is not None
    assert ks_a["inStockDatacenters"] == ["sgp"]
    assert classify_availability_config(ks_a) == "immediate"

    sold_out = find_eco_availability_config(
        RAW, plan_code="24sk50-v1",
        memory="ram-64g-ecc-2400", storage="softraid-2x450nvme",
    )
    assert sold_out is not None
    assert sold_out["inStockDatacenters"] == []
    assert sold_out["orderableDatacenters"] == []
    assert classify_availability_config(sold_out) == "unavailable"

    unknown = find_eco_availability_config(
        RAW, plan_code="24sk50-v1",
        memory="ram-64g-ecc-2400", storage="softraid-3x4000sa",
    )
    assert unknown is not None
    assert unknown["inStockDatacenters"] == []
    assert unknown["orderableDatacenters"] == []
    assert classify_availability_config(unknown) == "unknown"

    delayed = find_eco_availability_config(
        RAW, plan_code="24sk50-v1",
        memory="ram-64g-ecc-2400", storage="softraid-2x960nvme",
    )
    assert delayed is not None
    assert delayed["inStockDatacenters"] == []
    assert delayed["orderableDatacenters"] == ["gra"]
    assert classify_availability_config(delayed) == "delayed"

    assert find_eco_availability_config(
        RAW, plan_code="27skle06-v1",
        memory="ram-128g-ddr4-ecc-2400", storage="softraid-4x960ssd",
    ) is None

    print("v0.25.1 raw Eco availability semantics: OK")


if __name__ == "__main__":
    main()
