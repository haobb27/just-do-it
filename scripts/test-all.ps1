param([switch]$SkipFrontend, [switch]$SkipBackend, [string[]]$PytestArgs = @())
$ErrorActionPreference = 'Stop'

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$localDir = Join-Path $repoRoot '.local'
$pgData = Join-Path $localDir 'pgdata'
$envFile = Join-Path $repoRoot '.env'

# Load TEST_DATABASE_URL / DATABASE_URL from .env
$testDbUrl = $env:TEST_DATABASE_URL
$pgPort = 55435
if (Test-Path $envFile) {
    Get-Content $envFile -Encoding UTF8 | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith('#') -and $line.Contains('=')) {
            $idx = $line.IndexOf('=')
            $k = $line.Substring(0, $idx).Trim()
            $v = $line.Substring($idx + 1).Trim()
            if ($k -eq 'TEST_DATABASE_URL' -and -not $testDbUrl) { $testDbUrl = $v }
            if ($k -eq 'DATABASE_URL' -and $v -match ':(\d+)/') { $pgPort = [int]$Matches[1] }
        }
    }
}

$startedPg = $false
if (-not $SkipBackend) {
    $pgListening = Get-NetTCPConnection -State Listen -LocalPort $pgPort -ErrorAction SilentlyContinue
    if (-not $pgListening -and (Test-Path (Join-Path $pgData 'PG_VERSION'))) {
        & (Join-Path $PSScriptRoot 'dev-up.ps1') -DbOnly
        $startedPg = $true
    }
}

try {
    if (-not $SkipBackend) {
        $py = Join-Path $repoRoot 'backend\.venv\Scripts\python.exe'
        if (-not (Test-Path $py)) { throw "Backend virtualenv not found at $py" }
        $env:PYTHONDONTWRITEBYTECODE = '1'
        $env:PYTHONUTF8 = '1'
        if ($testDbUrl) { $env:TEST_DATABASE_URL = $testDbUrl }
        Push-Location (Join-Path $repoRoot 'backend')
        try {
            Write-Host '=== Backend: Ruff ==='
            & $py -m ruff check app tests
            if ($LASTEXITCODE -ne 0) { throw 'Ruff failed' }

            Write-Host '=== Backend: Pytest ==='
            if ($PytestArgs.Count -gt 0) {
                & $py -m pytest -q @PytestArgs
            } else {
                & $py -m pytest -q
            }
            if ($LASTEXITCODE -ne 0) { throw 'Pytest failed' }
        } finally {
            Pop-Location
        }
    }

    if (-not $SkipFrontend) {
        Push-Location (Join-Path $repoRoot 'frontend')
        try {
            Write-Host '=== Frontend: TypeScript ==='
            & npx.cmd tsc --noEmit
            if ($LASTEXITCODE -ne 0) { throw 'tsc failed' }

            Write-Host '=== Frontend: Vitest ==='
            & npx.cmd vitest run
            if ($LASTEXITCODE -ne 0) { throw 'Vitest failed' }
        } finally {
            Pop-Location
        }
    }

    Write-Host '=== ALL CHECKS PASSED ==='
} finally {
    if ($startedPg) {
        & (Join-Path $PSScriptRoot 'dev-down.ps1')
    }
}
