from pathlib import Path
import tempfile
import importlib.util
import sys

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ksc_cap_v022", root / "KimsufiStockCommander.py")
mod = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)

assert mod.parse_upstream_semver("kimsufi-notifier, version 1.3.0 (branch: x)") == (1, 3, 0)
assert mod.parse_upstream_semver("v1.2.0") == (1, 2, 0)
assert mod.parse_upstream_semver("kimsufi-notifier, version n/a") is None

with tempfile.TemporaryDirectory() as td:
    r = Path(td)
    (r / "ui").mkdir()
    c = mod.Commander(r, demo=True)
    caps = c.probe_cli_capabilities(force=True)
    assert caps["version"] == "1.3.0", caps
    assert caps["multiCategoryStatus"] == "trusted", caps
    assert caps["features"]["orderListConfigurations"] is True
    assert c.non_kimsufi_cli_block_reason() == ""

with tempfile.TemporaryDirectory() as td:
    r = Path(td)
    (r / "ui").mkdir()
    c = mod.Commander(r, demo=True)
    c.demo = False
    c.cli_exists = lambda: True

    def old_cli(args, timeout=90):
        if args == ["version"]:
            return mod.CommandResult(0, "kimsufi-notifier, version 1.2.0\n", args)
        if args[:2] == ["list", "--help"]:
            return mod.CommandResult(0, "--category (allowed values: kimsufi, soyoustart, rise)\n", args)
        if args[:2] == ["check", "--help"]:
            return mod.CommandResult(0, "--list-options\n", args)
        if args[:2] == ["order", "--help"]:
            return mod.CommandResult(
                0,
                "--list-configurations --list-options --list-prices "
                "--item-option --price-duration --price-mode\n",
                args,
            )
        return mod.CommandResult(1, "unexpected", args)

    c.run_cli = old_cli
    caps = c.probe_cli_capabilities(force=True)
    assert caps["multiCategoryStatus"] == "known_old", caps
    assert "v1.3.0" in c.non_kimsufi_cli_block_reason()

with tempfile.TemporaryDirectory() as td:
    r = Path(td)
    (r / "ui").mkdir()
    c = mod.Commander(r, demo=True)
    c.demo = False
    c.cli_exists = lambda: True

    def custom_cli(args, timeout=90):
        if args == ["version"]:
            return mod.CommandResult(0, "kimsufi-notifier, version n/a\n", args)
        if args[:2] == ["list", "--help"]:
            return mod.CommandResult(0, "--category (allowed values: kimsufi, soyoustart, rise)\n", args)
        if args[:2] == ["check", "--help"]:
            return mod.CommandResult(0, "--list-options\n", args)
        if args[:2] == ["order", "--help"]:
            return mod.CommandResult(
                0,
                "--list-configurations --list-options --list-prices "
                "--item-option --price-duration --price-mode\n",
                args,
            )
        return mod.CommandResult(1, "unexpected", args)

    c.run_cli = custom_cli
    caps = c.probe_cli_capabilities(force=True)
    assert caps["versionKnown"] is False, caps
    assert caps["multiCategoryStatus"] == "unknown_version", caps
    assert c.non_kimsufi_cli_block_reason() == ""

print("v0.22 upstream capability probe regression: OK")

js = (root / "ui" / "app.js").read_text(encoding="utf-8")
assert "cliCapabilities" in js
assert "多系列需 ≥1.3.0" in js
assert "Multi-category ✓" in js


# Bounded environment audit must never cross the checkout/auth/account boundary.
with tempfile.TemporaryDirectory() as td:
    r = Path(td)
    (r / "ui").mkdir()
    c = mod.Commander(r, demo=True)
    c.settings["categories"] = ["kimsufi", "soyoustart", "rise"]
    c._perform_single_order = lambda *a, **kw: (_ for _ in ()).throw(AssertionError("audit must never checkout"))
    report = c.eco_compatibility_audit(sample_per_category=1)
    assert report["status"] in {"ok", "warnings"}, report
    assert report["safety"]["checkoutAttempted"] is False
    assert report["safety"]["authenticatedRequestsUsed"] is False
    assert report["safety"]["accountCartAssigned"] is False
    assert report["summary"]["categoriesRequested"] == 3
    assert report["summary"]["samplesChecked"] == 3
    assert {x["category"] for x in report["categoryResults"]} == {"kimsufi", "soyoustart", "rise"}
    for category in report["categoryResults"]:
        assert category["planCount"] >= 1
        assert len(category["samples"]) == 1
        sample = category["samples"][0]
        assert sample["status"] == "ok", sample
        assert sample["pricing"]["priceProfileCount"] >= 1
        assert sample["requiredConfigurations"]["safeForUnattended"] is True

print("v0.22 Eco compatibility audit regression: OK")

html = (root / "ui" / "index.html").read_text(encoding="utf-8")
js = (root / "ui" / "app.js").read_text(encoding="utf-8")
assert 'id="runEcoCompatAudit"' in html
assert "/api/diagnostics/eco-compat" in js
assert "不会读取 OVH 凭证" in js
assert "不会 checkout 或支付" in js
