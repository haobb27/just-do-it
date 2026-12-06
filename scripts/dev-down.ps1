param([switch]$KeepDb)
$ErrorActionPreference = 'Continue'

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$localDir = Join-Path $repoRoot '.local'
$pidsPath = Join-Path $localDir 'pids.json'
$pgData = Join-Path $localDir 'pgdata'

if (Test-Path $pidsPath) {
    $pids = Get-Content $pidsPath -Raw | ConvertFrom-Json
    foreach ($prop in $pids.PSObject.Properties) {
        $procId = [int]$prop.Value
        if (Get-Process -Id $procId -ErrorAction SilentlyContinue) {
            Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
            Write-Host "Stopped $($prop.Name) (PID $procId)"
        }
    }
    Remove-Item $pidsPath -Force -ErrorAction SilentlyContinue
}

if (-not $KeepDb -and (Test-Path (Join-Path $pgData 'postmaster.pid'))) {
    $candidates = @(
        $env:PG_BIN,
        (Join-Path $localDir 'postgres-runtime\native\bin'),
        'F:\work\qoder-fight\future\.local\postgres-runtime\native\bin',
        'C:\Program Files\PostgreSQL\17\bin',
        'C:\Program Files\PostgreSQL\16\bin'
    ) | Where-Object { $_ -and (Test-Path (Join-Path $_ 'pg_ctl.exe')) }
    $pgBin = @($candidates)[0]
    if ($pgBin) {
        & (Join-Path $pgBin 'pg_ctl.exe') -D $pgData stop -m fast
        Write-Host 'PostgreSQL stopped.'
    }
}
