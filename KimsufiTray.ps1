param(
    [string]$ConfigPath = "",
    [string]$ServerHost = "",
    [int]$ServerPort = 0
)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Net.Http

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $ConfigPath) { $ConfigPath = Join-Path $Root "KimsufiTray.json" }

$cfg = [ordered]@{
    serverScheme = "http"
    serverHost = "127.0.0.1"
    serverPort = 8765
    startBackend = $true
    backendBindHost = "127.0.0.1"
    backendPort = 8765
    allowStopBackend = $true
    requestTimeoutSeconds = 3
    notificationPollMs = 3000
    apiTokenEnv = "KSC_READ_TOKEN"
}
if (Test-Path -LiteralPath $ConfigPath) {
    try {
        $raw = Get-Content -Raw -LiteralPath $ConfigPath | ConvertFrom-Json
        foreach ($p in $raw.PSObject.Properties) {
            if ($cfg.Contains($p.Name)) { $cfg[$p.Name] = $p.Value }
        }
    } catch {
        [System.Windows.Forms.MessageBox]::Show("无法读取 Tray 配置：$($_.Exception.Message)","Kimsufi Tray") | Out-Null
    }
}
if ($ServerHost) { $cfg.serverHost = $ServerHost }
if ($ServerPort -gt 0) { $cfg.serverPort = $ServerPort }

function Format-UrlHost([string]$Value) {
    if ($Value -match ':' -and $Value -notmatch '^\[') { return "[$Value]" }
    return $Value
}
$UrlHost = Format-UrlHost ([string]$cfg.serverHost)
$BaseUrl = "{0}://{1}:{2}" -f [string]$cfg.serverScheme,$UrlHost,[int]$cfg.serverPort
$mutexSeed = "{0}|{1}|{2}" -f [string]$cfg.serverScheme,[string]$cfg.serverHost,[int]$cfg.serverPort
$sha256 = [System.Security.Cryptography.SHA256]::Create()
try {
    $mutexHashBytes = $sha256.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($mutexSeed))
} finally {
    $sha256.Dispose()
}
$mutexKey = ([System.BitConverter]::ToString($mutexHashBytes)).Replace('-', '').Substring(0, 32)
$mutexName = "Local\KimsufiStockCommanderTray_$mutexKey"
$script:InstanceMutex = New-Object -TypeName System.Threading.Mutex -ArgumentList @($false, $mutexName)
$script:OwnsInstanceMutex = $false
try {
    $script:OwnsInstanceMutex = $script:InstanceMutex.WaitOne(0, $false)
} catch [System.Threading.AbandonedMutexException] {
    $script:OwnsInstanceMutex = $true
}
if (-not $script:OwnsInstanceMutex) {
    [System.Windows.Forms.MessageBox]::Show("该 Commander 地址已经有一个 Kimsufi Tray 实例正在运行：`r`n$BaseUrl","Kimsufi Tray",[System.Windows.Forms.MessageBoxButtons]::OK,[System.Windows.Forms.MessageBoxIcon]::Information) | Out-Null
    try { $script:InstanceMutex.Dispose() } catch {}
    exit 0
}

function Release-TrayInstanceMutex {
    if ($script:OwnsInstanceMutex -and $null -ne $script:InstanceMutex) {
        try { $script:InstanceMutex.ReleaseMutex() } catch {}
        $script:OwnsInstanceMutex = $false
    }
    if ($null -ne $script:InstanceMutex) {
        try { $script:InstanceMutex.Dispose() } catch {}
        $script:InstanceMutex = $null
    }
}
$Backend = Join-Path $Root "KimsufiStockCommander.py"
$script:StartedBackend = $null
$script:SeenIds = New-Object 'System.Collections.Generic.HashSet[string]'
$script:Connected = $false
$script:ConnectionDetail = "连接中…"
$script:AuthRole = ""
$script:PendingHttp = New-Object System.Collections.ArrayList
$script:StatePollInFlight = $false
$script:ProbeInFlight = $false
$script:AdminActionInFlight = $false
$script:InitialHistoryPrimed = $false
$script:HttpClient = New-Object System.Net.Http.HttpClient
$script:HttpClient.Timeout = [TimeSpan]::FromSeconds([Math]::Max(1, [int]$cfg.requestTimeoutSeconds))

