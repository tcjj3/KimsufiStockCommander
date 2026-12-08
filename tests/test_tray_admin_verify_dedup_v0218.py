from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
tray = (ROOT / "KimsufiTray.ps1").read_text(encoding="utf-8-sig")
py = (ROOT / "KimsufiStockCommander.py").read_text(encoding="utf-8")

assert 'APP_VERSION = "0.25.7-dev"' in py

# One Tray per backend endpoint still prevents hidden duplicate clients.
assert 'KimsufiStockCommanderTray_' in tray
assert 'WaitOne(0, $false)' in tray
assert 'Release-TrayInstanceMutex' in tray

# v0.25.7 has no Read/Admin verification state machine at all.
for obsolete in (
    '$script:AdminVerifyGeneration',
    "'admin-verify'",
    'Show-AdminElevationDialog',
    'SessionAdminToken',
    '提升为 Admin',
    '降回 Read',
):
    assert obsolete not in tray, obsolete

# Authentication failure classification belongs to the one-token probe.
probe = tray[tray.index("'probe-auth' {"):tray.index("'state' {")]
assert 'if ($status -eq 401)' in probe
assert 'Token 无效或已变更' in probe
assert 'if ($status -eq 403)' in probe
assert 'Token 无效或已变更' not in probe[probe.index('if ($status -eq 403)'):]

print('v0.25.7 Tray single-instance/no-step-up regression: OK')
