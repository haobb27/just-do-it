param(
    [int]$ApiPort = 8000,
    [int]$WebPort = 3000,
    [switch]$DbOnly
)
$ErrorActionPreference = 'Stop'

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$localDir = Join-Path $repoRoot '.local'
$pgData = Join-Path $localDir 'pgdata'
$envFile = Join-Path $repoRoot '.env'
New-Item -ItemType Directory -Force $localDir | Out-Null

# Parse .env; only export to process env when starting app services (not -DbOnly)
$envMap = @{}
if (Test-Path $envFile) {
    Get-Content $envFile -Encoding UTF8 | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith('#') -and $line.Contains('=')) {
            $idx = $line.IndexOf('=')
            $k = $line.Substring(0, $idx).Trim()
            $v = $line.Substring($idx + 1).Trim()
            $envMap[$k] = $v
            if (-not $DbOnly) {
                [Environment]::SetEnvironmentVariable($k, $v, 'Process')
            }
        }
    }
}

$pgPort = 55435
if ($envMap.ContainsKey('DATABASE_URL') -and $envMap['DATABASE_URL'] -match ':(\d+)/') {
    $pgPort = [int]$Matches[1]
}

function Find-PgBin {
    if ($env:PG_BIN -and (Test-Path (Join-Path $env:PG_BIN 'pg_ctl.exe'))) { return $env:PG_BIN }
    $cmd = Get-Command pg_ctl.exe -ErrorAction SilentlyContinue
    if ($cmd) { return (Split-Path $cmd.Source -Parent) }
    $candidates = @(
        (Join-Path $localDir 'postgres-runtime\native\bin'),
        'F:\work\qoder-fight\future\.local\postgres-runtime\native\bin',
        'C:\Program Files\PostgreSQL\17\bin',
        'C:\Program Files\PostgreSQL\16\bin'
    )
    foreach ($c in $candidates) {
        if (Test-Path (Join-Path $c 'pg_ctl.exe')) { return $c }
    }
    throw 'PostgreSQL binaries (pg_ctl.exe) not found. Set $env:PG_BIN or add PostgreSQL bin to PATH.'
}

$pgBin = Find-PgBin
$pgCtl = Join-Path $pgBin 'pg_ctl.exe'

# 1. Start PostgreSQL if not already listening
$pgListening = Get-NetTCPConnection -State Listen -LocalPort $pgPort -ErrorAction SilentlyContinue
if (-not $pgListening) {
    if (-not (Test-Path (Join-Path $pgData 'PG_VERSION'))) {
        throw "PostgreSQL data directory not initialized at $pgData."
    }
    $pgLog = Join-Path $localDir 'postgres.log'
    & $pgCtl -D $pgData -l $pgLog -o "-p $pgPort -h 127.0.0.1" start
    if ($LASTEXITCODE -ne 0) { throw "pg_ctl start failed (exit $LASTEXITCODE)" }
    Write-Host "PostgreSQL started on 127.0.0.1:$pgPort"
} else {
    Write-Host "PostgreSQL already listening on 127.0.0.1:$pgPort"
}

if ($DbOnly) { exit 0 }

$py = Join-Path $repoRoot 'backend\.venv\Scripts\python.exe'
if (-not (Test-Path $py)) {
    throw "Backend virtualenv not found at $py. Run: uv sync --project backend"
}

# 2. Run Alembic migrations
Push-Location (Join-Path $repoRoot 'backend')
try {
    & $py -m alembic upgrade head
    if ($LASTEXITCODE -ne 0) { throw 'Alembic migration failed' }
} finally {
    Pop-Location
}

$pidsPath = Join-Path $localDir 'pids.json'
$pids = @{}

# 3. Start Backend API
$apiListening = Get-NetTCPConnection -State Listen -LocalPort $ApiPort -ErrorAction SilentlyContinue
if (-not $apiListening) {
    $env:PYTHONDONTWRITEBYTECODE = '1'
    $env:PYTHONUTF8 = '1'
    $env:FUTURELENS_REVISION = (git -C $repoRoot rev-parse HEAD)
    $apiProc = Start-Process $py `
        -WorkingDirectory (Join-Path $repoRoot 'backend') `
        -ArgumentList @('-B', '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', "$ApiPort") `
        -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $localDir 'api.out.log') `
        -RedirectStandardError (Join-Path $localDir 'api.err.log')
    $pids['api'] = $apiProc.Id
    Write-Host "Backend API starting (PID $($apiProc.Id)) on http://127.0.0.1:$ApiPort"
} else {
    Write-Host "Backend API already listening on 127.0.0.1:$ApiPort"
}

# 4. Start Frontend Web
$webListening = Get-NetTCPConnection -State Listen -LocalPort $WebPort -ErrorAction SilentlyContinue
if (-not $webListening) {
    $env:NEXT_TELEMETRY_DISABLED = '1'
    $env:BACKEND_URL = "http://127.0.0.1:$ApiPort"
    $webProc = Start-Process 'cmd.exe' `
        -WorkingDirectory (Join-Path $repoRoot 'frontend') `
        -ArgumentList @('/c', "npx next dev -H 127.0.0.1 -p $WebPort") `
        -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $localDir 'web.out.log') `
        -RedirectStandardError (Join-Path $localDir 'web.err.log')
    $pids['web'] = $webProc.Id
    Write-Host "Frontend Web starting (PID $($webProc.Id)) on http://127.0.0.1:$WebPort"
} else {
    Write-Host "Frontend Web already listening on 127.0.0.1:$WebPort"
}

if ($pids.Count -gt 0) {
    $pids | ConvertTo-Json | Set-Content $pidsPath -Encoding UTF8
}

# 5. Wait for API readiness
$ready = $false
for ($i = 0; $i -lt 30; $i++) {
    try {
        $null = Invoke-RestMethod "http://127.0.0.1:$ApiPort/api/v1/status" -TimeoutSec 2
        $ready = $true
        break
    } catch {
        Start-Sleep -Milliseconds 500
    }
}
if (-not $ready) { throw "API did not become ready on http://127.0.0.1:$ApiPort/api/v1/status" }
Write-Host "FutureLens ready: API http://127.0.0.1:$ApiPort | Web http://127.0.0.1:$WebPort"
