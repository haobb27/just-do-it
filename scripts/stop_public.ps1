# PowerShell script to stop Cloudflare Tunnel, Frontend, and Backend
param([switch]$StopDatabase)

$ErrorActionPreference = 'Stop'
$Root = Split-Path $PSScriptRoot -Parent
$Local = Join-Path $Root '.local'
$PidFile = Join-Path $Local 'public_pids.json'
. (Join-Path $PSScriptRoot 'public_common.ps1')

Write-Host '=== 正在停止经路径核验的 FutureLens 公网共享与服务 ===' -ForegroundColor Cyan
$records = Read-PublicRecords
$unresolved = $false
$blockedIds = @{}
foreach ($role in @('tunnel', 'frontend', 'backend')) {
    if (-not $records.ContainsKey($role)) { continue }
    $record = $records[$role]
    try {
        if (-not $record.id) {
            Write-Warning "$role 为旧 wrapper/纯 PID 记录，拒绝据此终止；将按监听端口和 Root 路径重新核验。"
            $legacyId = 0
            if ([int]::TryParse([string]$record, [ref]$legacyId) -and -not (Get-PublicProcess $legacyId)) { $records.Remove($role) }
            else { $unresolved = $true }
            continue
        }
        if (Stop-VerifiedPublicProcess $role $record) { $records.Remove($role) }
        else { $blockedIds[[int]$record.id] = $true; $unresolved = $true }
    } catch {
        if ($record.id) { $blockedIds[[int]$record.id] = $true }
        $unresolved = $true
        Write-Warning "$role 未停止；进程身份不明或无操作权限。"
    }
}

foreach ($role in @('tunnel', 'frontend', 'backend')) {
    try {
        $candidates = @()
        if ($role -eq 'tunnel') { $candidates = @(Get-ProjectTunnels) }
        else {
            $port = if ($role -eq 'backend') { 8000 } else { 3000 }
            foreach ($processId in @(Get-PublicListeners $port | Select-Object -ExpandProperty OwningProcess -Unique)) {
                $process = Get-PublicProcess $processId
                if ($process) { $candidates += $process }
            }
        }
        foreach ($process in $candidates) {
            if ($blockedIds.ContainsKey([int]$process.ProcessId)) { continue }
            if (-not (Test-PublicProcess $process $role)) {
                Write-Warning "保留 PID $($process.ProcessId)：无法通过可执行路径和命令行证明是本项目的 $role；不会按端口或进程名称盲杀。"
                $unresolved = $true
                continue
            }
            $candidateRecord = New-PublicRecord $process
            if (-not (Stop-VerifiedPublicProcess $role $candidateRecord)) { $unresolved = $true }
        }
    } catch {
        $unresolved = $true
        Write-Warning "$role 残留进程检查/停止未完成。"
    }
}

if ($records.Count -gt 0) { Save-PublicRecords $records }
elseif (Test-Path $PidFile) { Remove-Item $PidFile -Force }
if (@(Get-ProjectTunnels).Count -eq 0) {
    $urlFile = Join-Path $Local 'public_url.txt'
    if (Test-Path $urlFile) { Remove-Item $urlFile -Force }
} else { $unresolved = $true }

if ($StopDatabase) {
    Write-Host '停止本地 PostgreSQL 数据库（显式 -StopDatabase）...' -ForegroundColor Yellow
    & $PythonExe (Join-Path $PSScriptRoot 'local_db.py') stop
    if ($LASTEXITCODE -ne 0) { throw '本地 PostgreSQL 停止失败。' }
} else { Write-Host 'PostgreSQL 已保留；只有 -StopDatabase 才会停止数据库。' -ForegroundColor Gray }

if ($unresolved) { Write-Warning '安全停止检查完成；有未核验/不属于本项目的进程或旧 PID 记录被保留，不能宣称全部停止。' }
else { Write-Host '已核验的本项目公网隧道、生产前端和后端已停止。' -ForegroundColor Green }