function Get-ConfiguredApiToken {
    $names = New-Object 'System.Collections.Generic.List[string]'
    if (-not [string]::IsNullOrWhiteSpace([string]$cfg.apiTokenEnv)) { [void]$names.Add([string]$cfg.apiTokenEnv) }
    foreach ($name in @('KSC_API_TOKEN','KSC_READ_TOKEN','KSC_ADMIN_TOKEN')) {
        if (-not $names.Contains($name)) { [void]$names.Add($name) }
    }
    foreach ($name in $names) {
        $value = [Environment]::GetEnvironmentVariable($name, 'Process')
        if (-not [string]::IsNullOrWhiteSpace([string]$value)) { return [string]$value }
    }
    return ''
}

function Get-EffectiveApiToken { return Get-ConfiguredApiToken }
function Get-AuthHeaders([string]$Token = "") {
    $tokenValue = $Token
    if ([string]::IsNullOrWhiteSpace($tokenValue)) { $tokenValue = Get-EffectiveApiToken }
    if ([string]::IsNullOrWhiteSpace($tokenValue)) { return @{} }
    return @{ Authorization = "Bearer $tokenValue" }
}

function Invoke-CommanderGetSync([string]$Path, [string]$Token = "") {
    return Invoke-RestMethod -Uri "$BaseUrl$Path" -Headers (Get-AuthHeaders $Token) -TimeoutSec ([int]$cfg.requestTimeoutSeconds)
}

function Test-CommanderSync {
    try {
        $health = Invoke-RestMethod -Uri "$BaseUrl/api/health" -TimeoutSec ([int]$cfg.requestTimeoutSeconds)
        if (-not [bool]$health.ok) { $script:ConnectionDetail = '健康检查失败'; return $false }
        $authProp = $health.PSObject.Properties['authRequired']
        $authRequired = ($null -ne $authProp -and $authProp.Value -eq $true)
        if ($authRequired) {
            $token = Get-EffectiveApiToken
            if ([string]::IsNullOrWhiteSpace($token)) {
                $script:ConnectionDetail = '未认证：未找到可用 KSC_*_TOKEN'
                $script:AuthRole = ''; $script:AdminAvailable = $false; return $false
            }
            $check = Invoke-CommanderGetSync '/api/auth/check' $token
            if (-not [bool]$check.authenticated) {
                $script:ConnectionDetail = '未认证：Token 被拒绝'; $script:AuthRole = ''; $script:AdminAvailable = $false; return $false
            }
            $script:AuthRole = 'admin'; $script:AdminAvailable = $true
            $script:ConnectionDetail = '已连接 · API 全权限'
            return $true
        }
        $script:AuthRole = 'admin'; $script:AdminAvailable = $true
        $script:ConnectionDetail = '已连接 · API 未启用鉴权'
        return $true
    } catch {
        $script:AuthRole = ''; $script:AdminAvailable = $false
        $script:ConnectionDetail = '未连接（自动重试）'; return $false
    }
}
function Start-CommanderBackend {
    if (-not [bool]$cfg.startBackend) { return }
    if (Test-CommanderSync) { return }
    if (-not (Test-Path -LiteralPath $Backend)) { throw "Backend not found: $Backend" }
    $backendArg = '"' + $Backend + '"'
    $backendPort = [int]$cfg.backendPort
    $bindHost = [string]$cfg.backendBindHost
    $launchArgs = @('-3',$backendArg,'--host',$bindHost,'--port',"$backendPort")
    $pyw = Get-Command pyw.exe -ErrorAction SilentlyContinue
    if ($pyw) {
        $script:StartedBackend = Start-Process -FilePath $pyw.Source -ArgumentList $launchArgs -WorkingDirectory $Root -PassThru
    } else {
        $py = Get-Command py.exe -ErrorAction SilentlyContinue
        if (-not $py) { throw "Python launcher py.exe/pyw.exe not found." }
        $script:StartedBackend = Start-Process -FilePath $py.Source -ArgumentList $launchArgs -WorkingDirectory $Root -WindowStyle Hidden -PassThru
    }
}

