# Show the app to someone else (a client, a phone on mobile data) from this laptop, through a
# Cloudflare quick tunnel: a temporary public https://<random>.trycloudflare.com address, no
# Cloudflare account needed. PowerShell, from backend\:
#
#   .\scripts\demo_up.ps1               build the site, start tunnel + API + worker + site
#   .\scripts\demo_up.ps1 -SkipBuild    reuse the last build (frontend\dist)
#   .\scripts\demo_up.ps1 -NoTunnel     everything on http://127.0.0.1:4173 only
#   .\scripts\demo_up.ps1 -Studio       demo studio mode ON: your own framing, cut out onto white, light
#                                       finish (NOT for official documents; see engine\studio.py)
#   .\scripts\demo_up.ps1 -NoStudio     demo studio mode OFF (normal document photos)
#   no switch: the mode comes from backend\.env (DEMO_STUDIO=true / false)
#
# Needs: cloudflared (https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/
# or: winget install --id Cloudflare.cloudflared), Postgres running, backend\.env as for development.
#
# What it does:
#   0. Stops what an earlier run (or a hand-started dev server) left running: the "demo:"
#      windows, and any API / worker / site of THIS project (python from this project's
#      .venv, vite from its frontend folder), with their child processes. A worker left over
#      from an earlier run would otherwise take jobs with the OLD code and the old mode.
#      Then waits until ports 8000 and the site port are free.
#   1. npm run build (the built site loads much faster over the tunnel than the dev server).
#   2. cloudflared tunnel --url http://127.0.0.1:4173 in its own window; reads the public
#      address from its log.
#   3. API, worker and `vite preview` (the built site, which proxies /api and /mock-pay to the
#      API) each in their own window, with FRONTEND_ORIGIN and PUBLIC_API_URL = the tunnel
#      address, so links in emails and the mock payment page lead back through it.
#   4. Waits until the API answers /health, checks it runs in the mode asked for (studio
#      or not), and prints the address. The worker window says "demo studio mode: ON / off".
# HTTPS through the tunnel means a phone's camera works (browsers allow it only on HTTPS).
#
# ANYONE with the address can use the site while it runs (payments are the mock provider:
# nothing is charged). The address changes every run. To stop: close the four windows
# (or just run this script again: it stops the old ones first).
param(
    [switch]$SkipBuild,
    [switch]$NoTunnel,
    [switch]$Studio,
    [switch]$NoStudio,
    [int]$Port = 4173
)
$ErrorActionPreference = "Stop"
$backend = Split-Path -Parent $PSScriptRoot
$frontend = Join-Path (Split-Path -Parent $backend) "frontend"
$python = Join-Path $backend ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { throw "No virtual environment at $python (see backend\README.md)" }

