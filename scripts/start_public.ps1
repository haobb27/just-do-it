# PowerShell script to launch Database, Backend, Frontend, and Cloudflare Tunnel for public access
$ErrorActionPreference = "Stop"
$Root = Split-Path $PSScriptRoot -Parent
$Local = Join-Path $Root ".local"
$PidFile = Join-Path $Local "public_pids.json"
$TunnelLog = Join-Path $Local "tunnel.log"
$BackendOutLog = Join-Path $Local "backend.out.log"
$BackendErrLog = Join-Path $Local "backend.err.log"
$FrontendOutLog = Join-Path $Local "frontend.out.log"
$FrontendErrLog = Join-Path $Local "frontend.err.log"
. (Join-Path $PSScriptRoot 'public_common.ps1')

$env:UV_CACHE_DIR = "$env:TEMP\uv-cache"
$AccessFile = Join-Path $Root '.env.access'
$InitAccess = Join-Path $PSScriptRoot 'init_access.py'
$BackendUrl = 'http://127.0.0.1:8000/api/v1/status'
$FrontendUrl = 'http://127.0.0.1:3000/'

function Read-ValidatedAccess {
    if (-not (Test-Path $AccessFile -PathType Leaf)) { throw '缺少 .env.access；请先运行 scripts/init_access.py 初始化凭证。' }
    $null = & $PythonExe $InitAccess --check 2>$null
    if ($LASTEXITCODE -ne 0) { throw '.env.access 验证失败，拒绝继续启动/发布。' }
    $reader = @'
import base64, json, sys
from dotenv import dotenv_values
try:
    values = dotenv_values(sys.argv[1], encoding="utf-8-sig", interpolate=False)
    username, password = values["DEMO_ACCESS_USERNAME"], values["DEMO_ACCESS_PASSWORD"]
    hosts = json.loads(values["DEMO_ALLOWED_HOSTS"])
    origins = json.loads(values["ALLOWED_ORIGINS"])
    assert username and ":" not in username and password and len(password) >= 32
    assert not any(ord(c) < 32 or ord(c) == 127 for c in username + password)
    assert isinstance(hosts, list) and hosts and all(isinstance(x, str) and x and "*" not in x for x in hosts)
    assert isinstance(origins, list) and origins and all(isinstance(x, str) and x and "*" not in x for x in origins)
    assert "127.0.0.1" in hosts and "http://127.0.0.1:3000" in origins
    token = base64.b64encode((username + ":" + password).encode("utf-8")).decode("ascii")
    print(json.dumps(dict(authorization="Basic " + token, hosts=hosts, origins=origins)))
except Exception:
    sys.exit(1)
'@
    $raw = $reader | & $PythonExe - $AccessFile 2>$null
    if ($LASTEXITCODE -ne 0 -or -not $raw) { throw '.env.access 必须包含完整凭证、精确 hosts/origins 及本机回环地址，不允许通配符。' }
    try { return $raw | ConvertFrom-Json }
    catch { throw '无法读取已验证的访问配置。' }
    finally { $raw = $null }
}

