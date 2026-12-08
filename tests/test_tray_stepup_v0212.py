from pathlib import Path

root = Path(__file__).resolve().parents[1]
ps = (root / "KimsufiTray.ps1").read_text(encoding="utf-8-sig")
py = (root / "KimsufiStockCommander.py").read_text(encoding="utf-8")

assert 'APP_VERSION = "0.25.6-dev"' in py
assert 'function Show-AdminElevationDialog' not in ps
assert 'SessionAdminToken' not in ps
assert 'AdminVerifyGeneration' not in ps
assert "'admin-verify'" not in ps
assert '提升为 Admin' not in ps
assert '降回 Read' not in ps
assert '已连接 · Read' not in ps
assert "Start-CommanderGetAsync '/api/state/core'" in ps
assert "Start-CommanderGetAsync '/api/state'" not in ps
assert 'function Invoke-AdminAction' in ps
assert 'Start-AdminPost $ActionLabel $Path (Get-EffectiveApiToken)' in ps
assert '$pollItem.Text = \'立即轮询\'' in ps
assert '$catalogItem.Text = \'刷新目录\'' in ps
print('v0.25.6 Tray single-boundary auth regression: OK')
