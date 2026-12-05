<#
.SYNOPSIS
    Append one FFC status line for an order to the client's Admin Notes and to
    the notes of each service the order created. Never changes order status.

.DESCRIPTION
    Used by workflow 240. The line text comes from scripts/whmcs_status_note_plan.py,
    which builds it from a fixed phrase per reason code.

    WHMCS has no API to write order notes (there is no UpdateOrder), and the
    order's "Notes / Additional Information" holds the applicant's own checkout
    text, so the reason goes on the client (UpdateClient `notes`, read back with
    GetClientsDetails) and on the service (UpdateClientProduct `notes`).

    UpdateClient replaces the whole notes box, so the script reads the current
    notes and appends; it never removes text. A note whose -DedupKey is already
    present is skipped, so a re-run adds nothing twice.

    PRIVACY: the existing notes are never printed. Output is one JSON object:
    { orderid, dryRun, client = appended|already-present|no-client,
      services = [ { result } ] }.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [int]$OrderId,

    [Parameter(Mandatory = $true)]
    [string]$Line,

    # Text that identifies this decision inside the notes (order + phrase + code).
    [Parameter(Mandatory = $true)]
    [string]$DedupKey,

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
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot 'whmcs-api-common.ps1')

function Join-StatusNote([string]$Existing, [string]$NewLine) {
    if ([string]::IsNullOrWhiteSpace($Existing)) { return $NewLine }
    return ($Existing.TrimEnd() + "`n" + $NewLine)
}

try {
    if (-not $Line.Contains($DedupKey)) { throw 'DedupKey must be part of Line.' }
    if ($Line -notmatch '^\[FFC status \d{4}-\d{2}-\d{2}\] Order \d+: ') { throw 'Line is not an FFC status line.' }

    if ($DryRun) {
        [pscustomobject]@{ orderid = $OrderId; dryRun = $true; line = $Line } | ConvertTo-Json -Depth 4
        exit 0
    }

    $api = Resolve-WhmcsApiUrl -ApiUrlParam $ApiUrl
    $creds = Resolve-WhmcsCredentials -IdentifierParam $Identifier -SecretParam $Secret -CredentialsJsonParam $CredentialsJson
    $auth = New-WhmcsAuthBody -Creds $creds -AccessKey (Resolve-WhmcsAccessKey -AccessKeyParam $AccessKey)

    $q = $auth.Clone(); $q.action = 'GetOrders'; $q.id = $OrderId
    $resp = Invoke-WhmcsApi -ApiUrl $api -Body $q
    $order = $null
    foreach ($o in (Get-WhmcsNodeList -Node $resp.orders -ChildName 'order')) {
        if ([string]$o.id -eq [string]$OrderId) { $order = $o }
    }
    if ($null -eq $order) { throw "Order $OrderId not found via GetOrders." }

    $clientResult = 'no-client'
    $userId = [string]$order.userid
    if ($userId -match '^[1-9][0-9]*$') {
        $c = $auth.Clone(); $c.action = 'GetClientsDetails'; $c.clientid = $userId
        $cd = Invoke-WhmcsApi -ApiUrl $api -Body $c
        # Fail closed: UpdateClient replaces the whole notes box, so an unread box
        # would be overwritten with only the new line. Refuse unless the read
        # returned this client and its notes field.
        if (-not $cd.client -or (([string]$cd.client.id -ne $userId) -and ([string]$cd.client.userid -ne $userId)) -or -not $cd.client.PSObject.Properties['notes']) {
            throw "GetClientsDetails did not return client $userId with a notes field; refusing to write so existing notes are not lost."
        }
        $existing = [string]$cd.client.notes
        if ($existing.Contains($DedupKey)) {
            $clientResult = 'already-present'
        }
        else {
            $u = $auth.Clone(); $u.action = 'UpdateClient'; $u.clientid = $userId
            # Only notes is sent; skip required-field checks so a client with junk
            # profile data (FRAUD-JUNK-DATA) can still get its note.
            $u.skipvalidation = $true
            $u.notes = Join-StatusNote $existing $Line
            [void](Invoke-WhmcsApi -ApiUrl $api -Body $u)
            $clientResult = 'appended'
        }
    }

    $services = [System.Collections.Generic.List[object]]::new()
    foreach ($li in (Get-WhmcsNodeList -Node $order.lineitems -ChildName 'lineitem')) {
        if ([string]$li.type -ne 'product') { continue }
        $sid = [string]$li.relid
        if ($sid -notmatch '^[1-9][0-9]*$') { continue }
        $g = $auth.Clone(); $g.action = 'GetClientsProducts'; $g.serviceid = $sid
        $gp = Invoke-WhmcsApi -ApiUrl $api -Body $g
        $svc = @(Get-WhmcsNodeList -Node $gp.products -ChildName 'product') | Select-Object -First 1
        if ($null -eq $svc) { $services.Add([pscustomobject]@{ result = 'service-not-found' }); continue }
        # Fail closed, as for the client: the record must be this service and carry notes.
        if ([string]$svc.id -ne $sid -or -not $svc.PSObject.Properties['notes']) {
            throw "GetClientsProducts did not return service $sid with a notes field; refusing to write."
        }
        $sNotes = [string]$svc.notes
        if ($sNotes.Contains($DedupKey)) { $services.Add([pscustomobject]@{ result = 'already-present' }); continue }
        $s = $auth.Clone(); $s.action = 'UpdateClientProduct'; $s.serviceid = $sid
        $s.notes = Join-StatusNote $sNotes $Line
        [void](Invoke-WhmcsApi -ApiUrl $api -Body $s)
        $services.Add([pscustomobject]@{ result = 'appended' })
    }

    [pscustomobject]@{ orderid = $OrderId; dryRun = $false; client = $clientResult; services = @($services) } | ConvertTo-Json -Depth 5 -Compress
    exit 0
}
catch {
    Write-Error $_
    exit 1
}
