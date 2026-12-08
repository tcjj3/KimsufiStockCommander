from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
py = (ROOT / "KimsufiStockCommander.py").read_text(encoding="utf-8")
js = (ROOT / "ui" / "app.js").read_text(encoding="utf-8")
html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")

assert 'def clear_review(self, target_id: str, resolution: str = "")' in py
assert "resolution not in {\"no_order\", \"order_confirmed\"}" in py
assert 'str(payload.get("resolution", ""))' in py
assert 'ManualReviewResolution=order_confirmed' in py
assert 'Cannot clear REVIEW: durable success receipt(s) are not represented' in py

assert 'id="clearReview"' in html
assert '确认未成交 · 解除 REVIEW' in html
assert 'id="confirmReviewOrder"' in html
assert '确认已成交 · 登记并解除 REVIEW' in html

assert "resolution:'no_order'" in js
assert "resolution:'order_confirmed'" in js
assert "$('#confirmReviewOrder').disabled=!t.review" in js
assert '本次 REVIEW 没有产生新的订单/付款' in js
assert '不会凭空创建 success receipt' in js
assert '本次 REVIEW 确实产生了订单/付款' in js

# The old ambiguous one-button contract must not return.
assert "POST',{id});$('#advancedDialog').close();await refreshState(false);toast('REVIEW 已清除')" not in js

print("v0.25.8 explicit REVIEW resolution UI/API contract: OK")
