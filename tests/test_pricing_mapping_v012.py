import sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from KimsufiStockCommander import Commander

def price(amount, duration="P1M", mode="default"):
    return {"duration":duration,"mode":mode,"amount":amount,"currency":"EUR","text":f"{amount:.2f} EUR"}

def main():
    with tempfile.TemporaryDirectory() as td:
        r = Path(td)
        (r/"ui").mkdir()
        c = Commander(r, demo=True)
        c.public_pricing = lambda plan, force=False: {
            "source":"test",
            "prices":[price(17.99), price(205.09,"P1Y","upfront12")],
            "options":[
                {"family":"memory","planCode":"weird-memory-24sk50","name":"32 GB ECC RAM 2400 MHz","mandatory":True,
                 "prices":[price(0),price(0,"P1Y","upfront12")]},
                {"family":"storage","planCode":"weird-disk-24sk50","name":"2 x 4 TB SATA HDD","mandatory":True,
                 "prices":[price(3),price(34.2,"P1Y","upfront12")]},
            ],
        }
        row={"id":"x","planCode":"24sk50-v1","memory":"ram-32g-ecc-2400","storage":"softraid-2x4000sa"}
        m=c.estimate_catalog_row_price(row,"P1M","default")
        y=c.estimate_catalog_row_price(row,"P1Y","upfront12")
        assert m["complete"] and m["amount"] == 20.99, m
        assert y["complete"] and y["amount"] == 239.29, y
        assert {x["matchMethod"] for x in m["options"]} == {"semantic"}



def test_mandatory_non_memory_storage_family_is_priced_and_budgeted():
    with tempfile.TemporaryDirectory() as td:
        r = Path(td)
        (r/"ui").mkdir()
        c = Commander(r, demo=True)
        plan = "24sk50-v1"
        c.public_pricing = lambda p, force=False: {
            "source":"test",
            "prices":[price(20.0)],
            "options":[
                {"family":"memory","planCode":f"ram-32g-ecc-2400-{plan}","name":"32 GB ECC RAM 2400 MHz","mandatory":True,"prices":[price(0)]},
                {"family":"storage","planCode":f"softraid-2x4000sa-{plan}","name":"2 x 4 TB SATA HDD","mandatory":True,"prices":[price(0)]},
                {"family":"bandwidth","planCode":f"bandwidth-500-{plan}","name":"500 Mbps bandwidth","mandatory":True,"prices":[price(5)]},
            ],
        }
        row = {
            "id":"bandwidth-case","planCode":plan,
            "memory":"ram-32g-ecc-2400","storage":"softraid-2x4000sa",
        }
        c.catalog = [row]
        c.targets[row["id"]] = {
            "id":row["id"],"planCode":plan,"name":"Bandwidth Case",
            "memory":row["memory"],"storage":row["storage"],
            "watch":True,"autoOrder":True,"desiredQty":1,"completedQty":0,
            "budgetReserveOverride":0.0,
        }

        estimate = c.refresh_checkout_estimate(row["id"], "P1M", "default")
        assert estimate["complete"] is True, estimate
        assert estimate["amount"] == 25.0, estimate
        assert estimate["optionAmount"] == 5.0, estimate
        by_family = {x["family"]: x for x in estimate["options"]}
        assert by_family["bandwidth"]["amount"] == 5.0, estimate

        # Historical 2026-11-30 regression: omitting mandatory bandwidth would
        # understate the order and incorrectly pass this finite budget.
        c.settings["budgetPolicy"].update({
            "enabled": True,
            "currency": "EUR",
            "totalLimit": 24.99,
            "baselineReserved": 0.0,
            "perOrderReserveCap": 0.0,
            "bufferPercent": 0.0,
            "bufferFixed": 0.0,
        })
        ok, info = c.preflight_budget(row["id"])
        assert ok is False, info
        assert info["baseAmount"] == 25.0, info
        assert info["reason"].startswith("total_budget:"), info

if __name__=="__main__":
    main()
    test_mandatory_non_memory_storage_family_is_priced_and_budgeted()
    print("v0.25.8 pricing mapping + mandatory-family budget regression: OK")