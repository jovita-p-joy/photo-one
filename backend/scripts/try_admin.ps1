# Admin from the command line (PowerShell, from backend\), against a running API:
#
#   .\scripts\try_admin.ps1                                        list the review queue
#   .\scripts\try_admin.ps1 -Approve <order_id> -Note "Looks fine"  approve one order, list again
#
# Asks for the admin email and password (the password at a hidden prompt; it is never put on
# a command line or in a file). -Email skips the email question; -Credential (a PSCredential)
# skips both, e.g. for automation.
# The review queue holds paid WARN orders waiting for review, and orders with a payment
# flagged "needs refund". Approve: releases a reviewed order, or overrides a failed photo
# that has outputs (a note is required for that).
# Uses curl.exe because the session cookie is Secure: curl sends it to http://127.0.0.1,
# PowerShell's own web cmdlets do not.
param(
    [string]$Email,
    [System.Management.Automation.PSCredential]$Credential,
    [string]$Approve,
    [string]$Note = "",
    [string]$Api = "http://127.0.0.1:8000"
)
$ErrorActionPreference = "Stop"
if ($Approve -and -not ($Approve -as [guid])) { throw "-Approve needs an order id (a UUID), got '$Approve'." }

# Bodies go to curl on stdin ("@-"): nothing secret on the command line or on disk.
# UTF-8 without BOM, so passwords with non-ASCII characters arrive intact.
$OutputEncoding = New-Object System.Text.UTF8Encoding $false
$jar = Join-Path $env:TEMP ("photo-one-admin-" + [guid]::NewGuid().ToString("N") + ".txt")

function Invoke-Api([string]$Method, [string]$Path, [string]$Json = $null) {
    # Returns @{ status = <int>; body = <parsed JSON or text> }.
    $args_ = @("-s", "-b", $jar, "-c", $jar, "-X", $Method, "-w", "`n%{http_code}", "$Api$Path")
    if ($null -ne $Json) {
        $out = $Json | & curl.exe @args_ -H "Content-Type: application/json" --data-binary "@-"
    } else {
        $out = & curl.exe @args_
    }
    if ($LASTEXITCODE -ne 0) { throw "curl failed ($LASTEXITCODE). Is the API running at $Api ?" }
    $lines = @($out)
    $status = [int]$lines[-1]
    $text = ($lines | Select-Object -First ($lines.Count - 1)) -join "`n"
    $body = $text
    try { if ($text) { $body = $text | ConvertFrom-Json } } catch { }
    return @{ status = $status; body = $body }
}

function Show-Error($r) {
    $d = $r.body.detail
    if ($d -is [string]) { return $d }
    return ($r.body | ConvertTo-Json -Depth 6 -Compress)
}

function Show-Queue {
    $r = Invoke-Api GET "/api/admin/review-queue"
    if ($r.status -ne 200) { throw "Review queue: HTTP $($r.status): $(Show-Error $r)" }
    Write-Host ""
    Write-Host "Review queue: $($r.body.total) order(s)"
    if ($r.body.total -gt 0) {
        $r.body.items | ForEach-Object {
            [pscustomobject]@{
                order_id     = $_.id
                status       = $_.status
                verdict      = $_.verdict
                needs_refund = $_.needs_refund
                document     = $_.document_slug
                customer     = $_.customer_email
                paid_aed     = $_.amount_due_aed
                paid_at      = if ($_.paid_at) { ([datetime]$_.paid_at).ToString("yyyy-MM-dd HH:mm") } else { "" }
            }
        } | Format-Table -AutoSize | Out-String -Width 200 | Write-Host
    }
}

try {
    # 1. Credentials: password only through a hidden prompt (or a PSCredential).
    if (-not $Credential) {
        if (-not $Email) { $Email = Read-Host "Admin email" }
        $secure = Read-Host "Password" -AsSecureString
        $Credential = New-Object System.Management.Automation.PSCredential($Email, $secure)
    }
    $login = @{ email = $Credential.UserName; password = $Credential.GetNetworkCredential().Password } |
        ConvertTo-Json -Compress

    # 2. Log in (the session cookie goes to a temp cookie file, deleted at the end).
    $r = Invoke-Api POST "/api/auth/login" $login
    $login = $null
    if ($r.status -ne 200) { throw "Login failed: HTTP $($r.status): $(Show-Error $r)" }
    if ($r.body.role -ne "admin") { throw "$($r.body.email) is not an admin (role: $($r.body.role))." }
    Write-Host "Logged in as $($r.body.email) (admin)"

    # 3. The review queue.
    Show-Queue

    # 4. Optional: approve one order, then show the queue again.
    if ($Approve) {
        $body = @{ note = $Note } | ConvertTo-Json -Compress
        $r = Invoke-Api POST "/api/admin/orders/$Approve/approve" $body
        if ($r.status -ne 200) { throw "Approve failed: HTTP $($r.status): $(Show-Error $r)" }
        Write-Host "Approved $Approve -> result: $($r.body.result), status: $($r.body.status)"
        Show-Queue
    }
}
finally {
    if (Test-Path $jar) { Remove-Item $jar -Force }
}
