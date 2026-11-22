param([ValidateSet("backend", "frontend", "migrate", "test")][string]$Service = "backend")
$ErrorActionPreference = "Stop"
$Root = Split-Path $PSScriptRoot -Parent
$oldLocalMode = $env:FUTURELENS_LOCAL_DEV
try {
    if ($Service -in @("frontend", "backend")) { $env:FUTURELENS_LOCAL_DEV = "1" }
    if ($Service -eq "frontend") {
        Push-Location (Join-Path $Root "frontend")
        try { npm run dev -- --hostname 127.0.0.1; if ($LASTEXITCODE -ne 0) { throw "Frontend exited with $LASTEXITCODE" } }
        finally { Pop-Location }
    } else {
        Push-Location (Join-Path $Root "backend")
        try {
            if ($Service -eq "migrate") {
                uv run --extra qoder alembic upgrade head
                if ($LASTEXITCODE -ne 0) { throw "Migration failed" }
                uv run --extra qoder python -m app.seed
            } elseif ($Service -eq "test") {
                uv run --extra qoder python ../scripts/test_backend.py
            } else {
                uv run --extra qoder uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers
            }
            if ($LASTEXITCODE -ne 0) { throw "Command exited with $LASTEXITCODE" }
        } finally { Pop-Location }
    }
} finally {
    $env:FUTURELENS_LOCAL_DEV = $oldLocalMode
}
