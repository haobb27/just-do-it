$BackendDir = Join-Path $Root "backend"
$FrontendDir = Join-Path $Root "frontend"
$PythonExe = Join-Path $BackendDir ".venv\Scripts\python.exe"
$NextCli = Join-Path $FrontendDir "node_modules\next\dist\bin\next"
$CloudflaredExe = Join-Path $Local "cloudflared.exe"

function Test-SamePath($Left, $Right) {
    if (-not $Left -or -not $Right) { return $false }
    return [string]::Equals([IO.Path]::GetFullPath($Left), [IO.Path]::GetFullPath($Right), [StringComparison]::OrdinalIgnoreCase)
}

function Test-CommandPath([string]$CommandLine, [string]$Path) {
    foreach ($token in [regex]::Matches($CommandLine, '"([^"]+)"|(\S+)')) {
        $value = if ($token.Groups[1].Success) { $token.Groups[1].Value } else { $token.Groups[2].Value }
        if ([IO.Path]::IsPathRooted($value) -and (Test-SamePath $value $Path)) { return $true }
    }
    return $false
}

function Get-PublicProcess([int]$ProcessId) {
    return Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction Stop
}

function Get-PublicListeners([int]$Port) {
    return @(Get-NetTCPConnection -State Listen -ErrorAction Stop | Where-Object { $_.LocalPort -eq $Port })
}

