param(
    [string]$InstallPath = "",
    [switch]$KeepSource
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path

function Require-Command([string]$Name) {
    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
        throw "Required command not found in PATH: $Name"
    }
}

Require-Command git
Require-Command go
Require-Command gofmt

if (-not $InstallPath) {
    $configPath = Join-Path $repoRoot "KimsufiServer.json"
    if (Test-Path $configPath) {
        try {
            $cfg = Get-Content $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($cfg.exe) { $InstallPath = [string]$cfg.exe }
        } catch {
            Write-Warning "Could not read exe path from KimsufiServer.json: $($_.Exception.Message)"
        }
    }
}
if (-not $InstallPath) {
    $InstallPath = Join-Path $env:USERPROFILE "go\bin\kimsufi-notifier.exe"
}

$InstallPath = [System.IO.Path]::GetFullPath($InstallPath)
$installDir = Split-Path -Parent $InstallPath
New-Item -ItemType Directory -Force -Path $installDir | Out-Null

$work = Join-Path $env:TEMP "KSC-kimsufi-notifier-datacenter-fix"
if (Test-Path $work) { Remove-Item $work -Recurse -Force }

Write-Host "[1/5] Clone upstream kimsufi-notifier"
git clone --depth 1 https://github.com/TheoBrigitte/kimsufi-notifier.git $work
if ($LASTEXITCODE -ne 0) { throw "git clone failed" }

Push-Location $work
try {
    $upstreamCommit = (git rev-parse HEAD).Trim()
    Write-Host "      upstream commit: $upstreamCommit"

    $sourcePath = Join-Path $work "pkg\kimsufi\order.go"
    $source = Get-Content $sourcePath -Raw -Encoding UTF8

    $guard = 'option.Label == kimsufiorder.ConfigurationLabelDatacenter'
    if ($source -notmatch [regex]::Escape($guard)) {
        Write-Host "[2/5] Patch automatic item configuration"
        $pattern = '(?m)(^\s*for _, option := range itemConfigurationOptions \{\r?\n)'
        $replacement = @'
$1		// dedicated_datacenter is intentionally configured later by the
		// datacenter retry loop. Auto-configuring a single allowed value here
		// makes the loop add the same custom field twice and OVH rejects it.
		if option.Label == kimsufiorder.ConfigurationLabelDatacenter {
			continue
		}

'@
        $patched = [regex]::Replace($source, $pattern, $replacement, 1)
        if ($patched -eq $source) {
            throw "Patch anchor not found; upstream order.go changed. Refusing to build an unverified binary."
        }
        Set-Content $sourcePath -Value $patched -Encoding UTF8 -NoNewline
    } else {
        Write-Host "[2/5] Upstream source already contains datacenter guard"
    }

    Write-Host "[3/5] gofmt + build"
    gofmt -w $sourcePath
    if ($LASTEXITCODE -ne 0) { throw "gofmt failed" }

    $built = Join-Path $work "kimsufi-notifier-patched.exe"
    go build -trimpath -o $built .
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $built)) { throw "go build failed" }

    Write-Host "[4/5] Backup and install"
    if (Test-Path $InstallPath) {
        $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
        $backup = "$InstallPath.bak-$stamp"
        Copy-Item $InstallPath $backup -Force
        Write-Host "      backup: $backup"
    }
    Copy-Item $built $InstallPath -Force

    Write-Host "[5/5] Verify binary"
    & $InstallPath version
    if ($LASTEXITCODE -ne 0) { throw "patched binary failed version check" }

    Write-Host ""
    Write-Host "Patched kimsufi-notifier installed successfully:" -ForegroundColor Green
    Write-Host "  $InstallPath"
    Write-Host "Fix: dedicated_datacenter is no longer auto-configured before the datacenter retry loop."
} finally {
    Pop-Location
    if (-not $KeepSource -and (Test-Path $work)) {
        Remove-Item $work -Recurse -Force
    } elseif ($KeepSource) {
        Write-Host "Patched source kept at: $work"
    }
}
