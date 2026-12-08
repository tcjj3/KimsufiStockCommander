# Kimsufi Stock Commander token helper
# Compatible with Windows PowerShell 5.1 and PowerShell 7.
#
# v0.25.6 security model:
#   - one optional API authentication boundary;
#   - any configured KSC_*_TOKEN is full-control;
#   - no Read/Admin privilege ladder;
#   - default generation NEVER modifies persistent User environment.
#
# Examples:
#   powershell -File .\generate-api-token.ps1
#   powershell -File .\generate-api-token.ps1 -SetUserEnvironment
#   powershell -File .\generate-api-token.ps1 -Name KSC_READ_TOKEN
#   powershell -File .\generate-api-token.ps1 -ClearUserEnvironment
#
# Legacy -Role Read/Admin/Both/Legacy remains accepted only for compatibility.
# It no longer implies different permissions.

$ErrorActionPreference = "Stop"

$TokenName = "KSC_API_TOKEN"
$SetUserEnvironment = $false
$ClearUserEnvironment = $false
$LegacyRole = ""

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
    '^-Name$' {
      if($i + 1 -ge $args.Count) { throw "-Name 后需要环境变量名。" }
      $i++
      $TokenName = [string]$args[$i]
      continue
    }
    '^-Role$' {
      if($i + 1 -ge $args.Count) { throw "-Role 后需要 Read、Admin、Both 或 Legacy。" }
      $i++
      $LegacyRole = [string]$args[$i]
      switch($LegacyRole.Trim().ToLowerInvariant()) {
        'read'   { $TokenName = "KSC_READ_TOKEN" }
        'admin'  { $TokenName = "KSC_ADMIN_TOKEN" }
        'legacy' { $TokenName = "KSC_API_TOKEN" }
        'both'   { $TokenName = "KSC_API_TOKEN" }
        default  { throw "无效 Role '$LegacyRole'。兼容值：Read、Admin、Both、Legacy。" }
      }
      continue
    }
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
      Write-Host "  powershell -File .\generate-api-token.ps1 -Name KSC_READ_TOKEN"
      Write-Host "  powershell -File .\generate-api-token.ps1 -ClearUserEnvironment"
      Write-Host ""
      Write-Host "兼容：-Role Read/Admin/Both/Legacy。所有 Token 权限完全相同。"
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

if([string]::IsNullOrWhiteSpace($TokenName)) {
  throw "Token 环境变量名不能为空。"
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

if($LegacyRole) {
  Write-Host "提示：-Role $LegacyRole 仅作为旧参数兼容；当前服务端不存在 Read/Admin 权限差异。" -ForegroundColor DarkYellow
}

Write-Host ""
Write-Host "API Token ($TokenName)：" -ForegroundColor Cyan
Write-Host $token -ForegroundColor Yellow
Write-Host ""
Write-Host "当前模型：单层全权限 Token。可信 LAN/VPN 可直接关闭 authEnabled，不需要 Token。" -ForegroundColor DarkYellow
