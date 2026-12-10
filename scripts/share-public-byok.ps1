<#
.SYNOPSIS
Start FutureLens in direct-access public share mode with STRICT Visitor-BYOK isolation.
NEVER loads or exposes the host owner's LLM API key; every visitor supplies their own API key in the browser.
#>
param(
    [int]$ApiPort = 8000,
    [int]$WebPort = 3000
)
$ErrorActionPreference = 'Stop'

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$localDir = Join-Path $repoRoot '.local'
$envFile = Join-Path $repoRoot '.env'
$cloudflared = Join-Path $localDir 'cloudflared.exe'
$tunnelLog = Join-Path $localDir 'tunnel.log'
New-Item -ItemType Directory -Force $localDir | Out-Null

if (-not (Test-Path $cloudflared)) {
    throw "cloudflared.exe not found at $cloudflared"
}

# Stop any prior local dev stack + prior cloudflared
& (Join-Path $PSScriptRoot 'dev-down.ps1')
Get-Process cloudflared -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue

# Start PostgreSQL only
& (Join-Path $PSScriptRoot 'dev-up.ps1') -DbOnly

# Load ONLY non-LLM config from .env (strictly skip all LLM_* keys so owner's API key is NEVER exposed!)
if (Test-Path $envFile) {
    Get-Content $envFile -Encoding UTF8 | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith('#') -and $line.Contains('=')) {
            $idx = $line.IndexOf('=')
            $k = $line.Substring(0, $idx).Trim()
            $v = $line.Substring($idx + 1).Trim()
            if ($k -notmatch '^LLM_') {
                [Environment]::SetEnvironmentVariable($k, $v, 'Process')
            }
        }
    }
}

# Enforce strict visitor-BYOK & direct public open mode
$env:FUTURELENS_PUBLIC_OPEN = '1'
$env:FUTURELENS_BYOK_ONLY = '1'
$env:LLM_PROVIDER = 'disabled'
$env:LLM_API_KEY = ''
$env:LLM_BASE_URL = ''
$env:LLM_MODEL = ''
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONUTF8 = '1'
$env:FUTURELENS_REVISION = (git -C $repoRoot rev-parse HEAD)

$py = Join-Path $repoRoot 'backend\.venv\Scripts\python.exe'
$pids = @{}

$apiProc = Start-Process $py `
    -WorkingDirectory (Join-Path $repoRoot 'backend') `
    -ArgumentList @('-B', '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', "$ApiPort") `
    -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $localDir 'api.out.log') `
    -RedirectStandardError (Join-Path $localDir 'api.err.log')
$pids['api'] = $apiProc.Id

$env:NEXT_TELEMETRY_DISABLED = '1'
$env:BACKEND_URL = "http://127.0.0.1:$ApiPort"
$frontendDir = Join-Path $repoRoot 'frontend'
if (-not (Test-Path (Join-Path $frontendDir '.next\BUILD_ID'))) {
    Push-Location $frontendDir
    try {
        & npm run build
        if ($LASTEXITCODE -ne 0) { throw 'Next.js production build failed.' }
    } finally {
        Pop-Location
    }
}
$webProc = Start-Process 'cmd.exe' `
    -WorkingDirectory $frontendDir `
    -ArgumentList @('/c', "npx next start -H 127.0.0.1 -p $WebPort") `
    -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $localDir 'web.out.log') `
    -RedirectStandardError (Join-Path $localDir 'web.err.log')
$pids['web'] = $webProc.Id

# Wait for local backend + frontend readiness & verify llm.configured == false
$ready = $false
for ($i = 0; $i -lt 40; $i++) {
    try {
        $st = Invoke-RestMethod "http://127.0.0.1:$ApiPort/api/v1/status" -TimeoutSec 2
        $w = Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:$WebPort/" -TimeoutSec 3
        if ($st -and $w.StatusCode -eq 200) {
            if ($st.llm.configured -eq $true) {
                throw "SECURITY ABORT: backend llm.configured is still true!"
            }
            $ready = $true
            break
        }
    } catch {
        if ($_.Exception.Message -like 'SECURITY ABORT*') { throw }
        Start-Sleep -Milliseconds 500
    }
}
if (-not $ready) { throw 'Local stack did not become ready in time.' }

# Launch Cloudflare Quick Tunnel
if (Test-Path $tunnelLog) { Remove-Item $tunnelLog -Force -ErrorAction SilentlyContinue }
$tunProc = Start-Process $cloudflared `
    -WorkingDirectory $localDir `
    -ArgumentList @('tunnel', '--no-autoupdate', '--url', "http://127.0.0.1:$WebPort", '--logfile', $tunnelLog) `
    -PassThru -WindowStyle Hidden
$pids['tunnel'] = $tunProc.Id
$pids | ConvertTo-Json | Set-Content (Join-Path $localDir 'pids.json') -Encoding UTF8

$publicUrl = $null
for ($i = 0; $i -lt 40; $i++) {
    if (Test-Path $tunnelLog) {
        $raw = Get-Content $tunnelLog -Raw -ErrorAction SilentlyContinue
        if ($raw -match '(https://[a-zA-Z0-9-]+\.trycloudflare\.com)') {
            $publicUrl = $Matches[1]
            break
        }
    }
    Start-Sleep -Milliseconds 500
}
if (-not $publicUrl) { throw 'Failed to capture trycloudflare.com public URL from tunnel.log.' }

Write-Host "PUBLIC_URL=$publicUrl"
Write-Host "BYOK_ONLY_VERIFIED=true"
Wait-Process -Id $tunProc.Id