function Start-HttpRequest([string]$Method, [string]$Path, [string]$Token, [string]$Kind, $Context = $null) {
    $request = New-Object System.Net.Http.HttpRequestMessage
    $request.Method = if ($Method -eq 'POST') { [System.Net.Http.HttpMethod]::Post } else { [System.Net.Http.HttpMethod]::Get }
    $request.RequestUri = New-Object System.Uri("$BaseUrl$Path")
    if (-not [string]::IsNullOrWhiteSpace($Token)) {
        $request.Headers.Authorization = New-Object System.Net.Http.Headers.AuthenticationHeaderValue -ArgumentList @('Bearer', $Token)
    }
    if ($Method -eq 'POST') {
        $request.Content = New-Object System.Net.Http.StringContent -ArgumentList @('{}', [System.Text.Encoding]::UTF8, 'application/json')
    }

    try {
        $responseTask = $script:HttpClient.SendAsync($request)
        $op = [pscustomobject]@{
            Request = $request
            ResponseTask = $responseTask
            Response = $null
            ContentTask = $null
            Kind = $Kind
            Context = $Context
        }
        [void]$script:PendingHttp.Add($op)
        return $true
    } catch {
        try { $request.Dispose() } catch {}
        return $false
    }
}

function Start-CommanderGetAsync([string]$Path, [string]$Token, [string]$Kind, $Context = $null) {
    return Start-HttpRequest 'GET' $Path $Token $Kind $Context
}

function Start-CommanderPostAsync([string]$Path, [string]$Token, [string]$Kind, $Context = $null) {
    return Start-HttpRequest 'POST' $Path $Token $Kind $Context
}

function Parse-JsonBody($Result) {
    if ($null -eq $Result -or -not [bool]$Result.Ok -or [string]::IsNullOrWhiteSpace([string]$Result.Body)) { return $null }
    try { return ([string]$Result.Body | ConvertFrom-Json) } catch { return $null }
}

function New-HttpFailureResult($Exception) {
    $base = $Exception
    try { $base = $Exception.GetBaseException() } catch {}

    $kind = "network"
    if ($base -is [System.Threading.Tasks.TaskCanceledException] -or $base -is [System.OperationCanceledException]) {
        $kind = "timeout"
    } elseif ($base -is [System.Net.Http.HttpRequestException]) {
        $kind = "network"
    }

    $detail = ""
    try { $detail = [string]$base.Message } catch {}
    return [pscustomobject]@{
        Ok = $false
        StatusCode = 0
        Body = ''
        Error = $detail
        FailureKind = $kind
    }
}

function Get-HttpFailureText($Result, [string]$Subject = "请求") {
    $kind = ""
    if ($null -ne $Result -and $null -ne $Result.PSObject.Properties['FailureKind']) {
        $kind = [string]$Result.FailureKind
    }
    $status = 0
    try { $status = [int]$Result.StatusCode } catch {}

    if ($kind -eq "timeout") { return "$Subject 超时，Commander 未返回响应。" }
    if ($kind -eq "network") {
        $detail = [string]$Result.Error
        if ([string]::IsNullOrWhiteSpace($detail)) { return "$Subject 失败：无法连接 Commander。" }
        return "$Subject 失败：无法连接 Commander。$detail"
    }
    if ($status -ge 500) { return "$Subject 失败：Commander 返回 HTTP $status。" }
    if ($status -gt 0) { return "$Subject 失败：HTTP $status。" }
    if (-not [string]::IsNullOrWhiteSpace([string]$Result.Error)) { return "$Subject 失败：$([string]$Result.Error)" }
    return "$Subject 失败。"
}

function Set-Disconnected([string]$Detail = "未连接（自动重试）") {
    $script:AuthRole = ""
    $script:ConnectionDetail = $Detail
    Update-ConnectionState $false
}

function Apply-AuthCheck($Check) {
    if ($null -eq $Check -or -not [bool]$Check.authenticated) {
        Set-Disconnected '未认证：Token 被拒绝'; return $false
    }
    $script:AuthRole = 'admin'
    $script:ConnectionDetail = '已连接 · API 全权限'
    Update-ConnectionState $true
    return $true
}
function Start-ConnectionProbe([bool]$AllowSessionFallback = $true) {
    if ($script:ProbeInFlight) { return }
    $script:ProbeInFlight = $true
    if (-not (Start-CommanderGetAsync '/api/health' '' 'probe-health' $null)) {
        $script:ProbeInFlight = $false
        Set-Disconnected "未连接（自动重试）"
    }
}

