<#
.SYNOPSIS
    Change the state of a WHMCS order: accept (AcceptOrder), cancel
    (CancelOrder), mark fraud (FraudOrder), or release a fraud hold
    (PendingOrder).

.DESCRIPTION
    Wraps the WHMCS order state-change actions with the same credential / error
    conventions as the other write scripts in this repo. Emits a single JSON
    object on stdout: { action, dryRun, orderid, requested, skipped? }.

    SAFETY: there is intentionally NO bulk / automatic accept loop here. Each
    live state change is a single explicit invocation. The one batch caller is
    workflow 239 (cancel / release only, Clarke-approved), which releases with
    -OnlyIfStatus Fraud and then cancels with -OnlyIfStatus Pending, so a listed
    order in any other state is skipped. -DryRun previews the
    request without writing (secrets redacted) and skips the status pre-check.

    On a live run the script first reads the order's current status (GetOrders)
    and refuses a no-op or illegal transition, emitting
    { ..., skipped = 'already-<status>' } instead of calling the API:
      - accept : only a Pending order can be accepted
      - cancel : a Cancelled order is left alone; a Fraud order is refused with
                 a message to release it first (WHMCS CancelOrder needs Pending),
                 unless -ReleaseFirst is set: then the hold is released
                 (PendingOrder), the status is read again, and the cancel runs
                 only if the order now reads Pending. One run, one gate tap.
      - fraud  : a Fraud order is left alone
      - release: only a Fraud order can be released; it moves back to Pending,
                 where the normal review and accept steps take over. Release
                 never accepts or provisions anything by itself.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [int]$OrderId,

    [Parameter(Mandatory = $true)]
    [ValidateSet('accept', 'cancel', 'fraud', 'release')]
    [string]$Action,

    # Free-text reason recorded on cancel/fraud (optional).
    [Parameter()]
    [string]$Reason,

    # accept-only: run product auto-setup / module create on acceptance.
    [Parameter()]
    [switch]$AutoSetup,

    # cancel-only: if the order is in Fraud, release the hold (PendingOrder) and
    # then cancel it in the same run. Ignored for an order that is not in Fraud.
    [Parameter()]
    [switch]$ReleaseFirst,

    # accept/cancel: send the related WHMCS email (default: suppressed).
    [Parameter()]
    [switch]$SendEmail,

    [Parameter()]
    [string]$ApiUrl,

    [Parameter()]
    [string]$Identifier,

    [Parameter()]
    [string]$Secret,

    [Parameter()]
    [string]$CredentialsJson,

    [Parameter()]
    [string]$AccessKey,

    [Parameter()]
    [switch]$DryRun,

    # Batch guard (workflow 239): on a live run, skip the order unless its current
    # status is exactly this one (e.g. 'Fraud'), so a batch cancel can never touch
    # an Active or Pending order that was listed by mistake.
    [Parameter()]
    [ValidateSet('', 'Pending', 'Fraud')]
    [string]$OnlyIfStatus = ''
)

$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot 'whmcs-api-common.ps1')

function Get-WhmcsOrderStatus {
    # Returns the current status string for an order id, or $null if not found.
    [OutputType([string])]
    param(
        [Parameter(Mandatory = $true)][string]$ApiUrl,
        [Parameter(Mandatory = $true)][hashtable]$Auth,
        [Parameter(Mandatory = $true)][int]$OrderId
    )
    $body = $Auth.Clone()
    $body.action = 'GetOrders'
    $body.id = $OrderId
    $resp = Invoke-WhmcsApi -ApiUrl $ApiUrl -Body $body

    $orders = @()
    if ($resp.orders -and $resp.orders.order) { $orders = @($resp.orders.order) }
    elseif ($resp.orders -is [System.Array]) { $orders = @($resp.orders) }

    foreach ($o in $orders) {
        $oid = $null
        try { $oid = [string]$o.id } catch {}
        if ($oid -eq [string]$OrderId) { return [string]$o.status }
    }
    return $null
}

