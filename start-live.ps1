$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$ConfigPath = Join-Path $Root "KimsufiServer.json"
$cfg = @{ bindHost="127.0.0.1"; port=8765; openBrowser=$true }
if (Test-Path -LiteralPath $ConfigPath) {
  $raw = Get-Content -Raw -LiteralPath $ConfigPath | ConvertFrom-Json
  foreach($p in $raw.PSObject.Properties){ if($cfg.ContainsKey($p.Name)){ $cfg[$p.Name]=$p.Value } }
}
$pythonSelector = '-3'
try {
  $probe = & py.exe -3-64 -c "import struct; print(struct.calcsize('P') * 8)" 2>$null
  if ($LASTEXITCODE -eq 0 -and (($probe | Out-String).Trim() -eq '64')) {
    $pythonSelector = '-3-64'
  }
} catch {}

if ($pythonSelector -eq '-3') {
  try {
    $bits = (& py.exe -3 -c "import struct; print(struct.calcsize('P') * 8)" 2>$null | Out-String).Trim()
    if ($bits -eq '32') {
      Write-Warning "Only 32-bit Python was selected. This build can reduce peak memory, but 64-bit Python is strongly recommended."
    }
  } catch {}
}

$launchArgs = @($pythonSelector,(Join-Path $Root 'KimsufiStockCommander.py'),'--host',[string]$cfg.bindHost,'--port',[string]([int]$cfg.port))
if([bool]$cfg.openBrowser){$launchArgs += '--open-browser'}
& py.exe @launchArgs
exit $LASTEXITCODE
