<#
.SYNOPSIS
    Reply to a WHMCS ticket (AddTicketReply) or add an internal staff note
    (AddTicketNote). Used to log break/fix actions on a charity's site.

.DESCRIPTION
    With -Status, also leaves the ticket in that status; with -Status and no
    -Message, only the status changes (UpdateTicket).

    Default: adds a client-visible reply (AddTicketReply) attributed to an admin
    (-AdminUsername) or client (-ClientId). With -InternalNote, adds a staff-only
    note (AddTicketNote) - ideal for recording break/fix remediation steps.

    Emits JSON on stdout: { action, dryRun, ticketid }. -DryRun previews without
    writing (secrets redacted).

    The ticket is named either by its internal id (-TicketId) or by the
    customer-facing number shown in emails and the client area (-TicketNumber,
    e.g. 752689 or #752689). A number is resolved with GetTicket `ticketnum`
    (the same lookup workflow 235 uses), so no 208 export is needed. An unknown
    number throws rather than replying to nothing. The lookup also runs on a
    dry run, so a preview proves the number resolves.
#>
[CmdletBinding()]
param(
    [Parameter()]
    [int]$TicketId,

    # Customer-facing ticket number (tid), with or without a leading '#'.
    [Parameter()]
    [string]$TicketNumber,

    # Reply text. May be empty only together with -Status, which then changes
    # the ticket's status alone (UpdateTicket) without posting a reply.
    [Parameter()]
    [string]$Message,

    # Status to leave the ticket in (Open, Answered, Customer-Reply, On Hold,
    # In Progress, Closed). With a reply it is sent as AddTicketReply's
    # `status`; without one it is set with UpdateTicket. Used by workflow 246.
    [Parameter()]
    [ValidateSet('', 'Open', 'Answered', 'Customer-Reply', 'On Hold', 'In Progress', 'Closed')]
    [string]$Status = '',

    # Add a staff-only internal note instead of a client-visible reply.
    [Parameter()]
    [switch]$InternalNote,

    # Attribution for a client-visible reply (one of these for AddTicketReply).
    [Parameter()]
    [string]$AdminUsername,

    [Parameter()]
    [int]$ClientId,

    [Parameter()]
    [switch]$Markdown,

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

try {
    $api = Resolve-WhmcsApiUrl -ApiUrlParam $ApiUrl
    $creds = Resolve-WhmcsCredentials -IdentifierParam $Identifier -SecretParam $Secret -CredentialsJsonParam $CredentialsJson
    $accessKey = Resolve-WhmcsAccessKey -AccessKeyParam $AccessKey

    $hasNumber = -not [string]::IsNullOrWhiteSpace($TicketNumber)
    if ($hasNumber -and $TicketId -gt 0) { throw 'Give -TicketId or -TicketNumber, not both.' }
    if ($hasNumber) {
        $num = $TicketNumber.Trim().TrimStart('#').Trim()
        if ($num -notmatch '^[0-9A-Za-z-]{1,32}$') { throw 'Ticket number must be letters, digits or dashes (an optional leading # is allowed).' }
        $lookup = @{
            identifier   = $creds.Identifier
            secret       = $creds.Secret
            action       = 'GetTicket'
            responsetype = 'json'
            ticketnum    = $num
        }
        if (-not [string]::IsNullOrWhiteSpace($accessKey)) { $lookup.accesskey = $accessKey }
        $found = Invoke-WhmcsApi -ApiUrl $api -Body $lookup
        $resolved = 0
        if (-not [int]::TryParse([string]$found.ticketid, [ref]$resolved) -or $resolved -lt 1) {
            throw "Ticket number #$num did not resolve to a ticket."
        }
        $TicketId = $resolved
    }
    if ($TicketId -lt 1) { throw 'Name the ticket with -TicketId (internal id) or -TicketNumber (customer-facing number).' }

    $hasMessage = -not [string]::IsNullOrWhiteSpace($Message)
    if (-not $hasMessage -and [string]::IsNullOrEmpty($Status)) { throw 'Give -Message, -Status, or both.' }
    if (-not $hasMessage -and $InternalNote) { throw '-InternalNote needs -Message.' }
    if ($InternalNote -and $Status) { throw '-Status cannot be combined with -InternalNote.' }

    $action = if ($InternalNote) { 'AddTicketNote' } elseif ($hasMessage) { 'AddTicketReply' } else { 'UpdateTicket' }

    $body = @{
        identifier   = $creds.Identifier
        secret       = $creds.Secret
        action       = $action
        responsetype = 'json'
        ticketid     = $TicketId
    }
    if ($hasMessage) { $body.message = $Message }
    if ($Status) { $body.status = $Status }
    if (-not [string]::IsNullOrWhiteSpace($accessKey)) { $body.accesskey = $accessKey }
    if ($Markdown -and $hasMessage) { $body.markdown = $true }

    if ($action -eq 'AddTicketReply') {
        if ($AdminUsername) { $body.adminusername = $AdminUsername }
        elseif ($PSBoundParameters.ContainsKey('ClientId') -and $ClientId -gt 0) { $body.clientid = $ClientId }
        else { throw 'AddTicketReply needs attribution: provide -AdminUsername or -ClientId (or use -InternalNote).' }
    }

    if ($DryRun) {
        $preview = $body.Clone()
        foreach ($k in @('identifier', 'secret', 'accesskey')) { if ($preview.ContainsKey($k)) { $preview[$k] = '***' } }
        [pscustomobject]@{ action = $action; dryRun = $true; ticketid = $TicketId; status = $Status; request = $preview } | ConvertTo-Json -Depth 8
        exit 0
    }

    [void](Invoke-WhmcsApi -ApiUrl $api -Body $body)
    [pscustomobject]@{ action = $action; dryRun = $false; ticketid = $TicketId; status = $Status } | ConvertTo-Json -Depth 6
    exit 0
}
catch {
    Write-Error $_
    exit 1
}