try {
    if ($ReleaseFirst -and $Action -ne 'cancel') {
        throw "-ReleaseFirst only applies to action 'cancel' (got '$Action')."
    }
    $api = Resolve-WhmcsApiUrl -ApiUrlParam $ApiUrl
    $creds = Resolve-WhmcsCredentials -IdentifierParam $Identifier -SecretParam $Secret -CredentialsJsonParam $CredentialsJson
    $accessKey = Resolve-WhmcsAccessKey -AccessKeyParam $AccessKey

    $apiAction = switch ($Action) {
        'accept' { 'AcceptOrder' }
        'cancel' { 'CancelOrder' }
        'fraud' { 'FraudOrder' }
        'release' { 'PendingOrder' }
    }

    $body = @{
        identifier   = $creds.Identifier
        secret       = $creds.Secret
        action       = $apiAction
        responsetype = 'json'
        orderid      = $OrderId
    }
    if (-not [string]::IsNullOrWhiteSpace($accessKey)) { $body.accesskey = $accessKey }

    switch ($Action) {
        'accept' {
            if ($AutoSetup) { $body.autosetup = $true }
            $body.sendemail = [bool]$SendEmail
        }
        'cancel' {
            if ($Reason) { $body.cancelreason = $Reason }
            $body.sendemail = [bool]$SendEmail
        }
        'fraud' {
            if ($Reason) { $body.cancelreason = $Reason }
        }
    }

    if ($DryRun) {
        $preview = $body.Clone()
        foreach ($k in @('identifier', 'secret', 'accesskey')) { if ($preview.ContainsKey($k)) { $preview[$k] = '***' } }
        [pscustomobject]@{ action = $apiAction; dryRun = $true; orderid = $OrderId; requested = $Action; releaseFirst = [bool]$ReleaseFirst; request = $preview } | ConvertTo-Json -Depth 8
        exit 0
    }

    # Safety: read current status and refuse no-op / illegal transitions.
    $auth = New-WhmcsAuthBody -Creds $creds -AccessKey $accessKey
    $current = Get-WhmcsOrderStatus -ApiUrl $api -Auth $auth -OrderId $OrderId
    if ($null -eq $current) {
        throw "Order $OrderId not found via GetOrders; refusing to $Action."
    }
    if ($OnlyIfStatus -and $current -ne $OnlyIfStatus) {
        [pscustomobject]@{ action = $apiAction; dryRun = $false; orderid = $OrderId; requested = $Action; skipped = "not-$($OnlyIfStatus.ToLowerInvariant())-is-$($current.ToLowerInvariant())" } | ConvertTo-Json -Depth 6
        exit 0
    }
    # WHMCS CancelOrder answers "Order ID not found or Status not Pending" for a Fraud
    # order (run 47536376312, order 885, 2026-12-05), so say what to do instead of
    # passing that through: release the hold first, then cancel.
    $released = $false
    if ($Action -eq 'cancel' -and $current -eq 'Fraud') {
        if (-not $ReleaseFirst) {
            throw "Order $OrderId is in Fraud, and WHMCS only cancels a Pending order. Run 211 with action 'release' first, then 'cancel', or run 'cancel' with release_first."
        }
        # Release the hold, then re-read: cancel only an order that now reads Pending.
        $releaseBody = $auth.Clone()
        $releaseBody.action = 'PendingOrder'
        $releaseBody.orderid = $OrderId
        [void](Invoke-WhmcsApi -ApiUrl $api -Body $releaseBody)
        $released = $true
        $afterRelease = Get-WhmcsOrderStatus -ApiUrl $api -Auth $auth -OrderId $OrderId
        if ($afterRelease -ne 'Pending') {
            throw "Released the Fraud hold on order $OrderId but it now reads '$afterRelease', not Pending; not cancelling. Check the order before running again."
        }
        $current = $afterRelease
    }
    $blocked = $false
    switch ($Action) {
        'accept' { if ($current -ne 'Pending') { $blocked = $true } }
        'cancel' { if ($current -eq 'Cancelled') { $blocked = $true } }
        'fraud' { if ($current -eq 'Fraud') { $blocked = $true } }
        'release' { if ($current -ne 'Fraud') { $blocked = $true } }
    }
    if ($blocked) {
        [pscustomobject]@{ action = $apiAction; dryRun = $false; orderid = $OrderId; requested = $Action; skipped = "already-$($current.ToLowerInvariant())" } | ConvertTo-Json -Depth 6
        exit 0
    }

    [void](Invoke-WhmcsApi -ApiUrl $api -Body $body)
    $result = [ordered]@{ action = $apiAction; dryRun = $false; orderid = $OrderId; requested = $Action; previousStatus = $current }
    if ($released) { $result.previousStatus = 'Fraud'; $result.releasedFirst = $true }
    [pscustomobject]$result | ConvertTo-Json -Depth 6
    exit 0
}
catch {
    Write-Error $_
    exit 1
}
