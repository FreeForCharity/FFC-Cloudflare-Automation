<#
.SYNOPSIS
    Per-client "last contact" facts from WHMCS, encrypted for one recipient.

.DESCRIPTION
    Read-only (Get* actions only). For every WHMCS client it records when the
    charity last reached FFC through WHMCS, and when FFC last reached them:

      1. GetClients (all pages)        -> id, name, company, email, status, created
      2. GetClientsDetails per client  -> last client-area login (DATE ONLY; the
                                          IP and host WHMCS appends are dropped)
      3. GetOrders (all pages)         -> newest order date per client
      4. GetTickets (all pages)        -> every ticket, then GetTicket per ticket
                                          for the dated messages in its thread

    A ticket message with an empty `admin` field was written by the client,
    EXCEPT the opening message of a ticket FFC itself opened through the API
    (205/236/238 call OpenTicket without the admin flag, so WHMCS records the
    client as the author). Those openers are recognised by FFC's own wording
    (Test-FfcAuthoredOpener) and counted as FFC contact, not charity contact.

    Message TEXT never leaves this script: only dates, ticket numbers and
    subjects are kept, and the whole result is encrypted exactly like 235's
    ticket threads (same envelope, same key pair, same decrypt script):
        python3 scripts/whmcs-ticket-thread-decrypt.py decrypt-log --key k.pem job.log
    The repo is public, so the log carries only counts and the ciphertext.

    Pure functions sit above the dot-source guard and are unit-tested in
    scripts/tests/whmcs-client-last-contact.Tests.ps1.
#>
[CmdletBinding()]
param(
    [Parameter()][string]$ApiUrl,
    [Parameter()][string]$Identifier,
    [Parameter()][string]$Secret,
    [Parameter()][string]$CredentialsJson,
    [Parameter()][string]$AccessKey,
    # `v2.<RSA SPKI>.<ML-KEM-768 SPKI>` from whmcs-ticket-thread-decrypt.py keygen.
    [Parameter()][string]$RecipientPublicKey,
    [Parameter()][string]$OutputFile = 'whmcs-client-last-contact.enc.json',
    [Parameter()][ValidateRange(1, 10000)][int]$MaxTickets = 5000,
    # Skip GetClientsDetails (one call per client) when only tickets are wanted.
    [Parameter()][switch]$SkipLogins
)

$ErrorActionPreference = 'Stop'

# The 235 script supplies the envelope crypto (Import-RecipientKeyBundle,
# Protect-ThreadPayload, Format-EnvelopeLogBlock) and whmcs-api-common.ps1.
# Dot-sourcing it runs only its functions (it returns at its own guard).
# Dot-sourcing also runs that script's param() block in THIS scope, which
# would reset same-named variables ($ApiUrl, $RecipientPublicKey, $OutputFile,
# $MaxTickets...) to its defaults. So keep our bound values and put them back.
$lcBound = @{}
foreach ($n in 'ApiUrl', 'Identifier', 'Secret', 'CredentialsJson', 'AccessKey', 'RecipientPublicKey', 'OutputFile', 'MaxTickets') {
    $lcBound[$n] = Get-Variable -Name $n -ValueOnly
}
. (Join-Path $PSScriptRoot 'whmcs-ticket-thread-read.ps1')
# Remove first: a re-declared parameter keeps that script's validation
# attributes (its MaxTickets is ValidateRange 1-300), so a plain Set would fail.
foreach ($n in $lcBound.Keys) {
    Remove-Variable -Name $n -Force -ErrorAction SilentlyContinue
    Set-Variable -Name $n -Value $lcBound[$n]
}

function Get-LcProp {
    param($Node, [string]$Name)
    if ($null -eq $Node) { return $null }
    $p = $Node.PSObject.Properties[$Name]
    if ($null -eq $p) { return $null }
    return $p.Value
}

function ConvertFrom-WhmcsLastLogin {
    <#
    .SYNOPSIS
        GetClientsDetails `lastlogin` -> the date part only, or '' when none.
        WHMCS returns e.g. "Date: 01/12/2026 10:22<br>IP Address: 1.2.3.4<br>Host: x".
        The IP and host are personal data and are dropped here, before anything
        is stored. The date keeps WHMCS's own format (its system date setting).
    #>
    [OutputType([string])]
    param([AllowNull()][AllowEmptyString()][string]$Text)
    if ([string]::IsNullOrWhiteSpace($Text)) { return '' }
    $first = ($Text -split '(?i)<br\s*/?>|\r?\n')[0]
    if ($first -match '(?i)no login') { return '' }
    $first = $first -replace '(?i)^\s*date\s*:\s*', ''
    # Keep only date/time characters, so nothing else can ride along.
    if ($first -notmatch '^[0-9/\-\.: ]{6,20}$') { return '' }
    return $first.Trim()
}

