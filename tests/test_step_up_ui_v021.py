from pathlib import Path

root=Path(__file__).resolve().parents[1]
js=(root/'ui'/'app.js').read_text(encoding='utf-8')
html=(root/'ui'/'index.html').read_text(encoding='utf-8')
css=(root/'ui'/'styles.css').read_text(encoding='utf-8')

assert 'id="adminAuthDialog"' not in html
assert 'id="authElevate"' not in html
assert 'id="authDowngrade"' not in html
assert '提升为 Admin' not in html
assert '降回 Read' not in html
assert "function showAdminDialog(){return Promise.reject" in js
assert "state.auth.role='admin'" in js
assert "当前 API Token 已认证；所有 API Token 都是同等全权限。" in js
assert "data.error==='admin_required'" in js  # compatibility error only; no elevation retry
assert "requestAdminAuthorization" in js
assert 'data-admin-action="刷新服务器目录"' in html
assert 'data-admin-action="控制自动下单总开关"' in html
print('v0.25.6 browser single-boundary auth regression: OK')
