$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$py = Join-Path $repoRoot 'backend\.venv\Scripts\python.exe'
$envFile = Join-Path $repoRoot '.env'

$pgPort = 55435
if (Test-Path $envFile) {
    Get-Content $envFile -Encoding UTF8 | ForEach-Object {
        if ($_ -match '^DATABASE_URL=.*:(\d+)/') { $pgPort = [int]$Matches[1] }
    }
}

$startedPg = $false
if (-not (Get-NetTCPConnection -State Listen -LocalPort $pgPort -ErrorAction SilentlyContinue)) {
    & (Join-Path $PSScriptRoot 'dev-up.ps1') -DbOnly
    $startedPg = $true
}

try {
    $env:PYTHONDONTWRITEBYTECODE = '1'
    $env:PYTHONUTF8 = '1'
    & $py (Join-Path $PSScriptRoot 'sync_feeds.py')
    if ($LASTEXITCODE -ne 0) { throw "sync_feeds.py failed (exit $LASTEXITCODE)" }
} finally {
    if ($startedPg) {
        & (Join-Path $PSScriptRoot 'dev-down.ps1')
    }
}
