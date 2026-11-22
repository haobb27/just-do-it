# PowerShell script to check public status
$ErrorActionPreference = 'Stop'
$Root = Split-Path $PSScriptRoot -Parent
$Local = Join-Path $Root '.local'
$PidFile = Join-Path $Local 'public_pids.json'
$UrlFile = Join-Path $Local 'public_url.txt'
. (Join-Path $PSScriptRoot 'public_common.ps1')

Write-Host '=== FutureLens 运行状态检查（仅匿名 GET） ===' -ForegroundColor Cyan
$records = Read-PublicRecords
foreach ($role in @('backend', 'frontend')) {
    $port = if ($role -eq 'backend') { 8000 } else { 3000 }
    $url = if ($role -eq 'backend') { 'http://127.0.0.1:8000/api/v1/status' } else { 'http://127.0.0.1:3000/' }
    try {
        $listeners = @(Get-PublicListeners $port)
        if ($listeners.Count -eq 0) { Write-Host " $role : 未监听 $port" -ForegroundColor Yellow; continue }
        $ids = @($listeners.OwningProcess | Sort-Object -Unique)
        if ($ids.Count -ne 1 -or -not (Test-PublicProcess (Get-PublicProcess $ids[0]) $role)) {
            Write-Warning "$role : $port 有监听，但不能确认是本项目生产服务（可能是旧 dev/其他项目）。"
            continue
        }
        if (@($listeners | Where-Object { $_.LocalAddress -ne '127.0.0.1' }).Count -gt 0) { Write-Warning "$role 监听地址并非仅回环，请检查。" }
        if (-not $records.ContainsKey($role) -or -not (Test-PublicProcess (Get-PublicProcess $ids[0]) $role $records[$role])) {
            Write-Warning "$role 路径属于本项目，但未关联有效的保存记录；不能认定为本次启动。"
        }
        $code = Get-PublicHttpStatus $url
        if ($code -eq 401) { Write-Host " $role : 运行中，匿名 HTTP 401（受保护；未验证登录/业务健康）" -ForegroundColor Green }
        elseif ($code -eq 200) { Write-Warning "$role : 匿名 HTTP 200，门禁未生效，不应发布。" }
        else { Write-Warning "$role : HTTP $code（0 表示连接失败），服务未就绪或配置异常。" }
    } catch { Write-Warning "$role : 无法核验进程/监听状态。" }
}

$tunnel = $records['tunnel']
try {
    if ($tunnel -and $tunnel.id -and (Test-PublicProcess (Get-PublicProcess $tunnel.id) 'tunnel' $tunnel)) {
        Write-Host " 本项目隧道进程已核验 (PID: $($tunnel.id))；进程存在不等于公网可用。" -ForegroundColor Cyan
        if ($tunnel.publicUrl -and (Test-PublicUrl $tunnel.publicUrl)) {
            $url = [string]$tunnel.publicUrl
            Write-Host " 本次记录的公网地址: $url" -ForegroundColor Magenta
            $home = Get-PublicHttpStatus "$url/"
            $api = Get-PublicHttpStatus "$url/api/v1/status"
            if ($home -eq 401 -and $api -eq 401 -and (Test-PublicProcess (Get-PublicProcess $tunnel.id) 'tunnel' $tunnel)) {
                Write-Host ' 公网匿名 GET 验证：首页/API 均 401（受保护；未发送凭证，未验证公网登录）。' -ForegroundColor Green
            } else { Write-Warning "公网未验证通过：首页 $home / API $api，预期均 401；0 表示网络失败。" }
        } else { Write-Warning '隧道进程存在，但没有与其关联的已配置 URL，公网状态未知。' }
    } else {
        if (@(Get-ProjectTunnels).Count -gt 0) { Write-Warning '发现本项目 cloudflared，但没有匹配的 PID/路径/创建时间记录，公网状态未验证。' }
        else { Write-Host ' 本项目隧道：未运行。' -ForegroundColor Yellow }
        if (Test-Path $UrlFile) { Write-Warning '存在历史 public_url.txt；旧网址不是隧道在线证明，未据此探测或宣布在线。' }
    }
} catch { Write-Warning '无法核验本项目隧道状态；未确认公网可用。' }
