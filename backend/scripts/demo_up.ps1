# Show the app to someone else (a client, a phone on mobile data) from this laptop, through a
# Cloudflare quick tunnel: a temporary public https://<random>.trycloudflare.com address, no
# Cloudflare account needed. PowerShell, from backend\:
#
#   .\scripts\demo_up.ps1               build the site, start tunnel + API + worker + site
#   .\scripts\demo_up.ps1 -SkipBuild    reuse the last build (frontend\dist)
#   .\scripts\demo_up.ps1 -NoTunnel     everything on http://127.0.0.1:4173 only
#   .\scripts\demo_up.ps1 -Studio       demo studio mode: studio framing + retouch on white
#                                       (NOT for official documents; see engine\studio.py)
#
# Needs: cloudflared (https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/
# or: winget install --id Cloudflare.cloudflared), Postgres running, backend\.env as for development.
#
# What it does:
#   1. npm run build (the built site loads much faster over the tunnel than the dev server).
#   2. cloudflared tunnel --url http://127.0.0.1:4173 in its own window; reads the public
#      address from its log.
#   3. API, worker and `vite preview` (the built site, which proxies /api and /mock-pay to the
#      API) each in their own window, with FRONTEND_ORIGIN and PUBLIC_API_URL = the tunnel
#      address, so links in emails and the mock payment page lead back through it.
#   4. Waits until the API answers /health and prints the address.
# HTTPS through the tunnel means a phone's camera works (browsers allow it only on HTTPS).
#
# ANYONE with the address can use the site while it runs (payments are the mock provider:
# nothing is charged). The address changes every run. To stop: close the four windows.
param(
    [switch]$SkipBuild,
    [switch]$NoTunnel,
    [switch]$Studio,
    [int]$Port = 4173
)
$ErrorActionPreference = "Stop"
$backend = Split-Path -Parent $PSScriptRoot
$frontend = Join-Path (Split-Path -Parent $backend) "frontend"
$python = Join-Path $backend ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { throw "No virtual environment at $python (see backend\README.md)" }

function Start-Window([string]$Title, [string]$Dir, [string]$Command) {
    # Own window, so its log stays visible; child processes inherit this one's $env: values.
    Start-Process powershell -WorkingDirectory $Dir -ArgumentList @(
        "-NoExit", "-Command", "`$Host.UI.RawUI.WindowTitle = 'demo: $Title'; $Command")
}

if (-not $SkipBuild) {
    Push-Location $frontend
    try {
        npm run build
        if ($LASTEXITCODE -ne 0) { throw "npm run build failed ($LASTEXITCODE)." }
    } finally { Pop-Location }
}

$site = "http://127.0.0.1:$Port"
$public = $site
if (-not $NoTunnel) {
    $cf = Get-Command cloudflared -ErrorAction SilentlyContinue
    if (-not $cf) {
        foreach ($p in @("${env:ProgramFiles(x86)}\cloudflared\cloudflared.exe", "$env:ProgramFiles\cloudflared\cloudflared.exe")) {
            if (Test-Path $p) { $cf = $p; break }
        }
    } else { $cf = $cf.Source }
    if (-not $cf) { throw "cloudflared not found. Install it: winget install --id Cloudflare.cloudflared (or use -NoTunnel)." }

    $log = Join-Path $env:TEMP ("photo-one-tunnel-" + [guid]::NewGuid().ToString("N") + ".log")
    Start-Window "tunnel" $backend "& '$cf' tunnel --no-autoupdate --url $site --logfile '$log'"
    # The quick tunnel prints its address once Cloudflare has assigned it (usually < 10 s).
    $deadline = (Get-Date).AddSeconds(60)
    $public = $null
    while (-not $public -and (Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 1
        if (Test-Path $log) {
            $m = Select-String -Path $log -Pattern 'https://[a-z0-9-]+\.trycloudflare\.com' | Select-Object -First 1
            if ($m) { $public = $m.Matches[0].Value }
        }
    }
    if (-not $public) { throw "No tunnel address after 60 s: see the 'demo: tunnel' window ($log)." }
}

# Read by app\config.py (environment variables override backend\.env).
$env:FRONTEND_ORIGIN = $public
$env:PUBLIC_API_URL = $public
# Read by app\config.py (demo_studio); the API and the worker both need it.
$env:DEMO_STUDIO = if ($Studio) { "true" } else { "false" }
Start-Window "API" $backend "& '$python' -m uvicorn app.main:app --port 8000"
Start-Window "worker" $backend "& '$python' -m app.worker"
Start-Window "site" $frontend "npm run preview -- --host 127.0.0.1 --port $Port --strictPort"

$deadline = (Get-Date).AddSeconds(90)
$ok = $false
while (-not $ok -and (Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 2
    try { $ok = (Invoke-RestMethod "http://127.0.0.1:8000/health" -TimeoutSec 3).status -eq "ok" } catch { }
}
if (-not $ok) { Write-Warning "The API did not answer /health within 90 s: see the 'demo: API' window." }

Write-Host ""
Write-Host "Demo address: $public" -ForegroundColor Green
if ($Studio) { Write-Host "Studio mode: studio framing and retouch (not for official documents)." -ForegroundColor Cyan }
Write-Host "Wait for 'models loaded' in the worker window before the first photo."
if (-not $NoTunnel) { Write-Host "Anyone with this address can use the site until you close the windows." -ForegroundColor Yellow }