function Test-FfcAuthoredOpener {
    <#
    .SYNOPSIS
        True when a ticket's opening message is FFC's own notice (opened via
        the API, so WHMCS shows the client as its author). Matches FFC's
        standing wording: Clarke's text number, the hub link FFC's templates
        send, the "[Application]" subject prefix, or FFC's sign-off.
    #>
    [OutputType([bool])]
    param([AllowNull()][string]$Subject, [AllowNull()][string]$Message)
    $s = [string]$Subject
    $m = [string]$Message
    if ($s -match '^\s*\[(Application|Action needed|Notice|FFC)\]') { return $true }
    if ($s -match '(?i)^\s*re: your ticket #') { return $true }
    if ($m -match '520[-. ]?222[-. ]?8104') { return $true }
    if ($m -match '(?i)freeforcharity\.org/hub') { return $true }
    if ($m -match '(?i)(the )?free for charity team') { return $true }
    return $false
}

function ConvertTo-WhmcsSortableDate {
    # WHMCS API dates are "yyyy-MM-dd HH:mm:ss" (system time zone). Anything
    # else (blank, 0000-00-00) sorts as '' so it never wins a "newest" pick.
    param([AllowNull()][string]$Text)
    $t = [string]$Text
    if ($t -match '^(\d{4}-\d{2}-\d{2})([ T]\d{2}:\d{2}(:\d{2})?)?') {
        if ($Matches[1] -eq '0000-00-00') { return '' }
        return $Matches[0].Replace('T', ' ')
    }
    return ''
}

function Get-TicketContactEvents {
    <#
    .SYNOPSIS
        One GetTicket payload -> dated contact events, no message text:
        @{ date; who ('charity'|'ffc'); kind ('opened'|'reply'); tid; subject; ticketid; userid; email }
    #>
    [OutputType([object[]])]
    param([Parameter(Mandatory = $true)]$Ticket)
    $tid = [string](Get-LcProp $Ticket 'tid')
    $subject = [string](Get-LcProp $Ticket 'subject')
    $userid = [string](Get-LcProp $Ticket 'userid')
    $email = ([string](Get-LcProp $Ticket 'email')).Trim().ToLowerInvariant()
    $ticketId = [string](Get-LcProp $Ticket 'ticketid')
    $replies = @(Get-WhmcsNodeList -Node (Get-LcProp $Ticket 'replies') -ChildName 'reply')
    $events = [System.Collections.Generic.List[object]]::new()
    for ($i = 0; $i -lt $replies.Count; $i++) {
        $r = $replies[$i]
        $date = ConvertTo-WhmcsSortableDate ([string](Get-LcProp $r 'date'))
        if ($date -eq '') { continue }
        $admin = [string](Get-LcProp $r 'admin')
        $kind = if ($i -eq 0) { 'opened' } else { 'reply' }
        $who = 'charity'
        if (-not [string]::IsNullOrWhiteSpace($admin)) { $who = 'ffc' }
        elseif ($i -eq 0 -and (Test-FfcAuthoredOpener -Subject $subject -Message ([string](Get-LcProp $r 'message')))) { $who = 'ffc' }
        $events.Add([pscustomobject]@{
                date = $date; who = $who; kind = $kind; tid = $tid; subject = $subject
                ticketid = $ticketId; userid = $userid; email = $email
            })
    }
    return , $events.ToArray()
}

function Select-NewestEvent {
    param([object[]]$Events, [string]$Who)
    $pick = @($Events | Where-Object { $_.who -eq $Who } | Sort-Object -Property date -Descending | Select-Object -First 1)
    if ($pick.Count -eq 0) { return $null }
    $e = $pick[0]
    return [pscustomobject]@{ date = $e.date; kind = $e.kind; tid = $e.tid; subject = $e.subject }
}

