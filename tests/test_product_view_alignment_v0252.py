from pathlib import Path

root = Path(__file__).resolve().parents[1]
html = (root / "ui" / "index.html").read_text(encoding="utf-8")
js = (root / "ui" / "app.js").read_text(encoding="utf-8")
css = (root / "ui" / "styles.css").read_text(encoding="utf-8")

# Product view keeps the same operational concepts visible for VPS/Bare Metal
# as the Eco table instead of using the old 12-column reduced schema.
for label in (
    "付款策略", "周期价估算", "当前库存", "订单配置", "策略命中",
    "Watch Index", "监控", "自动下单", "优先级", "目标 / 完成",
    "预算占用", "状态", "操作",
):
    assert label in html, label

assert 'colspan="18"' in html
assert 'colspan="18"' in js
assert "function productPaymentHtml" in js
assert "function productPeriodEstimateHtml" in js
assert "function productOrderConfigHtml" in js
assert "function productStrategyHtml" in js
assert "function productWatchIndexHtml" in js
assert "function productBudgetHtml" in js
assert "function datacenterStrategyDecision" in js
assert "即时库存行" in js
assert ".product-table{min-width:2200px}" in css

print("v0.25.2 product view field alignment: OK")
