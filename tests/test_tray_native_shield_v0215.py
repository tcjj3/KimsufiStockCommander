from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
tray = (ROOT / "KimsufiTray.ps1").read_text(encoding="utf-8-sig")

# The old Read/Admin elevation dialog (including its native shield decoration)
# was removed with the single-token model and must not silently return.
assert '[System.Drawing.SystemIcons]::Shield.ToBitmap()' not in tray
assert 'Commander 管理员授权' not in tray
assert 'PictureBox' not in tray
assert 'Show-AdminElevationDialog' not in tray
assert 'SessionAdminToken' not in tray
print("v0.25.7 Tray no-elevation-dialog regression: OK")