function New-LastContactSummary {
    <#
    .SYNOPSIS
        Clients + orders + ticket events -> one record per client (and one per
        guest email that has tickets but no client account).
    #>
    param(
        [object[]]$Clients,
        [hashtable]$LastLoginById,
        [object[]]$Orders,
        [object[]]$Events
    )
    $ordersById = @{}
    foreach ($o in @($Orders)) {
        $uid = [string](Get-LcProp $o 'userid')
        $d = ConvertTo-WhmcsSortableDate ([string](Get-LcProp $o 'date'))
        if ([string]::IsNullOrWhiteSpace($uid) -or $d -eq '') { continue }
        if (-not $ordersById.ContainsKey($uid)) { $ordersById[$uid] = [System.Collections.Generic.List[object]]::new() }
        $ordersById[$uid].Add([pscustomobject]@{ date = $d; id = [string](Get-LcProp $o 'id'); status = [string](Get-LcProp $o 'status') })
    }
    $eventsByUser = @{}
    $eventsByGuest = @{}
    foreach ($e in @($Events)) {
        if (-not [string]::IsNullOrWhiteSpace($e.userid) -and $e.userid -ne '0') {
            if (-not $eventsByUser.ContainsKey($e.userid)) { $eventsByUser[$e.userid] = [System.Collections.Generic.List[object]]::new() }
            $eventsByUser[$e.userid].Add($e)
        }
        elseif (-not [string]::IsNullOrWhiteSpace($e.email)) {
            if (-not $eventsByGuest.ContainsKey($e.email)) { $eventsByGuest[$e.email] = [System.Collections.Generic.List[object]]::new() }
            $eventsByGuest[$e.email].Add($e)
        }
    }
    $rows = [System.Collections.Generic.List[object]]::new()
    foreach ($c in @($Clients)) {
        $id = [string](Get-LcProp $c 'id')
        $ev = if ($eventsByUser.ContainsKey($id)) { $eventsByUser[$id].ToArray() } else { @() }
        $ord = if ($ordersById.ContainsKey($id)) { @($ordersById[$id].ToArray() | Sort-Object -Property date -Descending) } else { @() }
        $rows.Add([pscustomobject]@{
                client_id            = $id
                status               = [string](Get-LcProp $c 'status')
                name                 = ("$([string](Get-LcProp $c 'firstname')) $([string](Get-LcProp $c 'lastname'))").Trim()
                company              = [string](Get-LcProp $c 'companyname')
                email                = ([string](Get-LcProp $c 'email')).Trim().ToLowerInvariant()
                created              = ConvertTo-WhmcsSortableDate ([string](Get-LcProp $c 'datecreated'))
                last_login           = if ($LastLoginById -and $LastLoginById.ContainsKey($id)) { [string]$LastLoginById[$id] } else { '' }
                last_order           = if ($ord.Count) { $ord[0] } else { $null }
                order_count          = $ord.Count
                ticket_count         = @($ev | Select-Object -ExpandProperty tid -Unique).Count
                last_charity_message = Select-NewestEvent -Events $ev -Who 'charity'
                last_ffc_message     = Select-NewestEvent -Events $ev -Who 'ffc'
            })
    }
    $guests = [System.Collections.Generic.List[object]]::new()
    foreach ($k in @($eventsByGuest.Keys | Sort-Object)) {
        $ev = $eventsByGuest[$k].ToArray()
        $guests.Add([pscustomobject]@{
                email                = $k
                ticket_count         = @($ev | Select-Object -ExpandProperty tid -Unique).Count
                last_charity_message = Select-NewestEvent -Events $ev -Who 'charity'
                last_ffc_message     = Select-NewestEvent -Events $ev -Who 'ffc'
            })
    }
    return [pscustomobject]@{ clients = $rows.ToArray(); guests = $guests.ToArray() }
}

function Get-LcSafeError {
    # First line only, and nothing after a response excerpt, so no record
    # content reaches the public log.
    param([string]$Message)
    $line = ([string]$Message -split "`r?`n")[0]
    $cut = $line.IndexOf('Response:')
    if ($cut -ge 0) { $line = $line.Substring(0, $cut) }
    if ($line.Length -gt 200) { $line = $line.Substring(0, 200) }
    return $line.Trim()
}

if ($MyInvocation.InvocationName -eq '.') { return }

