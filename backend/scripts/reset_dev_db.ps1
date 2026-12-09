# Start the development database again from empty (PowerShell, from backend\):
#
#   .\scripts\reset_dev_db.ps1                          asks first
#   .\scripts\reset_dev_db.ps1 -Force                   no question
#   .\scripts\reset_dev_db.ps1 -AdminEmail me@x.com     also create an admin (password prompt)
#
# 1. Drops and re-creates the database in DATABASE_URL, deletes storage\orders and
#    storage\emails (scripts\reset_dev_db.py; refuses unless ENVIRONMENT=development and the
#    database is on this machine).
# 2. alembic upgrade head (all tables).
# 3. With -AdminEmail: scripts\create_admin.py.
# Stop the API and worker first (the drop closes their connections anyway).
#   .\scripts\reset_dev_db.ps1 -KeepFiles               keep storage\orders and storage\emails
param(
    [switch]$Force,
    [switch]$KeepFiles,
    [string]$AdminEmail
)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)       # backend\
$py = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }

if (-not $Force) {
    $answer = Read-Host "Delete ALL data in the development database and local order files? Type yes"
    if ($answer -ne "yes") { Write-Host "Nothing changed."; exit 1 }
}

$resetArgs = @("scripts\reset_dev_db.py", "--yes")
if ($KeepFiles) { $resetArgs += "--keep-files" }
& $py @resetArgs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

& $py -m alembic upgrade head
if ($LASTEXITCODE -ne 0) { throw "alembic upgrade failed ($LASTEXITCODE)." }

if ($AdminEmail) {
    & $py scripts\create_admin.py $AdminEmail
    if ($LASTEXITCODE -ne 0) { throw "create_admin failed ($LASTEXITCODE)." }
}
Write-Host "Done: empty database at the latest migration."
