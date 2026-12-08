from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
S=(ROOT/"KimsufiTray.ps1").read_text(encoding="utf-8-sig")

# Windows PowerShell 5.1 treats smart quotation marks as quote delimiters.
for ch in ("“","”","‘","’"):
    assert ch not in S, f"smart quote remains in KimsufiTray.ps1: {ch!r}"

# Regression guard: the removed Admin step-up text/state must not be reintroduced
# merely to satisfy an old PowerShell syntax test.
assert '需要 Admin 权限' not in S
assert '输入 Admin Token' not in S
assert 'Show-AdminElevationDialog' not in S
print("v0.25.7 Tray PS5.1 smart-quote/single-token regression: OK")