function Handle-StateResult($Result) {
    $script:StatePollInFlight = $false
    if (-not [bool]$Result.Ok) {
        $kind = if ($null -ne $Result.PSObject.Properties['FailureKind']) { [string]$Result.FailureKind } else { "" }
        if ($kind -eq "timeout") {
            Set-Disconnected "请求超时（自动重试）"
        } elseif ($kind -eq "network") {
            Set-Disconnected "无法连接（自动重试）"
        } elseif ([int]$Result.StatusCode -ge 500) {
            Set-Disconnected "Commander 服务端错误（自动重试）"
        } else {
            Set-Disconnected "未连接（自动重试）"
        }
        return
    }

    $state = Parse-JsonBody $Result
    if ($null -eq $state) {
        Set-Disconnected "状态响应解析失败"
        return
    }

    $desktop = $true
    try {
        if ($null -ne $state.settings.notifications.desktop) { $desktop = [bool]$state.settings.notifications.desktop }
    } catch {}

    $rows = @($state.notifications)
    if (-not $script:InitialHistoryPrimed) {
        foreach ($x in $rows) {
            if ($x.id) { [void]$script:SeenIds.Add([string]$x.id) }
        }
        $script:InitialHistoryPrimed = $true
        return
    }

    foreach ($x in ($rows | Select-Object -First 50 | Sort-Object time)) {
        if ([string]::IsNullOrWhiteSpace([string]$x.id)) { continue }
        if ($script:SeenIds.Add([string]$x.id) -and $desktop) {
            $icon = [System.Windows.Forms.ToolTipIcon]::Info
            if ($x.severity -eq 'error') { $icon = [System.Windows.Forms.ToolTipIcon]::Error }
            elseif ($x.severity -eq 'warning') { $icon = [System.Windows.Forms.ToolTipIcon]::Warning }
            $notify.ShowBalloonTip(8000,[string]$x.title,[string]$x.message,$icon)
        }
    }
}

function Start-StatePoll {
    if ($script:StatePollInFlight) { return }
    if (-not $script:Connected) {
        Start-ConnectionProbe
        return
    }
    $script:StatePollInFlight = $true
    if (-not (Start-CommanderGetAsync '/api/state/core' (Get-EffectiveApiToken) 'state' $null)) {
        $script:StatePollInFlight = $false
        Set-Disconnected "未连接（自动重试）"
    }
}

function Start-AdminPost([string]$ActionLabel, [string]$Path, [string]$Token) {
    if ($script:AdminActionInFlight) {
        $notify.ShowBalloonTip(2500,"Kimsufi Stock Commander","已有操作正在处理。",[System.Windows.Forms.ToolTipIcon]::Info)
        return
    }
    $script:AdminActionInFlight = $true
    $notify.ShowBalloonTip(2200,"Kimsufi Stock Commander","$ActionLabel 正在提交…",[System.Windows.Forms.ToolTipIcon]::Info)
    $ctx = [pscustomobject]@{ ActionLabel = $ActionLabel; Path = $Path }
    if (-not (Start-CommanderPostAsync $Path $Token 'admin-post' $ctx)) {
        $script:AdminActionInFlight = $false
        [System.Windows.Forms.MessageBox]::Show("$ActionLabel 失败：无法创建网络请求。","Kimsufi Tray",[System.Windows.Forms.MessageBoxButtons]::OK,[System.Windows.Forms.MessageBoxIcon]::Error) | Out-Null
    }
}