function Get-ProjectTunnels {
    $prefix = [IO.Path]::GetFullPath($Root).TrimEnd('\') + '\'
    return @(Get-CimInstance Win32_Process -Filter "Name = 'cloudflared.exe'" -ErrorAction Stop | Where-Object {
        ($_.ExecutablePath -and $_.ExecutablePath.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) -or
        ($_.CommandLine -and $_.CommandLine.Replace('/', '\') -match [regex]::Escape($prefix))
    })
}

function Test-PublicProcess($Process, [string]$Role, $Record = $null) {
    if (-not $Process -or -not $Process.ExecutablePath -or -not $Process.CommandLine) { return $false }
    $command = [string]$Process.CommandLine
    $owned = $false
    switch ($Role) {
        'backend' {
            $pythonPaths = @($PythonExe)
            $venvConfig = Join-Path $BackendDir '.venv\pyvenv.cfg'
            if (Test-Path $venvConfig) {
                foreach ($line in Get-Content $venvConfig) {
                    if ($line -match '^home\s*=\s*(.+)$') { $pythonPaths += Join-Path $matches[1].Trim() 'python.exe' }
                }
            }
            $knownPython = @($pythonPaths | Where-Object { Test-SamePath $_ $Process.ExecutablePath }).Count -gt 0
            $appDir = [regex]::Escape($BackendDir.Replace('/', '\'))
            $moduleEntry = $command -match '(?:^|\s)-m\s+uvicorn\s+app\.main:app(?:\s|$)' -and
                $command.Replace('/', '\') -match ('(?:^|\s)--app-dir\s+(?:"' + $appDir + '"|' + $appDir + ')(?=\s|$)')
            $consoleEntry = (Test-CommandPath $command (Join-Path $BackendDir '.venv\Scripts\uvicorn.exe')) -and
                $command -match '(?:^|\s)app\.main:app(?:\s|$)'
            $owned = $knownPython -and ($moduleEntry -or $consoleEntry) -and $command -notmatch '(?:^|\s)--reload(?:\s|$)'
        }
        'frontend' {
            $owned = ([IO.Path]::GetFileName($Process.ExecutablePath) -ieq 'node.exe') -and
                (Test-CommandPath $command $NextCli) -and
                $command -match '(?:^|\s)start(?:\s|$)' -and $command -notmatch '(?:^|\s)dev(?:\s|$)'
        }
        'tunnel' {
            $owned = (Test-SamePath $Process.ExecutablePath $CloudflaredExe) -and
                (Test-CommandPath $command $CloudflaredExe) -and $command -match '(?:^|\s)tunnel(?:\s|$)' -and
                $command -match '(?:^|\s)--url\s+http://127\.0\.0\.1:3000(?:\s|$)'
        }
    }
    if (-not $owned) { return $false }
    if ($null -ne $Record) {
        if (-not $Record.id -or -not $Record.executablePath -or -not $Record.commandLine -or -not $Record.createdAt) { return $false }
        return [int]$Record.id -eq [int]$Process.ProcessId -and
            (Test-SamePath $Record.executablePath $Process.ExecutablePath) -and
            $Record.commandLine -ceq $command -and
            $Record.createdAt -eq $Process.CreationDate.ToUniversalTime().ToString('o')
    }
    return $true
}

function New-PublicRecord($Process) {
    return [pscustomobject]@{
        id = [int]$Process.ProcessId
        executablePath = [string]$Process.ExecutablePath
        commandLine = [string]$Process.CommandLine
        createdAt = $Process.CreationDate.ToUniversalTime().ToString('o')
    }
}

function Read-PublicRecords {
    $records = @{}
    if (Test-Path $PidFile) {
        try {
            $saved = Get-Content $PidFile -Raw | ConvertFrom-Json
            foreach ($role in @('backend', 'frontend', 'tunnel')) {
                if ($null -ne $saved.$role) { $records[$role] = $saved.$role }
            }
        } catch { Write-Warning 'PID 文件无法读取；只能通过服务路径重新核验，不会盲停保存的 PID。' }
    }
    return $records
}

function Save-PublicRecords($Records) {
    $Records | ConvertTo-Json -Depth 5 | Set-Content $PidFile -Encoding UTF8
}

function Stop-VerifiedPublicProcess([string]$Role, $Record) {
    if (-not $Record.id) { Write-Warning "$Role 是旧版或不完整 PID 记录，拒绝盲停。"; return $false }
    $process = Get-PublicProcess ([int]$Record.id)
    if (-not $process) { return $true }
    if (-not (Test-PublicProcess $process $Role $Record)) {
        Write-Warning "$Role PID $($Record.id) 的路径、命令行或创建时间不匹配，已保留。"
        return $false
    }
    $handle = Get-Process -Id $Record.id -ErrorAction Stop
    $null = $handle.Handle
    if (-not (Test-PublicProcess (Get-PublicProcess $Record.id) $Role $Record)) { return $false }
    Write-Host "停止已验证的 $Role (PID: $($Record.id))..." -ForegroundColor Yellow
    $handle.Kill()
    if (-not $handle.WaitForExit(10000)) { throw "$Role 未在超时内退出。" }
    return $true
}

function Wait-PublicListener($Launched, [string]$Role, [int]$Port) {
    $startedAt = $Launched.StartTime.ToUniversalTime()
    for ($i = 0; $i -lt 30; $i++) {
        $listeners = @(Get-PublicListeners $Port)
        if ($listeners.Count -gt 0) {
            $ids = @($listeners.OwningProcess | Sort-Object -Unique)
            if ($ids.Count -ne 1 -or @($listeners | Where-Object { $_.LocalAddress -ne '127.0.0.1' }).Count -gt 0) {
                throw "端口 $Port 的监听不属于唯一的本机进程，拒绝发布。"
            }
            $process = Get-PublicProcess $ids[0]
            if (-not (Test-PublicProcess $process $Role) -or $process.CreationDate.ToUniversalTime() -lt $startedAt.AddSeconds(-1)) {
                throw "$Role 监听进程路径不匹配，拒绝把旧进程当作启动成功。"
            }
            $ancestor = $process
            $related = $false
            for ($depth = 0; $depth -lt 8 -and $ancestor; $depth++) {
                if ($ancestor.ProcessId -eq $Launched.Id -or $ancestor.ParentProcessId -eq $Launched.Id) { $related = $true; break }
                $ancestor = Get-PublicProcess $ancestor.ParentProcessId
            }
            if (-not $related) { throw "$Role 监听进程不是本次启动的进程或其子进程。" }
            return New-PublicRecord $process
        }
        Start-Sleep -Seconds 1
    }
    throw "$Role 未在 30 秒内监听端口 $Port；未启动公网隧道。"
}

function Assert-PublicListener([string]$Role, $Record, [int]$Port) {
    if (-not (Test-PublicProcess (Get-PublicProcess $Record.id) $Role $Record)) { throw "$Role 进程身份已改变。" }
    $listeners = @(Get-PublicListeners $Port)
    if ($listeners.Count -eq 0 -or @($listeners | Where-Object { $_.OwningProcess -ne $Record.id -or $_.LocalAddress -ne '127.0.0.1' }).Count -gt 0) {
        throw "$Role 端口不再由已验证的本机进程独占。"
    }
}

function Get-PublicHttpStatus([string]$Url, [string]$Authorization = '', [string]$HostHeader = '', [string]$Origin = '') {
    $uri = [uri]$Url
    if ($Authorization -and -not $uri.IsLoopback) { throw '禁止向公网发送验证凭证。' }
    $response = $null
    try {
        $request = [Net.HttpWebRequest]::Create($uri)
        $request.Method = 'GET'
        $request.AllowAutoRedirect = $false
        $request.Proxy = $null
        $request.UseDefaultCredentials = $false
        $request.Timeout = 5000
        $request.ReadWriteTimeout = 5000
        if ($Authorization) { $request.Headers['Authorization'] = $Authorization }
        if ($HostHeader) { $request.Host = $HostHeader }
        if ($Origin) { $request.Headers['Origin'] = $Origin }
        try { $response = $request.GetResponse() }
        catch [Net.WebException] { $response = $_.Exception.Response }
        if ($response) { return [int]$response.StatusCode }
        return 0
    } catch { return 0 }
    finally { if ($response) { $response.Close() } }
}

function Assert-PublicProtection([string]$Role, $Record, [int]$Port, [string]$Url, [string]$Authorization, [string]$HostHeader = '', [string]$Origin = '') {
    for ($i = 0; $i -lt 20; $i++) {
        Assert-PublicListener $Role $Record $Port
        $anonymous = Get-PublicHttpStatus $Url '' $HostHeader $Origin
        $authenticated = Get-PublicHttpStatus $Url $Authorization $HostHeader $Origin
        Assert-PublicListener $Role $Record $Port
        if ($anonymous -eq 401 -and $authenticated -eq 200) { return }
        if ($anonymous -eq 200) { throw "$Role 匿名请求返回 200，门禁未生效，拒绝发布。" }
        Start-Sleep -Seconds 1
    }
    throw "$Role 本机门禁验证失败（匿名 $anonymous / Basic $authenticated，预期 401 / 200）。"
}

function Test-PublicUrl([string]$Url) {
    return $Url -cmatch '^https://[a-z0-9]+(?:-[a-z0-9]+)*\.trycloudflare\.com$'
}
