# Start the API and the worker for the end-to-end tests, each in its own window (PowerShell,
# from backend\):
#
#   .\scripts\e2e_stack.ps1                 then, in frontend\:  npm run e2e
#   .\scripts\e2e_stack.ps1 -FinalModel ""  (no final render: files released at payment)
#
# Both run with FINAL_BG_MODEL=isnet-general-use (the fast preview model), so the tests go
# through the render_final path that a server with FINAL_BG_MODEL=birefnet-portrait-int8 uses,
# but "Preparing your final photo" lasts seconds, not 2-3 minutes.
# Both processes need it: the API decides at payment whether to queue a render_final job,
# the worker decides which model that job uses. Close the two windows to stop them.
param(
    [string]$FinalModel = "isnet-general-use"
)
$ErrorActionPreference = "Stop"
$backend = Split-Path -Parent $PSScriptRoot
$python = Join-Path $backend ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { throw "No virtual environment at $python (see backend\README.md)" }

# Child processes inherit this process's environment variables.
$env:FINAL_BG_MODEL = $FinalModel
$label = if ($FinalModel) { $FinalModel } else { "(off)" }
foreach ($cmd in @("-m uvicorn app.main:app --port 8000", "-m app.worker")) {
    Start-Process powershell -WorkingDirectory $backend -ArgumentList @(
        "-NoExit", "-Command",
        "`$Host.UI.RawUI.WindowTitle = 'e2e: $cmd (FINAL_BG_MODEL=$label)'; & '$python' $cmd")
}
Write-Host "API + worker starting with FINAL_BG_MODEL=$label. Wait for 'worker started', then: cd ..\frontend; npm run e2e"