function Dispatch-HttpCompletion($Op, $Result) {
    switch ([string]$Op.Kind) {
        'probe-health' {
            if (-not [bool]$Result.Ok) {
                $script:ProbeInFlight = $false
                $kind = if ($null -ne $Result.PSObject.Properties['FailureKind']) { [string]$Result.FailureKind } else { "" }
                if ($kind -eq "timeout") {
                    Set-Disconnected "请求超时（自动重试）"
                } elseif ($kind -eq "network") {
                    Set-Disconnected "无法连接（自动重试）"
                } elseif ([int]$Result.StatusCode -ge 500) {
                    Set-Disconnected "Commander 服务端错误（自动重试）"
                } else {
                    Set-Disconnected "未连接（自动重试）"
                }
                return
            }
            $health = Parse-JsonBody $Result
            if ($null -eq $health -or -not [bool]$health.ok) {
                $script:ProbeInFlight = $false
                Set-Disconnected "健康检查失败"
                return
            }
            $authProp = $health.PSObject.Properties['authRequired']
            $authRequired = ($null -ne $authProp -and $authProp.Value -eq $true)
            if (-not $authRequired) {
                $script:ProbeInFlight = $false
                $script:AuthRole = "admin"
                $script:AdminAvailable = $true
                $script:ConnectionDetail = "已连接 · API 未启用鉴权"
                Update-ConnectionState $true
                return
            }

            $token = Get-EffectiveApiToken
            if ([string]::IsNullOrWhiteSpace($token)) {
                $script:ProbeInFlight = $false
                Set-Disconnected '未认证：未找到可用 KSC_*_TOKEN'
                return
            }
            if (-not (Start-CommanderGetAsync '/api/auth/check' $token 'probe-auth' $null)) {
                $script:ProbeInFlight = $false
                Set-Disconnected "未认证：无法创建认证请求"
            }
            return
        }
        'probe-auth' {
            if ([bool]$Result.Ok) {
                $check = Parse-JsonBody $Result
                $script:ProbeInFlight = $false
                [void](Apply-AuthCheck $check)
                return
            }

            $status = [int]$Result.StatusCode
            $kind = if ($null -ne $Result.PSObject.Properties['FailureKind']) { [string]$Result.FailureKind } else { "" }

            if ($status -eq 401 -or $status -eq 403) {
                $script:ProbeInFlight = $false
                Set-Disconnected "未认证：Token 无效或已变更"
                return
            }

            $script:ProbeInFlight = $false
            if ($kind -eq "timeout") {
                Set-Disconnected "请求超时（自动重试）"
            } elseif ($kind -eq "network") {
                Set-Disconnected "无法连接（自动重试）"
            } elseif ($status -ge 500) {
                Set-Disconnected "Commander 服务端错误（自动重试）"
            } else {
                Set-Disconnected "认证请求失败（自动重试）"
            }
            return
        }
        'state' {
            Handle-StateResult $Result
            return
        }
        'admin-post' {
            $script:AdminActionInFlight = $false
            $label = [string]$Op.Context.ActionLabel
            if ([bool]$Result.Ok) {
                $notify.ShowBalloonTip(3500,"Kimsufi Stock Commander","$label 已提交。",[System.Windows.Forms.ToolTipIcon]::Info)
                return
            }
            $kind = if ($null -ne $Result.PSObject.Properties['FailureKind']) { [string]$Result.FailureKind } else { "" }
            if ($kind -eq "timeout") {
                Set-Disconnected "请求超时（自动重试）"
            } elseif ($kind -eq "network") {
                Set-Disconnected "无法连接（自动重试）"
            } elseif ([int]$Result.StatusCode -ge 500) {
                Set-Disconnected "Commander 服务端错误（自动重试）"
            }
            $msg = Get-HttpFailureText $Result $label
            [System.Windows.Forms.MessageBox]::Show($msg,"Kimsufi Tray",[System.Windows.Forms.MessageBoxButtons]::OK,[System.Windows.Forms.MessageBoxIcon]::Error) | Out-Null
            return
        }
    }
}

function Process-PendingHttp {
    for ($i = $script:PendingHttp.Count - 1; $i -ge 0; $i--) {
        $op = $script:PendingHttp[$i]
        if ($null -eq $op.ContentTask) {
            if (-not $op.ResponseTask.IsCompleted) { continue }
            try {
                $op.Response = $op.ResponseTask.Result
                if ($null -ne $op.Response.Content) {
                    $op.ContentTask = $op.Response.Content.ReadAsStringAsync()
                    continue
                }
            } catch {
                $result = New-HttpFailureResult $_.Exception
                [void]$script:PendingHttp.RemoveAt($i)
                try { $op.Request.Dispose() } catch {}
                try { if ($null -ne $op.Response) { $op.Response.Dispose() } } catch {}
                try { Dispatch-HttpCompletion $op $result } catch { Set-Disconnected "Tray 网络回调异常" }
                continue
            }
        }

        if ($null -ne $op.ContentTask -and -not $op.ContentTask.IsCompleted) { continue }

        try {
            $body = if ($null -ne $op.ContentTask) { [string]$op.ContentTask.Result } else { '' }
            $statusCode = if ($null -ne $op.Response) { [int]$op.Response.StatusCode } else { 0 }
            $ok = ($null -ne $op.Response -and $op.Response.IsSuccessStatusCode)
            $result = [pscustomobject]@{ Ok = $ok; StatusCode = $statusCode; Body = $body; Error = ''; FailureKind = $(if ($ok) { '' } else { 'http' }) }
        } catch {
            $result = New-HttpFailureResult $_.Exception
        }

        [void]$script:PendingHttp.RemoveAt($i)
        try { $op.Request.Dispose() } catch {}
        try { if ($null -ne $op.Response) { $op.Response.Dispose() } } catch {}
        try { Dispatch-HttpCompletion $op $result } catch { Set-Disconnected "Tray 网络回调异常" }
    }
}