# ==========================================================================
# Runner (live, READ-ONLY): GetClients, GetClientsDetails, GetOrders,
# GetTickets, GetTicket.
# ==========================================================================
try {
    $recipient = Import-RecipientKeyBundle -Text $RecipientPublicKey
    $api = Resolve-WhmcsApiUrl -ApiUrlParam $ApiUrl
    $creds = Resolve-WhmcsCredentials -IdentifierParam $Identifier -SecretParam $Secret -CredentialsJsonParam $CredentialsJson
    $auth = New-WhmcsAuthBody -Creds $creds -AccessKey (Resolve-WhmcsAccessKey -AccessKeyParam $AccessKey)

    function Read-AllPages([string]$Action, [string]$ListProp, [string]$ItemProp, [hashtable]$Extra) {
        $body = $auth.Clone(); $body.action = $Action
        if ($Extra) { foreach ($k in $Extra.Keys) { $body[$k] = $Extra[$k] } }
        $all = [System.Collections.Generic.List[object]]::new(); $skipped = 0; $start = 0
        while ($true) {
            $page = Invoke-WhmcsPagedFetch -ApiUrl $api -Body $body -Start $start -Num 250 -ListProperty $ListProp -ItemProperty $ItemProp
            foreach ($i in @($page.Items)) { $all.Add($i) }
            $skipped += @($page.SkippedIndexes).Count
            $start += 250
            if ($start -ge $page.Total -or (@($page.Items).Count + @($page.SkippedIndexes).Count) -eq 0) { break }
        }
        return [pscustomobject]@{ Items = $all.ToArray(); Skipped = $skipped }
    }

    $clients = Read-AllPages 'GetClients' 'clients' 'client' $null
    Write-Host "Clients read: $(@($clients.Items).Count) (unreadable rows skipped: $($clients.Skipped))."

    $logins = @{}
    if (-not $SkipLogins) {
        $loginFail = 0
        foreach ($c in @($clients.Items)) {
            $cid = [string](Get-LcProp $c 'id')
            try {
                $b = $auth.Clone(); $b.action = 'GetClientsDetails'; $b.clientid = $cid; $b.stats = $false
                $d = Invoke-WhmcsApi -ApiUrl $api -Body $b
                $raw = Get-LcProp $d 'lastlogin'
                if ($null -eq $raw) { $raw = Get-LcProp (Get-LcProp $d 'client') 'lastlogin' }
                $logins[$cid] = ConvertFrom-WhmcsLastLogin ([string]$raw)
            }
            catch { $loginFail++ }
        }
        Write-Host "Last-login reads: $($logins.Count) ok, $loginFail failed."
    }

    $orders = Read-AllPages 'GetOrders' 'orders' 'order' $null
    Write-Host "Orders read: $(@($orders.Items).Count) (skipped: $($orders.Skipped))."

    $tickets = Read-AllPages 'GetTickets' 'tickets' 'ticket' @{ ignore_dept_assignments = $true }
    $ticketList = @($tickets.Items | Select-Object -First $MaxTickets)
    Write-Host "Tickets listed: $(@($tickets.Items).Count); reading $($ticketList.Count) thread(s)."

    $events = [System.Collections.Generic.List[object]]::new(); $threadFail = 0
    foreach ($t in $ticketList) {
        $tidInternal = [string](Get-LcProp $t 'id')
        try {
            $b = $auth.Clone(); $b.action = 'GetTicket'; $b.ticketid = $tidInternal; $b.repliessort = 'ASC'
            $full = Invoke-WhmcsApi -ApiUrl $api -Body $b
            foreach ($e in (Get-TicketContactEvents -Ticket $full)) { $events.Add($e) }
        }
        catch { $threadFail++ }
    }
    Write-Host "Ticket messages dated: $($events.Count); thread reads failed: $threadFail."

    $summary = New-LastContactSummary -Clients @($clients.Items) -LastLoginById $logins -Orders @($orders.Items) -Events $events.ToArray()
    $doc = [pscustomobject]@{
        format       = 'ffc-whmcs-client-last-contact-v1'
        generated_at = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
        note         = 'WHMCS dates are in the WHMCS system time zone. last_login keeps WHMCS''s display date format. who=ffc on an opened message means FFC opened the ticket through the API.'
        counts       = [pscustomobject]@{
            clients = @($clients.Items).Count; orders = @($orders.Items).Count; tickets = $ticketList.Count
            tickets_listed = @($tickets.Items).Count; thread_failures = $threadFail; messages = $events.Count
        }
        clients      = $summary.clients
        guests       = $summary.guests
    }

    $plain = [System.Text.Encoding]::UTF8.GetBytes(($doc | ConvertTo-Json -Depth 6))
    $envelope = Protect-ThreadPayload -Plain $plain -Recipient $recipient
    [Array]::Clear($plain, 0, $plain.Length)
    $dir = Split-Path -Parent $OutputFile
    if (-not [string]::IsNullOrWhiteSpace($dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    $envelope | ConvertTo-Json -Depth 3 | Out-File -FilePath $OutputFile -Encoding utf8

    $line = "Encrypted last-contact facts for $(@($summary.clients).Count) client(s) and $(@($summary.guests).Count) guest email(s) to key $($envelope.key_fingerprint)."
    Write-Host $line
    foreach ($envLine in (Format-EnvelopeLogBlock -Envelope $envelope)) { Write-Host $envLine }
    if (-not [string]::IsNullOrWhiteSpace($env:GITHUB_STEP_SUMMARY)) {
        @('## WHMCS client last contact (encrypted)', '', $line, '',
            'Decrypt from the job log: `python3 scripts/whmcs-ticket-thread-decrypt.py decrypt-log --key <private.pem> <job.log>`') |
            Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
    }
    exit 0
}
catch {
    Write-Output "::error::Client last-contact read failed: $(Get-LcSafeError -Message $_.Exception.Message)"
    exit 1
}
