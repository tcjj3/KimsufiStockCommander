from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
S = (ROOT / "KimsufiTray.ps1").read_text(encoding="utf-8-sig")

# Core async transport remains intact.
assert 'Add-Type -AssemblyName System.Net.Http' in S
assert '$script:HttpClient = New-Object System.Net.Http.HttpClient' in S
assert '$script:HttpClient.Timeout = [TimeSpan]::FromSeconds' in S
assert '$script:PendingHttp = New-Object System.Collections.ArrayList' in S
assert 'function Start-HttpRequest' in S
assert 'function Process-PendingHttp' in S
assert 'function Start-ConnectionProbe' in S
assert 'function Start-StatePoll' in S
assert 'function Dispatch-HttpCompletion' in S
assert "'probe-health'" in S and "'probe-auth'" in S and "'state'" in S and "'admin-post'" in S
assert "'admin-verify'" not in S
assert 'GetNewClosure' not in S
assert 'function Start-CommanderGetAsync' in S
assert 'function Start-CommanderPostAsync' in S
assert '$script:StatePollInFlight = $false' in S
assert '$script:ProbeInFlight = $false' in S
assert '$script:AdminActionInFlight = $false' in S
assert '$networkPump.Interval = 100' in S
assert '$timer.add_Tick({ Start-StatePoll })' in S

# Runtime menu callbacks must not block on synchronous web calls.
action_start = S.index('function Invoke-AdminAction')
action_end = S.index('try { Start-CommanderBackend }', action_start)
action_block = S[action_start:action_end]
assert 'Invoke-RestMethod' not in action_block
assert 'Test-CommanderSync' not in action_block
assert 'Start-AdminPost' in action_block
assert 'Get-EffectiveApiToken' in action_block

pump_start = S.index('# Network completion pump.')
exit_start = S.index('$exitTrayItem.add_Click({', pump_start)
runtime_block = S[pump_start:exit_start]
assert 'Invoke-RestMethod' not in runtime_block
assert 'Start-StatePoll' in runtime_block

# Synchronous helpers are retained only for local backend startup/probing before UI runtime.
assert 'function Invoke-CommanderGetSync' in S
assert 'function Test-CommanderSync' in S
start_backend = S[S.index('function Start-CommanderBackend'):S.index('function Start-HttpRequest')]
assert 'Test-CommanderSync' in start_backend

# Removed Read/Admin elevation/demotion state must stay removed.
for obsolete in ('$demoteItem', '$script:SessionAdminToken', 'Show-AdminElevationDialog', "'admin-verify'"):
    assert obsolete not in S, obsolete

print('v0.25.7 Tray async single-token network regression: OK')
