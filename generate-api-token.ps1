# Kimsufi Stock Commander token helper
# Compatible with Windows PowerShell 5.1 and PowerShell 7.
#
# v0.25.7 security model:
#   - one optional API authentication boundary;
#   - the current credential name is KSC_API_TOKEN;
#   - no Read/Admin privilege ladder or legacy token generation;
#   - default generation NEVER modifies persistent User environment.
#
# Examples:
#   powershell -File .\generate-api-token.ps1
#   powershell -File .\generate-api-token.ps1 -SetUserEnvironment
#   powershell -File .\generate-api-token.ps1 -ClearUserEnvironment

$ErrorActionPreference = "Stop"

$TokenName = "KSC_API_TOKEN"
$SetUserEnvironment = $false
$ClearUserEnvironment = $false

function Convert-ToBoolean([string]$Value) {
  if($null -eq $Value) { return $true }
  switch($Value.Trim().ToLowerInvariant()) {
    '1'     { return $true }
    'true'  { return $true }
    'yes'   { return $true }
    'on'    { return $true }
    '0'     { return $false }
    'false' { return $false }
    'no'    { return $false }
    'off'   { return $false }
    default { throw "无效布尔值 '$Value'。可用：true/false, yes/no, 1/0, on/off。" }
  }
}

for($i = 0; $i -lt $args.Count; $i++) {
  $arg = [string]$args[$i]
  switch -Regex ($arg) {
    '^-SetUserEnvironment$' {
      if($i + 1 -lt $args.Count -and -not ([string]$args[$i + 1]).StartsWith('-')) {
        $i++
        $SetUserEnvironment = Convert-ToBoolean ([string]$args[$i])
      } else {
        $SetUserEnvironment = $true
      }
      continue
    }
    '^-NoSetUserEnvironment$' {
      $SetUserEnvironment = $false
      continue
    }
    '^-ClearUserEnvironment$' {
      $ClearUserEnvironment = $true
      continue
    }
    '^-Help$|^--help$|^-h$|^/\?$' {
      Write-Host "Kimsufi Stock Commander Token Generator" -ForegroundColor Cyan
      Write-Host ""
      Write-Host "默认：生成一个 KSC_API_TOKEN，仅打印，不修改持久环境。" -ForegroundColor Green
      Write-Host ""
      Write-Host "用法："
      Write-Host "  powershell -File .\generate-api-token.ps1"
      Write-Host "  powershell -File .\generate-api-token.ps1 -SetUserEnvironment"
      Write-Host "  powershell -File .\generate-api-token.ps1 -ClearUserEnvironment"
      exit 0
    }
    default {
      throw "未知参数 '$arg'。使用 -Help 查看用法。"
    }
  }
}

if($ClearUserEnvironment) {
  foreach($name in @("KSC_API_TOKEN","KSC_READ_TOKEN","KSC_ADMIN_TOKEN")) {
    [Environment]::SetEnvironmentVariable($name, $null, "User")
    Remove-Item ("Env:" + $name) -ErrorAction SilentlyContinue
  }
  Write-Host "已清除当前用户和当前 PowerShell 进程中的 KSC_API_TOKEN / KSC_READ_TOKEN / KSC_ADMIN_TOKEN。" -ForegroundColor Green
  if($args.Count -eq 1) { exit 0 }
}

function New-KscToken {
  $bytes = New-Object byte[] 32
  $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
  try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
  return [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+','-').Replace('/','_')
}

$token = New-KscToken

if($SetUserEnvironment) {
  [Environment]::SetEnvironmentVariable($TokenName, $token, "User")
  Write-Host "已按显式要求写入当前用户环境变量 $TokenName。请重启 Commander/Tray 后生效。" -ForegroundColor Yellow
} else {
  Write-Host "未修改任何持久环境变量。" -ForegroundColor Green
}

Write-Host ""
Write-Host "API Token ($TokenName)：" -ForegroundColor Cyan
Write-Host $token -ForegroundColor Yellow
Write-Host ""
Write-Host "当前模型：单层全权限 Token。可信 LAN/VPN 可直接关闭 authEnabled，不需要 Token。" -ForegroundColor DarkYellow
