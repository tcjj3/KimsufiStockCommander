from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
tray = (ROOT / "KimsufiTray.ps1").read_text(encoding="utf-8-sig")
py = (ROOT / "KimsufiStockCommander.py").read_text(encoding="utf-8")

assert 'APP_VERSION = "' in py
assert 'function New-HttpFailureResult' in tray
assert 'FailureKind = $kind' in tray
assert 'TaskCanceledException' in tray
assert 'function Get-HttpFailureText' in tray

# Single-token probe: only a real HTTP 401 may claim the credential is invalid.
probe = tray[tray.index("'probe-auth' {"):tray.index("'state' {")]
assert 'if ($status -eq 401)' in probe
assert '$status -eq 401 -or $status -eq 403' not in probe
invalid = probe.index('未认证：Token 无效或已变更')
assert invalid > probe.index('if ($status -eq 401)')
assert 'if ($status -eq 403)' in probe
assert '已认证，但服务器拒绝当前操作' in probe
assert '请求超时（自动重试）' in probe
assert '无法连接（自动重试）' in probe
assert '$status -ge 500' in probe

# Removed Read/Admin step-up machinery must not creep back in.
assert "'admin-verify'" not in tray
assert 'Admin Token 无效或已变更' not in tray
assert 'Show-AdminElevationDialog' not in tray

# Async completion must preserve transport-vs-HTTP semantics.
assert '$result = New-HttpFailureResult $_.Exception' in tray
assert "FailureKind = $(if ($ok) { '' } else { 'http' })" in tray

print('v0.25.7 Tray single-token network error semantics regression: OK')
