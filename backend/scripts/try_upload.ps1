# Try the whole flow against a running API + worker (PowerShell, from backend\):
#
#   .\scripts\try_upload.ps1 -Photo tests\fixtures\face_front.jpg
#   .\scripts\try_upload.ps1 -Photo C:\path\to\me.heic -Document gb-passport -Country GB
#
# Creates a guest order, uploads the photo, waits for the worker, prints the report, saves
# the watermarked preview(s), then shows that the final files are locked until payment.
# Uses curl.exe (built into Windows 10/11) because PowerShell 5.1 has no multipart upload.
param(
    [Parameter(Mandatory = $true)][string]$Photo,
    [string]$Country = "AE",
    [string]$Document = "ae-visa",
    [string]$Email = "guest@example.com",
    [string]$Api = "http://127.0.0.1:8000",
    [string]$OutDir = "storage\try"
)
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force $OutDir | Out-Null
$jar = Join-Path $OutDir "cookies.txt"   # the guest session cookie lives here
if (Test-Path $jar) { Remove-Item $jar }

function Invoke-Api([string[]]$CurlArgs) {
    $out = & curl.exe -s -b $jar -c $jar @CurlArgs
    if ($LASTEXITCODE -ne 0) { throw "curl failed ($LASTEXITCODE). Is the API running at $Api ?" }
    return $out
}

# 1. Guest order: only an email. JSON goes through a file to avoid PowerShell quoting issues.
$bodyFile = Join-Path $OutDir "order.json"
@{ country_code = $Country; document_slug = $Document; subject = "adult"; email = $Email } |
    ConvertTo-Json | Set-Content -Encoding ascii $bodyFile
$order = Invoke-Api @("-X", "POST", "$Api/api/orders", "-H", "Content-Type: application/json", "--data-binary", "@$bodyFile") | ConvertFrom-Json
if (-not $order.id) { throw "Order not created" }
Write-Host "Order $($order.id) ($($order.document_name)), status $($order.status)"

# 2. Upload.
$up = Invoke-Api @("-X", "POST", "$Api/api/photos", "-F", "order_id=$($order.id)", "-F", "file=@$Photo") | ConvertFrom-Json
if (-not $up.photo_id) { throw "Upload refused: $($up | ConvertTo-Json -Compress)" }
Write-Host "Uploaded photo $($up.photo_id), job $($up.job_status). Waiting for the worker..."

# 3. Poll until done/failed.
for ($i = 0; $i -lt 180; $i++) {
    $st = Invoke-Api @("$Api/api/photos/$($up.photo_id)") | ConvertFrom-Json
    if ($st.job.status -in @("done", "failed")) { break }
    Start-Sleep -Seconds 1
}
Write-Host "Job: $($st.job.status) after $($st.job.attempts) attempt(s)"
if ($st.job.status -ne "done") { Write-Host $st.job.error; exit 1 }
Write-Host "Engine status: $($st.report.status), verdict: $($st.report.verdict)"
foreach ($m in $st.report.messages) { Write-Host ("  [{0}] {1}: {2}" -f $m.level, $m.id, $m.message_for_user) }

# 4. Files: previews only (not paid yet).
$files = Invoke-Api @("$Api/api/orders/$($order.id)/files") | ConvertFrom-Json
Write-Host "Previews: $($files.previews.Count), finals: $($files.finals.Count) (paid: $($files.paid))"
foreach ($p in $files.previews) {
    $dest = Join-Path $OutDir "preview_$($p.output_id).jpg"
    & curl.exe -s -o $dest "$Api$($p.url)"
    Write-Host "  saved $dest ($($p.width_px)x$($p.height_px))"
}
Write-Host ""
Write-Host "Order status: $((Invoke-Api @("$Api/api/orders/$($order.id)") | ConvertFrom-Json).status)"
Write-Host "To unlock the final files (development only):"
Write-Host "  python scripts\dev_mark_paid.py $($order.id)"
Write-Host "then list them (the signed URLs expire in 5 minutes):"
Write-Host "  curl.exe -s -b $jar $Api/api/orders/$($order.id)/files"