function Assert-ProductionBuild {
    $buildId = Join-Path $FrontendDir '.next\BUILD_ID'
    $artifacts = @($buildId, (Join-Path $FrontendDir '.next\routes-manifest.json'), (Join-Path $FrontendDir '.next\required-server-files.json'))
    foreach ($artifact in $artifacts) {
        if (-not (Test-Path $artifact -PathType Leaf)) { throw "缺少生产构建；请先执行 npm --prefix `"$FrontendDir`" run build，再重试。" }
    }
    if (-not (Get-Content $buildId -Raw).Trim() -or -not (Test-Path (Join-Path $FrontendDir '.next\server') -PathType Container)) {
        throw '生产构建不完整，请重新运行 npm run build。'
    }
    $oldestArtifact = ($artifacts | Get-Item | Sort-Object LastWriteTimeUtc | Select-Object -First 1).LastWriteTimeUtc
    $inputs = foreach ($item in Get-ChildItem $FrontendDir -Force) {
        if ($item.Name -in @('node_modules', '.next', '.git') -or $item.Name -like '*.tsbuildinfo') { continue }
        $item
        if ($item.PSIsContainer) { Get-ChildItem $item.FullName -Recurse -Force }
    }
    if (@($inputs | Where-Object { $_.LastWriteTimeUtc -ge $oldestArtifact }).Count -gt 0) {
        throw "生产构建早于前端源文件/proxy/config，请先执行 npm --prefix `"$FrontendDir`" run build。本脚本不会自动构建。"
    }
}

function Start-PublicBackend {
    if (@(Get-PublicListeners 8000).Count -gt 0) { throw '8000 已被占用，拒绝启动后端。' }
    return Start-Process -FilePath $PythonExe -ArgumentList "-m uvicorn app.main:app --app-dir `"$BackendDir`" --host 127.0.0.1 --port 8000" -WorkingDirectory $BackendDir -RedirectStandardOutput $BackendOutLog -RedirectStandardError $BackendErrLog -PassThru -WindowStyle Hidden
}

Write-Host "=== 正在启动 FutureLens 全栈服务及受保护的公网穿透 ===" -ForegroundColor Cyan
foreach ($port in @(8000, 3000)) {
    $listeners = @(Get-PublicListeners $port)
    if ($listeners.Count -gt 0) {
        throw "端口 $port 已有监听（PID: $(($listeners.OwningProcess | Sort-Object -Unique) -join ', ')）。请确认旧服务归属并手动处理；不会终止旧进程。"
    }
}
if (@(Get-ProjectTunnels).Count -gt 0) { throw '本项目已有 cloudflared 进程，拒绝重复发布；不会终止旧进程。' }
foreach ($required in @($PythonExe, $NextCli, $CloudflaredExe, $InitAccess)) {
    if (-not (Test-Path $required -PathType Leaf)) { throw "缺少启动文件: $required" }
}
$NodeExe = (Get-Command node.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
$access = Read-ValidatedAccess
Assert-ProductionBuild

$runningPids = @{}
$tunnelRecord = $null
$savedEnvironment = @{}
try {
    foreach ($key in @('DEMO_ACCESS_USERNAME', 'DEMO_ACCESS_PASSWORD', 'DEMO_ALLOWED_HOSTS', 'ALLOWED_ORIGINS')) {
        $savedEnvironment[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
        [Environment]::SetEnvironmentVariable($key, $null, 'Process')
    }
    if (-not (Test-Path $Local)) { $null = New-Item $Local -ItemType Directory }
    Write-Host '[1/4] 检查本地 PostgreSQL 数据库...' -ForegroundColor Yellow
    & $PythonExe (Join-Path $PSScriptRoot 'local_db.py') start
    if ($LASTEXITCODE -ne 0) { throw '数据库启动失败。' }

    Write-Host '[2/4] 启动 FastAPI 后端 (127.0.0.1:8000)...' -ForegroundColor Yellow
    $backendProc = Start-PublicBackend
    $runningPids['backend'] = Wait-PublicListener $backendProc 'backend' 8000
    Save-PublicRecords $runningPids
    Assert-PublicProtection 'backend' $runningPids['backend'] 8000 $BackendUrl $access.authorization

    Write-Host '[3/4] 启动 Next.js 生产前端 (127.0.0.1:3000)...' -ForegroundColor Yellow
    if (@(Get-PublicListeners 3000).Count -gt 0) { throw '3000 已被占用，拒绝启动前端。' }
    $frontendProc = Start-Process -FilePath $NodeExe -ArgumentList "`"$NextCli`" start --hostname 127.0.0.1 --port 3000" -WorkingDirectory $FrontendDir -RedirectStandardOutput $FrontendOutLog -RedirectStandardError $FrontendErrLog -PassThru -WindowStyle Hidden
    $runningPids['frontend'] = Wait-PublicListener $frontendProc 'frontend' 3000
    Save-PublicRecords $runningPids
    Assert-PublicProtection 'frontend' $runningPids['frontend'] 3000 $FrontendUrl $access.authorization
    Assert-PublicProtection 'frontend' $runningPids['frontend'] 3000 'http://127.0.0.1:3000/api/v1/status' $access.authorization
    $unknownHost = 'preflight-' + [guid]::NewGuid().ToString('N') + '.invalid'
    foreach ($url in @($BackendUrl, $FrontendUrl)) {
        if ((Get-PublicHttpStatus $url '' $unknownHost) -notin @(400, 403)) { throw '未知 Host 没有被拒绝，禁止建立隧道。' }
    }
    Assert-PublicListener 'backend' $runningPids['backend'] 8000
    Assert-PublicListener 'frontend' $runningPids['frontend'] 3000
    Write-Host ' -> 本机验证通过：匿名 401、Basic 200、未知 Host 拒绝；尚未验证公网。' -ForegroundColor Green

    Write-Host '[4/4] 建立 Cloudflare 公网安全隧道...' -ForegroundColor Yellow
    if (@(Get-ProjectTunnels).Count -gt 0) { throw '检测到本项目隧道已运行，拒绝重复启动。' }
    if (Test-Path $TunnelLog) { Remove-Item $TunnelLog -Force }
    $urlFile = Join-Path $Local 'public_url.txt'
    if (Test-Path $urlFile) { Remove-Item $urlFile -Force }
    $tunnelProc = Start-Process -FilePath $CloudflaredExe -ArgumentList 'tunnel --url http://127.0.0.1:3000 --no-autoupdate' -WorkingDirectory $Root -RedirectStandardError $TunnelLog -PassThru -WindowStyle Hidden
    $tunnel = Get-PublicProcess $tunnelProc.Id
    if (-not (Test-PublicProcess $tunnel 'tunnel') -or $tunnel.CreationDate.ToUniversalTime() -lt $tunnelProc.StartTime.ToUniversalTime().AddSeconds(-1)) { throw '无法验证新隧道进程身份。' }
    $tunnelRecord = New-PublicRecord $tunnel
    $runningPids['tunnel'] = $tunnelRecord
    Save-PublicRecords $runningPids

    $publicUrl = $null
    for ($i = 0; $i -lt 30; $i++) {
        if (-not (Test-PublicProcess (Get-PublicProcess $tunnelRecord.id) 'tunnel' $tunnelRecord)) { throw '隧道进程已退出或身份改变。' }
        if (Test-Path $TunnelLog) {
            $content = Get-Content $TunnelLog -Raw
            if ($content -match '(https://[a-z0-9]+(?:-[a-z0-9]+)*\.trycloudflare\.com)') { $publicUrl = $matches[1]; break }
        }
        Start-Sleep -Seconds 1
    }
    if (-not $publicUrl -or -not (Test-PublicUrl $publicUrl)) { throw '未取得有效隧道 URL；不能宣称公网可用。' }
    $publicHost = ([uri]$publicUrl).Host
    if ($publicHost -cnotin $access.hosts) {
        foreach ($url in @($BackendUrl, $FrontendUrl)) {
            if ((Get-PublicHttpStatus $url '' $publicHost) -notin @(400, 403)) { throw '新隧道 Host 在配置生效前未被拒绝。' }
        }
    }
    $null = & $PythonExe $InitAccess --public-origin $publicUrl 2>$null
    if ($LASTEXITCODE -ne 0) { throw '精确公网 Host/Origin 更新失败。' }
    $updatedAccess = Read-ValidatedAccess
    if ($updatedAccess.authorization -cne $access.authorization -or $publicHost -cnotin $updatedAccess.hosts -or $publicUrl -cnotin $updatedAccess.origins) {
        throw '公网配置不完整或凭证意外改变，拒绝继续。'
    }
    if (-not (Stop-VerifiedPublicProcess 'backend' $runningPids['backend'])) { throw '无法确认本次后端身份，拒绝重启。' }
    $runningPids.Remove('backend')
    Save-PublicRecords $runningPids
    $backendProc = Start-PublicBackend
    $runningPids['backend'] = Wait-PublicListener $backendProc 'backend' 8000
    Save-PublicRecords $runningPids
    Assert-PublicProtection 'backend' $runningPids['backend'] 8000 $BackendUrl $access.authorization $publicHost $publicUrl
    Assert-PublicProtection 'frontend' $runningPids['frontend'] 3000 $FrontendUrl $access.authorization $publicHost $publicUrl
    Assert-PublicProtection 'frontend' $runningPids['frontend'] 3000 'http://127.0.0.1:3000/api/v1/status' $access.authorization $publicHost $publicUrl
    if (-not (Test-PublicProcess (Get-PublicProcess $tunnelRecord.id) 'tunnel' $tunnelRecord)) { throw '隧道进程已退出或身份改变。' }
    $tunnelRecord | Add-Member NoteProperty publicUrl $publicUrl
    Save-PublicRecords $runningPids
    Set-Content $urlFile $publicUrl -Encoding UTF8
    Write-Host "公网候选地址: $publicUrl" -ForegroundColor Magenta
    Write-Host '本机生产服务与新 Host 门禁验证通过；正在执行不携带凭证的公网 GET。' -ForegroundColor Green
    $remoteHome = Get-PublicHttpStatus "$publicUrl/"
    $remoteStatus = Get-PublicHttpStatus "$publicUrl/api/v1/status"
    if ($remoteHome -eq 401 -and $remoteStatus -eq 401 -and (Test-PublicProcess (Get-PublicProcess $tunnelRecord.id) 'tunnel' $tunnelRecord)) {
        Write-Host '公网匿名验证通过（首页/API 均 401，受 Basic 保护）；未向公网发送凭证，未验证公网登录。' -ForegroundColor Green
    } else {
        Write-Warning "公网未验证通过（首页 $remoteHome / API $remoteStatus，预期均 401；0 表示网络失败）。获得 URL 不代表公网可用。"
        if ($remoteHome -eq 200 -or $remoteStatus -eq 200) { throw '公网匿名返回 200，关闭本次隧道。' }
    }
    Write-Host '停止共享: .\scripts\stop_public.ps1（默认保留 PostgreSQL）' -ForegroundColor Gray
} catch {
    if ($tunnelRecord) {
        try {
            if (Stop-VerifiedPublicProcess 'tunnel' $tunnelRecord) {
                $runningPids.Remove('tunnel')
                Save-PublicRecords $runningPids
                if (Test-Path (Join-Path $Local 'public_url.txt')) { Remove-Item (Join-Path $Local 'public_url.txt') -Force }
            }
        } catch { Write-Warning '未能停止本次隧道，请通过 stop_public.ps1 核验处理。' }
    }
    Write-Warning '启动/发布未完成；已启动的本机服务与数据库可能仍在运行，可用 status_public.ps1 检查。'
    throw
} finally {
    foreach ($key in $savedEnvironment.Keys) { [Environment]::SetEnvironmentVariable($key, $savedEnvironment[$key], 'Process') }
    $access = $null
    $updatedAccess = $null
    $savedEnvironment.Clear()
}