function Stop-OldDemo {
    # Every process of an earlier demo / dev run of this project:
    #  - the "demo: ..." PowerShell windows this script opens (killing the window's tree
    #    also stops the API / worker / site / tunnel inside it);
    #  - python running the API or the worker from THIS project's .venv, also hand-started
    #    ones. Matched by executable path, not command line: `python -m app.worker` in an
    #    activated venv does not show the path, and the venv's python.exe starts the real
    #    interpreter as a child (so the parent's path counts too). Another project's
    #    `uvicorn app.main:app` is left alone;
    #  - node running vite from this project's frontend folder.
    $venv = (Join-Path $backend ".venv").ToLower()
    $front = [regex]::Escape($frontend)
    $all = Get-CimInstance Win32_Process
    $byId = @{}
    foreach ($p in $all) { $byId[$p.ProcessId] = $p }
    function In-Venv($p) {
        if (-not $p) { return $false }
        $exe = "$($p.ExecutablePath)".ToLower()
        $parent = $byId[$p.ParentProcessId]
        return $exe.StartsWith($venv) -or ($parent -and "$($parent.ExecutablePath)".ToLower().StartsWith($venv))
    }
    $old = $all | Where-Object {
        $c = $_.CommandLine
        $c -and $_.ProcessId -ne $PID -and (
            $c -match "WindowTitle = 'demo: " -or
            ((In-Venv $_) -and $c -match 'uvicorn|app\.main|app\.worker|multiprocessing') -or
            ($c -match $front -and $c -match 'vite'))
    }
    foreach ($p in $old) {
        $cmd = ($p.CommandLine -replace '\s+', ' ')
        Write-Host ("Stopping old process {0}: {1}" -f $p.ProcessId, $cmd.Substring(0, [Math]::Min(100, $cmd.Length)))
        # /T: the whole tree (the worker's job processes, npm's node child); /F: no prompt.
        # A process already gone with its parent's tree just makes taskkill complain: ignored.
        # (Windows PowerShell 5.1 turns a native program's stderr into an error record, and
        # with $ErrorActionPreference = "Stop" that ended the whole script: so "Continue" here.)
        $ErrorActionPreference = "Continue"
        & taskkill.exe /PID $p.ProcessId /T /F 2>&1 | Out-Null
        $ErrorActionPreference = "Stop"
    }
    # Wait until the ports are free (a killed server releases its socket within a moment).
    foreach ($port in @(8000, $Port)) {
        $deadline = (Get-Date).AddSeconds(15)
        while ((Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) -and (Get-Date) -lt $deadline) {
            Start-Sleep -Milliseconds 300
        }
        $still = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
        if ($still) { throw "Port $port is still in use (process $($still[0].OwningProcess)): stop it and run again." }
    }
}

function Start-Window([string]$Title, [string]$Dir, [string]$Command) {
    # Own window, so its log stays visible; child processes inherit this one's $env: values.
    Start-Process powershell -WorkingDirectory $Dir -ArgumentList @(
        "-NoExit", "-Command", "`$Host.UI.RawUI.WindowTitle = 'demo: $Title'; $Command")
}

Stop-OldDemo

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
# Read by app\config.py (demo_studio); the API and the worker both inherit it. Only a switch
# sets it. Without one it is REMOVED, so backend\.env decides: this script used to set "false"
# whenever -Studio was left out, which switched studio mode off behind .env's back (and, as
# $env: is process-wide, left DEMO_STUDIO=false in the calling terminal too).
if ($Studio -and $NoStudio) { throw "Use -Studio or -NoStudio, not both." }
if ($Studio) { $env:DEMO_STUDIO = "true" }
elseif ($NoStudio) { $env:DEMO_STUDIO = "false" }
else { Remove-Item Env:DEMO_STUDIO -ErrorAction SilentlyContinue }
Start-Window "API" $backend "& '$python' -m uvicorn app.main:app --port 8000"
Start-Window "worker" $backend "& '$python' -m app.worker"
Start-Window "site" $frontend "npm run preview -- --host 127.0.0.1 --port $Port --strictPort"

$deadline = (Get-Date).AddSeconds(90)
$ok = $false
$health = $null
while (-not $ok -and (Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 2
    try { $health = Invoke-RestMethod "http://127.0.0.1:8000/health" -TimeoutSec 3; $ok = $health.status -eq "ok" } catch { }
}
if (-not $ok) { Write-Warning "The API did not answer /health within 90 s: see the 'demo: API' window." }
elseif (($Studio -or $NoStudio) -and [bool]$health.demo_studio -ne [bool]$Studio) {
    # The worker gets the same $env:DEMO_STUDIO as the API; a mismatch means something else
    # (an old process) decided the mode.
    Write-Warning "The API reports demo_studio=$($health.demo_studio) but -Studio was $([bool]$Studio)."
}

Write-Host ""
Write-Host "Demo address: $public" -ForegroundColor Green
if ($ok -and $health.demo_studio) { Write-Host "Studio mode ON: own framing on white, light finish (not for official documents)." -ForegroundColor Cyan }
elseif ($ok) { Write-Host "Studio mode OFF: normal document photos (backend\.env DEMO_STUDIO, or -Studio)." -ForegroundColor Cyan }
Write-Host "Wait for 'models loaded' in the worker window before the first photo."
if (-not $NoTunnel) { Write-Host "Anyone with this address can use the site until you close the windows." -ForegroundColor Yellow }