function Invoke-AdminAction([string]$ActionLabel, [string]$Path) {
    if (-not $script:Connected) {
        [System.Windows.Forms.MessageBox]::Show('Commander 当前未连接。','Kimsufi Tray',[System.Windows.Forms.MessageBoxButtons]::OK,[System.Windows.Forms.MessageBoxIcon]::Warning) | Out-Null
        return
    }
    Start-AdminPost $ActionLabel $Path (Get-EffectiveApiToken)
}

try { Start-CommanderBackend } catch {
    [System.Windows.Forms.MessageBox]::Show("启动本地 Commander 失败：$($_.Exception.Message)`nTray 仍会继续运行并尝试连接 $BaseUrl", "Kimsufi Tray") | Out-Null
}

$notify = New-Object System.Windows.Forms.NotifyIcon
$notify.Icon = [System.Drawing.SystemIcons]::Information
$notify.Text = "Kimsufi Stock Commander"
$notify.Visible = $true

$menu = New-Object System.Windows.Forms.ContextMenuStrip
$serverItem = $menu.Items.Add("服务器：$BaseUrl")
$serverItem.Enabled = $false
$statusItem = $menu.Items.Add("状态：连接中…")
$statusItem.Enabled = $false
[void]$menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator))
$openItem = $menu.Items.Add("打开控制台")
$pollItem = $menu.Items.Add("立即轮询")
$catalogItem = $menu.Items.Add("刷新目录")
[void]$menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator))
$exitTrayItem = $menu.Items.Add("退出托盘")
$stopItem = $null
if ([bool]$cfg.allowStopBackend -and [bool]$cfg.startBackend) {
    $stopItem = $menu.Items.Add("停止由托盘启动的 Commander 并退出")
}
$notify.ContextMenuStrip = $menu

$openAction = { Start-Process "$BaseUrl/" }
$openItem.add_Click($openAction)
$notify.add_DoubleClick($openAction)
$pollItem.add_Click({ Invoke-AdminAction "立即轮询" '/api/poll' })
$catalogItem.add_Click({ Invoke-AdminAction "刷新目录" '/api/catalog/refresh' })
function Update-ConnectionState([bool]$Connected) {
    $script:Connected = $Connected
    $statusItem.Text = "状态：$script:ConnectionDetail"
    $pollItem.Enabled = $Connected
    $catalogItem.Enabled = $Connected
    $pollItem.Text = '立即轮询'
    $catalogItem.Text = '刷新目录'
    $notify.Text = if ($Connected) { 'Kimsufi Stock Commander · connected' } else { 'Kimsufi Stock Commander · disconnected' }
}

# Network completion pump. This timer never performs network I/O itself; it only
# consumes already-completed .NET Tasks and invokes their callbacks on the UI thread.
$networkPump = New-Object System.Windows.Forms.Timer
$networkPump.Interval = 100
$networkPump.add_Tick({ Process-PendingHttp })
$networkPump.Start()

# Periodic state polling is single-flight: if the previous request is still in
# flight, the next tick does nothing instead of stacking another request.
$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = [Math]::Max(1000,[int]$cfg.notificationPollMs)
$timer.add_Tick({ Start-StatePoll })
$timer.Start()

# Initial connection/auth probe is asynchronous so a dead backend cannot block
# the Tray message loop during normal operation.
Start-ConnectionProbe

$exitTrayItem.add_Click({
    $timer.Stop(); $networkPump.Stop(); try { $script:HttpClient.Dispose() } catch {}; $notify.Visible=$false; $notify.Dispose(); Release-TrayInstanceMutex; [System.Windows.Forms.Application]::Exit()
})
if ($stopItem) {
    $stopItem.add_Click({
        $timer.Stop()
        $networkPump.Stop()
        try { $script:HttpClient.Dispose() } catch {}
        if ($script:StartedBackend -and -not $script:StartedBackend.HasExited) {
            try { Stop-Process -Id $script:StartedBackend.Id -Force } catch {}
        }
        $notify.Visible=$false; $notify.Dispose(); Release-TrayInstanceMutex; [System.Windows.Forms.Application]::Exit()
    })
}

try {
    [System.Windows.Forms.Application]::Run()
} finally {
    Release-TrayInstanceMutex
}
