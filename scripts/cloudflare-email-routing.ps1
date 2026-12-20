<#
.SYNOPSIS
    Set up Cloudflare Email Routing for a charity domain: enable it, add the
    destination address, and create forwarding rules (named aliases and/or a
    catch-all).

.DESCRIPTION
    WRITE operation (unless -DryRun). Used by workflow 127. Idempotent: every
    run reads the zone's current Email Routing state first, builds a plan of
    only the changes still needed, and applies that plan. Re-running a
    finished setup is a no-op.

    Steps, in order, each skipped when already in place:

      1. Enable Email Routing on the zone
           POST /zones/{zone_id}/email/routing/dns          (Zone Settings: Edit)
         Cloudflare adds its own MX, SPF and DKIM records when this runs.
      2. Add the destination address to the zone's ACCOUNT
           POST /accounts/{account_id}/email/routing/addresses
                                                       (Email Routing Addresses: Edit)
         Cloudflare emails the address a verification link. Rules that
         forward to it stay inactive until the recipient clicks it.
      3. One literal rule per alias (info@, contact@ ...)
           POST/PUT /zones/{zone_id}/email/routing/rules     (Email Routing Rules: Edit)
      4. The catch-all rule (every other address on the domain)
           PUT /zones/{zone_id}/email/routing/rules/catch_all (Email Routing Rules: Edit)

    What it refuses to do (a "blocker" fails the run before anything is
    written):

      - Touch a zone that is not 'active' (nameservers not on Cloudflare yet).
      - Enable routing, or add rules beside it, while the zone's MX records
        point somewhere other than Cloudflare (Microsoft 365, a cPanel host,
        Google Workspace ...). Remove those MX records first (workflow 105)
        once the mailbox is no longer needed.
      - Re-point an alias rule or a catch-all set to send mail elsewhere
        (forward or Worker, enabled or not) unless -ReplaceExisting is given.
      - Change an alias that has more than one rule.
      - Forward to an address on the domain itself (a loop).

    A read that Cloudflare refuses with HTTP 403 is reported with the API
    token permission it needs, so a token without Email Routing rights is
    named precisely instead of failing as a generic authentication error.

    PRIVACY: the repository is public and so are its Actions logs. The
    destination address is a charity's own inbox, so every human-readable
    line and the JSON verdict show it redacted (j***@gmail.com).

    Human-readable lines go to stderr so stdout stays strictly the final JSON
    verdict object -- same contract as cloudflare-cache-purge.ps1.

.PARAMETER Domain
    The zone apex, e.g. armstrongacesbaseball.org. Resolved through
    Resolve-CfZone (FFC token, then CM token).

.PARAMETER DestinationEmail
    The verified inbox mail is forwarded to, e.g. the charity's Gmail.

.PARAMETER Aliases
    Optional local parts to forward, as one comma/space/newline separated
    string (e.g. "info,contact,board"). Each becomes <alias>@<Domain>.

.PARAMETER NoCatchAll
    Do not touch the catch-all rule. By default the catch-all forwards every
    address that no alias rule matches to DestinationEmail.

.PARAMETER ReplaceExisting
    Allow re-pointing an alias rule or catch-all that currently forwards to a
    different address. Off by default so a run never silently takes mail
    away from someone.

.PARAMETER DryRun
    Read the current state and print the plan. Nothing is changed.

.OUTPUTS
    A single JSON verdict object on stdout.

.EXAMPLE
    pwsh -File scripts/cloudflare-email-routing.ps1 -Domain example.org `
        -DestinationEmail club@gmail.com -DryRun

.EXAMPLE
    pwsh -File scripts/cloudflare-email-routing.ps1 -Domain example.org `
        -DestinationEmail club@gmail.com -Aliases 'info,contact' -NoCatchAll
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Domain,

    [Parameter(Mandatory = $true)]
    [string]$DestinationEmail,

    [Parameter()]
    [string]$Aliases,

    [Parameter()]
    [switch]$NoCatchAll,

    [Parameter()]
    [switch]$ReplaceExisting,

    [Parameter()]
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'

# Shared Cloudflare plumbing: Invoke-CfApi, Resolve-CfZone, Get-CfDnsRecords (#778).
. (Join-Path $PSScriptRoot 'cloudflare-api-common.ps1')

# Diagnostics go to stderr so stdout is strictly the final JSON object.
function Write-Diag {
    param([Parameter(Mandatory = $true)][AllowEmptyString()][string]$Message)
    [Console]::Error.WriteLine($Message)
}

function Test-DomainName {
    [OutputType([bool])]
    param([Parameter(Mandatory = $true)][AllowEmptyString()][string]$Value)
    return ($Value -match '^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,}|xn--[a-z0-9-]{1,59})$')
}

function Test-EmailAddress {
    # Deliberately plain: one @, a non-empty local part without spaces, and a
    # domain that passes Test-DomainName. Cloudflare's own limit is 90 chars.
    [OutputType([bool])]
    param([Parameter(Mandatory = $true)][AllowEmptyString()][string]$Value)
    if ($Value.Length -gt 90) { return $false }
    $parts = $Value.Split('@')
    if ($parts.Count -ne 2) { return $false }
    if ($parts[0] -notmatch '^[A-Za-z0-9!#$%&''*+/=?^_`{|}~.-]{1,64}$') { return $false }
    if ($parts[0].StartsWith('.') -or $parts[0].EndsWith('.') -or $parts[0].Contains('..')) { return $false }
    return (Test-DomainName -Value $parts[1].ToLowerInvariant())
}

function Resolve-AliasList {
    <#
        Splits the aliases input (comma, space or newline separated) into
        lower-cased, de-duplicated local parts. Accepts "info" or
        "info@<domain>" and keeps only the local part; an address on a
        DIFFERENT domain is rejected, since this zone cannot route it.
    #>
    [OutputType([string[]])]
    param(
        [Parameter()][AllowEmptyString()][string]$Value,
        [Parameter(Mandatory = $true)][string]$Domain
    )

    if ([string]::IsNullOrWhiteSpace($Value)) { return @() }
    $out = @()
    foreach ($raw in ($Value -split '[\r\n,;\s]+')) {
        $item = $raw.Trim().ToLowerInvariant()
        if (-not $item) { continue }
        if ($item.Contains('@')) {
            $at = $item.LastIndexOf('@')
            $itemDomain = $item.Substring($at + 1)
            if ($itemDomain -ne $Domain) {
                throw "Alias '$raw' is on '$itemDomain', not '$Domain'. Aliases must be addresses on the domain being set up."
            }
            $item = $item.Substring(0, $at)
        }
        if ($item -notmatch '^[a-z0-9](?:[a-z0-9._+-]{0,62}[a-z0-9])?$' -or $item.Contains('..')) {
            throw "Alias '$raw' is not a valid mailbox name (letters, digits, '.', '_', '+', '-'; must start and end with a letter or digit)."
        }
        if ($out -notcontains $item) { $out += $item }
    }
    return $out
}

function Format-RedactedEmail {
    # j***@gmail.com -- enough to tell two destinations apart in a public log,
    # not enough to harvest the address.
    [OutputType([string])]
    param([Parameter(Mandatory = $true)][AllowEmptyString()][string]$Value)
    $at = $Value.LastIndexOf('@')
    if ($at -lt 1) { return '***' }
    return $Value.Substring(0, 1) + '***' + $Value.Substring($at)
}

function Get-ForeignMxRecord {
    <#
        Returns the zone-apex MX records that do NOT belong to Cloudflare Email
        Routing. Cloudflare's own MX hosts are route1/2/3.mx.cloudflare.net;
        anything else means mail is currently delivered to another provider.
    #>
    [OutputType([object[]])]
    param(
        [Parameter()][AllowEmptyCollection()][object[]]$Records,
        [Parameter(Mandatory = $true)][string]$Domain
    )
    $foreign = @()
    foreach ($r in @($Records)) {
        if (-not $r -or $r.type -ne 'MX') { continue }
        $name = ([string]$r.name).ToLowerInvariant().TrimEnd('.')
        $target = ([string]$r.content).ToLowerInvariant().TrimEnd('.')
        if ($name -ne $Domain) { continue }
        if ($target -match '(^|\.)mx\.cloudflare\.net$') { continue }
        $foreign += $r
    }
    return $foreign
}

function Get-PermissionHint {
    <#
        Maps an Email Routing API path to the Cloudflare API token permission
        it needs, so a 403 names the exact missing permission.
    #>
    [OutputType([string])]
    param([Parameter(Mandatory = $true)][string]$Path)
    if ($Path -match '/email/routing/addresses') { return 'Account > Email Routing Addresses (Read to preview, Edit to apply)' }
    if ($Path -match '/email/routing/rules') { return 'Zone > Email Routing Rules (Read to preview, Edit to apply)' }
    if ($Path -match '/email/routing') { return 'Zone > Zone Settings (Read to preview, Edit to apply)' }
    if ($Path -match '/dns_records') { return 'Zone > DNS (Read)' }
    return 'Zone > Zone (Read)'
}

function Test-ForwardsTo {
    # True when a rule/catch-all's actions are exactly one forward to $Email.
    [OutputType([bool])]
    param(
        [Parameter()]$Actions,
        [Parameter(Mandatory = $true)][string]$Email
    )
    $list = @($Actions | Where-Object { $_ })
    if ($list.Count -ne 1) { return $false }
    if ($list[0].type -ne 'forward') { return $false }
    $values = @($list[0].value | ForEach-Object { ([string]$_).ToLowerInvariant() })
    return ($values.Count -eq 1 -and $values[0] -eq $Email.ToLowerInvariant())
}

function Find-AliasRule {
    # Every existing rule with a literal "to" matcher for $Address. Collect
    # with @(): there should be at most one, and more than one is a blocker.
    param(
        [Parameter()][AllowEmptyCollection()][object[]]$Rules,
        [Parameter(Mandatory = $true)][string]$Address
    )
    $found = @()
    foreach ($r in @($Rules)) {
        if (-not $r) { continue }
        foreach ($m in @($r.matchers)) {
            if ($m -and $m.type -eq 'literal' -and $m.field -eq 'to' -and ([string]$m.value).ToLowerInvariant() -eq $Address) {
                $found += $r
                break
            }
        }
    }
    return $found
}

function New-EmailRoutingPlan {
    <#
        Pure decision function: current state + desired setup -> ordered list
        of actions and a list of blockers. Nothing here calls Cloudflare, so
        every branch is covered by tests/cloudflare-email-routing.Tests.ps1.

        $State fields:
          ZoneStatus      [string]    'active' once the nameservers point at Cloudflare
          RoutingEnabled  [bool]
          RoutingStatus   [string]    Cloudflare's ready / unconfigured / misconfigured
          ForeignMx       [object[]]  apex MX records not on Cloudflare
          SpfRecords      [string[]]  apex TXT values starting v=spf1
          Destination     $null, or @{ id; verified }   (account address)
          Rules           [object[]]  zone routing rules (non catch-all)
          CatchAll        $null, or @{ enabled; actions }
    #>
    [OutputType([hashtable])]
    param(
        [Parameter(Mandatory = $true)]$State,
        [Parameter(Mandatory = $true)][string]$Domain,
        [Parameter(Mandatory = $true)][string]$DestinationEmail,
        [Parameter()][AllowEmptyCollection()][string[]]$Aliases = @(),
        [Parameter()][bool]$CatchAll = $true,
        [Parameter()][bool]$ReplaceExisting = $false
    )

    $actions = @()
    $blockers = @()
    $notes = @()
    $dest = $DestinationEmail.ToLowerInvariant()
    $destShown = Format-RedactedEmail -Value $dest

    if (-not $CatchAll -and @($Aliases).Count -eq 0) {
        $blockers += 'Nothing to route: catch_all is off and no aliases were given. Turn catch_all on, list aliases, or both.'
    }

    if ($dest.EndsWith("@$Domain")) {
        $blockers += "The destination $destShown is on $Domain itself. Forwarding a domain's mail to an address on the same domain loops; use the charity's external inbox (e.g. Gmail)."
    }

    # A zone whose nameservers are not on Cloudflare yet is served by the old DNS
    # host: its MX records here say nothing about where mail goes today, and
    # enabling would silently move mail on the day the nameservers switch.
    if ($State.ZoneStatus -and $State.ZoneStatus -ne 'active') {
        $blockers += "The $Domain zone is '$($State.ZoneStatus)', not 'active': its nameservers are not on Cloudflare yet, so these DNS records are not the ones the internet sees. Finish the nameserver move first, then re-run."
    }

    $foreign = @(@($State.ForeignMx) | Where-Object { $_ })
    $hosts = ($foreign | ForEach-Object { $c = ([string]$_.content).Trim().TrimEnd('.'); if ($c) { $c } else { 'a null MX record (.), which says the domain accepts no mail' } } | Sort-Object -Unique) -join ', '
    if ($State.RoutingEnabled) {
        # Routing is on but mail cannot reach it: another provider's MX sits beside
        # (or instead of) Cloudflare's, or Cloudflare reports the setup broken.
        # Adding rules would end green while no mail is ever forwarded.
        if ($foreign.Count -gt 0) {
            $blockers += "Email Routing is on, but $Domain also has MX records for another mail provider ($hosts), so mail may never reach Cloudflare. Remove those MX records first (workflow 105) once that mailbox is no longer needed, then re-run."
        }
        elseif ($State.RoutingStatus -and $State.RoutingStatus -ne 'ready') {
            $notes += "Cloudflare reports Email Routing status '$($State.RoutingStatus)' (not 'ready'). Check its DNS records in the dashboard; forwarding may not work until it is 'ready'."
        }
    }
    else {
        if ($foreign.Count -gt 0) {
            $hosts = ($foreign | ForEach-Object { $c = ([string]$_.content).Trim().TrimEnd('.'); if ($c) { $c } else { 'a null MX record (.), which says the domain accepts no mail' } } | Sort-Object -Unique) -join ', '
            $blockers += "Email Routing is off and $Domain already has MX records for another mail provider ($hosts). Enabling routing would take mail away from that provider. Remove those MX records first (workflow 105) once that mailbox is no longer needed, then re-run."
        }
        else {
            $actions += @{ type = 'enable-routing'; detail = "Enable Email Routing on $Domain (Cloudflare adds its MX, SPF and DKIM records)" }
        }
    }

    $otherSpf = @(@($State.SpfRecords) | Where-Object { $_ -and $_ -notmatch '_spf\.mx\.cloudflare\.net' })
    if ($otherSpf.Count -gt 0) {
        $notes += "$Domain has an SPF record that does not include Cloudflare ($($otherSpf -join ' | ')). Cloudflare adds its own when routing is enabled, and two SPF records break SPF. Remove or merge the old one (workflow 105) if it belongs to a retired mail host."
    }

    if (-not $State.Destination) {
        $actions += @{ type = 'add-destination'; detail = "Add destination $destShown to the account (Cloudflare emails it a verification link)" }
    }
    elseif (-not $State.Destination.verified) {
        $notes += "Destination $destShown is added but NOT verified yet. Forwarding stays inactive until the recipient clicks the link in Cloudflare's verification email."
    }

    foreach ($alias in @($Aliases)) {
        $address = "$alias@$Domain"
        $matching = @(Find-AliasRule -Rules @($State.Rules) -Address $address)
        if ($matching.Count -gt 1) {
            $blockers += "$address has $($matching.Count) routing rules; only one of them takes effect. Remove the extras in the Cloudflare dashboard, then re-run."
            continue
        }
        $existing = $null
        if ($matching.Count -eq 1) { $existing = $matching[0] }
        if (-not $existing) {
            $actions += @{ type = 'create-rule'; address = $address; detail = "Forward $address to $destShown" }
            continue
        }
        if ((Test-ForwardsTo -Actions $existing.actions -Email $dest) -and $existing.enabled) {
            $notes += "$address already forwards to $destShown."
            continue
        }
        if ((Test-ForwardsTo -Actions $existing.actions -Email $dest) -or $ReplaceExisting) {
            $actions += @{ type = 'update-rule'; address = $address; ruleId = [string]$existing.id; detail = "Re-point $address to $destShown (and enable it)" }
        }
        else {
            $blockers += "$address already has a routing rule that does not forward to $destShown. Re-run with replace_existing=true to re-point it."
        }
    }

    if ($CatchAll) {
        $ca = $State.CatchAll
        $caForwards = $ca -and (Test-ForwardsTo -Actions $ca.actions -Email $dest)
        $caNonDrop = @()
        if ($ca) { $caNonDrop = @($ca.actions | Where-Object { $_ -and $_.type -ne 'drop' }) }
        # Disabled or not, a catch-all set up to forward (or hand to a Worker)
        # somewhere else is someone's deliberate configuration: never replace it
        # silently. Only Cloudflare's default (drop) is free to overwrite.
        $caElsewhere = $ca -and -not $caForwards -and ($caNonDrop.Count -gt 0)
        if ($caForwards -and $ca.enabled) {
            $notes += "The catch-all already forwards to $destShown."
        }
        elseif ($caElsewhere -and -not $ReplaceExisting) {
            $blockers += "The catch-all is already set to send mail somewhere other than $destShown$(if (-not $ca.enabled) { ' (currently disabled)' }). Re-run with replace_existing=true to re-point it."
        }
        else {
            $actions += @{ type = 'set-catch-all'; detail = "Catch-all: forward every other address on $Domain to $destShown" }
        }
    }

    return @{ Actions = $actions; Blockers = $blockers; Notes = $notes }
}

function New-ForwardRuleBody {
    param(
        [Parameter(Mandatory = $true)][string]$Address,
        [Parameter(Mandatory = $true)][string]$Email
    )
    return @{
        name     = "Forward $Address (workflow 127)"
        enabled  = $true
        matchers = @(@{ type = 'literal'; field = 'to'; value = $Address })
        actions  = @(@{ type = 'forward'; value = @($Email) })
    }
}

function New-CatchAllBody {
    param([Parameter(Mandatory = $true)][string]$Email)
    return @{
        name     = 'Catch-all forward (workflow 127)'
        enabled  = $true
        matchers = @(@{ type = 'all' })
        actions  = @(@{ type = 'forward'; value = @($Email) })
    }
}

# The verdict is built up as the run goes, so a failure part-way still reports
# what was read and done.
$verdict = [ordered]@{
    domain      = $null
    destination = $null
    dryRun      = [bool]$DryRun
    account     = $null
    state       = $null
    plan        = @()
    blockers    = @()
    notes       = @()
    applied     = @()
    final       = $null
    success     = $false
    error       = $null
}

function Invoke-ErRead {
    # A GET whose 403 is translated into the missing token permission.
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$Token
    )
    try {
        return Invoke-CfApi -Method GET -Path $Path -Token $Token
    }
    catch {
        $msg = [string]$_
        if ($msg -match 'HTTP 403|\b403\b \(Forbidden\)' -or $msg -match '"code":\s*(10000|9109)' -or $msg -match '(?i)authentication error|unauthorized') {
            throw "Cloudflare refused GET $Path (permission). The API token needs: $(Get-PermissionHint -Path $Path). Cloudflare said: $msg"
        }
        throw
    }
}

function Get-EmailRoutingState {
    param(
        [Parameter(Mandatory = $true)][string]$ZoneId,
        [Parameter(Mandatory = $true)][string]$AccountId,
        [Parameter(Mandatory = $true)][string]$Token,
        [Parameter(Mandatory = $true)][string]$Domain,
        [Parameter(Mandatory = $true)][string]$Email,
        [Parameter()][string]$ZoneStatus
    )

    $settings = (Invoke-ErRead -Path "/zones/$ZoneId/email/routing" -Token $Token).result
    $mx = @()
    try { $mx = @(Get-CfDnsRecords -ZoneId $ZoneId -Token $Token -Type 'MX') }
    catch { throw "Could not list MX records. The API token needs: $(Get-PermissionHint -Path '/dns_records'). $_" }
    $txt = @()
    try { $txt = @(Get-CfDnsRecords -ZoneId $ZoneId -Token $Token -Type 'TXT' -Name $Domain) }
    catch { throw "Could not list TXT records. The API token needs: $(Get-PermissionHint -Path '/dns_records'). $_" }
    $spf = @($txt | ForEach-Object { ([string]$_.content).Trim('"') } | Where-Object { $_ -match '^v=spf1\b' })

    $addresses = @()
    $page = 1
    while ($true) {
        $resp = Invoke-ErRead -Path "/accounts/$AccountId/email/routing/addresses?per_page=50&page=$page" -Token $Token
        $addresses += @($resp.result)
        $total = 1
        if ($resp.result_info -and $resp.result_info.total_pages) { $total = [int]$resp.result_info.total_pages }
        if ($page -ge $total) { break }
        $page++
    }
    $destRecord = $addresses | Where-Object { $_ -and ([string]$_.email).ToLowerInvariant() -eq $Email } | Select-Object -First 1
    $destination = $null
    if ($destRecord) {
        $destination = @{ id = [string]$destRecord.id; verified = [bool]$destRecord.verified }
    }

    $rules = @()
    $page = 1
    while ($true) {
        $resp = Invoke-ErRead -Path "/zones/$ZoneId/email/routing/rules?per_page=50&page=$page" -Token $Token
        $rules += @($resp.result)
        $total = 1
        if ($resp.result_info -and $resp.result_info.total_pages) { $total = [int]$resp.result_info.total_pages }
        if ($page -ge $total) { break }
        $page++
    }

    $catchAll = (Invoke-ErRead -Path "/zones/$ZoneId/email/routing/rules/catch_all" -Token $Token).result

    $enabled = $false
    if ($settings) { $enabled = [bool]$settings.enabled }
    return @{
        ZoneStatus     = $ZoneStatus
        RoutingEnabled = $enabled
        RoutingStatus  = if ($settings) { [string]$settings.status } else { $null }
        ForeignMx      = @(Get-ForeignMxRecord -Records $mx -Domain $Domain)
        SpfRecords     = $spf
        Destination    = $destination
        Rules          = @($rules | Where-Object { $_ -and -not (@($_.matchers) | Where-Object { $_.type -eq 'all' }) })
        CatchAll       = $catchAll
    }
}

function ConvertTo-StateSummary {
    param([Parameter(Mandatory = $true)]$State)
    $aliasRules = @()
    foreach ($rule in @($State.Rules)) {
        if (-not $rule) { continue }
        $to = @($rule.matchers | Where-Object { $_.type -eq 'literal' -and $_.field -eq 'to' } | ForEach-Object { [string]$_.value })
        $fwd = @($rule.actions | Where-Object { $_.type -eq 'forward' } | ForEach-Object { @($_.value) } | ForEach-Object { Format-RedactedEmail -Value ([string]$_) })
        $aliasRules += [ordered]@{ to = ($to -join ','); enabled = [bool]$rule.enabled; forwardsTo = ($fwd -join ',') }
    }
    $ca = $null
    if ($State.CatchAll) {
        $ca = [ordered]@{
            enabled    = [bool]$State.CatchAll.enabled
            action     = (@($State.CatchAll.actions | ForEach-Object { [string]$_.type }) -join ',')
            forwardsTo = (@($State.CatchAll.actions | Where-Object { $_.type -eq 'forward' } | ForEach-Object { @($_.value) } | ForEach-Object { Format-RedactedEmail -Value ([string]$_) }) -join ',')
        }
    }
    return [ordered]@{
        routingEnabled      = [bool]$State.RoutingEnabled
        routingStatus       = $State.RoutingStatus
        foreignMx           = @(@($State.ForeignMx) | ForEach-Object { [string]$_.content })
        destinationAdded    = [bool]$State.Destination
        destinationVerified = [bool]($State.Destination -and $State.Destination.verified)
        aliasRules          = $aliasRules
        catchAll            = $ca
    }
}

try {
    # Strip control characters first: every later message goes to stderr, which
    # the runner scans for ::workflow-commands::, so a newline in an input must
    # never reach one.
    $Domain = ($Domain -replace '[\x00-\x1f\x7f]', '').Trim().ToLowerInvariant().TrimEnd('.')
    $DestinationEmail = ($DestinationEmail -replace '[\x00-\x1f\x7f]', '').Trim().ToLowerInvariant()
    $verdict.domain = $Domain
    $verdict.destination = Format-RedactedEmail -Value $DestinationEmail

    if (-not (Test-DomainName -Value $Domain)) { throw "Domain '$Domain' is not a valid domain name." }
    if (-not (Test-EmailAddress -Value $DestinationEmail)) { throw "DestinationEmail is not a valid email address ($($verdict.destination))." }
    $aliasList = @(Resolve-AliasList -Value ($Aliases -replace '[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '') -Domain $Domain)

    Write-Diag "Email Routing for $Domain -> $($verdict.destination)$(if ($DryRun) { ' (DRY RUN)' })"
    Write-Diag "  aliases:   $(if ($aliasList.Count) { $aliasList -join ', ' } else { '(none)' })"
    Write-Diag "  catch-all: $(if ($NoCatchAll) { 'leave as is' } else { 'forward' })"

    $zone = Resolve-CfZone -Domain $Domain
    if (-not $zone) { throw "No Cloudflare token can see a zone named '$Domain'. Is it in the FFC (or CM) Cloudflare account? Workflow 110 creates zones." }
    if ($zone.ZoneName -ne $Domain) { throw "'$Domain' resolved to zone '$($zone.ZoneName)'. Email Routing is set up per zone apex; pass the apex." }
    $verdict.account = $zone.Account

    $zoneDetail = (Invoke-CfApi -Method GET -Path "/zones/$($zone.ZoneId)" -Token $zone.Token).result
    $accountId = [string]$zoneDetail.account.id
    if (-not $accountId) { throw "Zone '$Domain' did not report its account id." }

    $state = Get-EmailRoutingState -ZoneId $zone.ZoneId -AccountId $accountId -Token $zone.Token -Domain $Domain -Email $DestinationEmail -ZoneStatus ([string]$zoneDetail.status)
    $verdict.state = ConvertTo-StateSummary -State $state

    $planArgs = @{
        Domain           = $Domain
        DestinationEmail = $DestinationEmail
        Aliases          = $aliasList
        CatchAll         = (-not $NoCatchAll)
    }
    $plan = New-EmailRoutingPlan -State $state -ReplaceExisting ([bool]$ReplaceExisting) @planArgs
    $verdict.plan = @($plan.Actions | ForEach-Object { $_.detail })
    $verdict.blockers = @($plan.Blockers)
    $verdict.notes = @($plan.Notes)

    Write-Diag ''
    Write-Diag "Current: routing $(if ($state.RoutingEnabled) { 'ON' } else { 'OFF' }), destination $(if ($state.Destination) { if ($state.Destination.verified) { 'verified' } else { 'added, not verified' } } else { 'not added' }), $(@($state.Rules).Count) alias rule(s)."
    Write-Diag 'Plan:'
    if (@($plan.Actions).Count -eq 0) { Write-Diag '  (nothing to change)' }
    foreach ($a in $plan.Actions) { Write-Diag "  - $($a.detail)" }
    foreach ($n in $plan.Notes) { Write-Diag "  note: $n" }
    foreach ($b in $plan.Blockers) { Write-Diag "::error::$b" }

    if (@($plan.Blockers).Count -gt 0) {
        throw "Refusing to change anything: $(@($plan.Blockers).Count) blocker(s) above."
    }

    if ($DryRun) {
        $verdict.success = $true
        Write-Diag ''
        Write-Diag 'DRY RUN: nothing was changed. Re-run with dry_run=false to apply the plan.'
    }
    else {
        foreach ($a in $plan.Actions) {
            Write-Diag "Applying: $($a.detail)"
            switch ($a.type) {
                'enable-routing' {
                    # Apex: send no 'name'. Cloudflare's 'name' is only for a
                    # subdomain and rejects the apex with code 2007
                    # ("must be a subdomains of <zone>"), seen on run 50672067508.
                    $null = Invoke-CfApi -Method POST -Path "/zones/$($zone.ZoneId)/email/routing/dns" -Token $zone.Token -Body @{}
                }
                'add-destination' {
                    $null = Invoke-CfApi -Method POST -Path "/accounts/$accountId/email/routing/addresses" -Token $zone.Token -Body @{ email = $DestinationEmail }
                }
                'create-rule' {
                    $null = Invoke-CfApi -Method POST -Path "/zones/$($zone.ZoneId)/email/routing/rules" -Token $zone.Token -Body (New-ForwardRuleBody -Address $a.address -Email $DestinationEmail)
                }
                'update-rule' {
                    $null = Invoke-CfApi -Method PUT -Path "/zones/$($zone.ZoneId)/email/routing/rules/$($a.ruleId)" -Token $zone.Token -Body (New-ForwardRuleBody -Address $a.address -Email $DestinationEmail)
                }
                'set-catch-all' {
                    $null = Invoke-CfApi -Method PUT -Path "/zones/$($zone.ZoneId)/email/routing/rules/catch_all" -Token $zone.Token -Body (New-CatchAllBody -Email $DestinationEmail)
                }
                default { throw "Unknown plan action '$($a.type)'." }
            }
            $verdict.applied += $a.detail
        }

        # Read back: the only evidence the writes took effect.
        $after = Get-EmailRoutingState -ZoneId $zone.ZoneId -AccountId $accountId -Token $zone.Token -Domain $Domain -Email $DestinationEmail -ZoneStatus ([string]$zoneDetail.status)
        $verdict.final = ConvertTo-StateSummary -State $after
        $recheck = New-EmailRoutingPlan -State $after -ReplaceExisting $false @planArgs
        if (@($recheck.Actions).Count -gt 0) {
            throw "Read-back still shows $(@($recheck.Actions).Count) step(s) not in place: $((@($recheck.Actions) | ForEach-Object { $_.detail }) -join '; ')"
        }
        Write-Diag ''
        Write-Diag "Done. Routing $(if ($after.RoutingEnabled) { 'ON' } else { 'OFF' }) (status: $($after.RoutingStatus))."
        if ($after.RoutingStatus -and $after.RoutingStatus -ne 'ready') {
            Write-Diag "::warning::Cloudflare reports Email Routing status '$($after.RoutingStatus)' for $Domain (not 'ready'). It can take a few minutes after enabling; if it stays that way, check the Email Routing DNS records in the dashboard."
            $verdict.notes += "Routing status is '$($after.RoutingStatus)', not 'ready'."
        }
        if ($after.Destination -and -not $after.Destination.verified) {
            Write-Diag "::warning::$($verdict.destination) has not verified yet. Ask the charity to open Cloudflare's 'Verify email address' message (check spam) and click the link. Forwarding starts as soon as they do; no re-run is needed."
            $verdict.notes += "Destination not verified yet: forwarding starts when the recipient clicks Cloudflare's verification link."
        }
        $verdict.success = $true
    }
}
catch {
    # A Cloudflare error body can echo the address back; keep it out of the public log.
    $errText = [string]$_
    if (-not [string]::IsNullOrWhiteSpace($DestinationEmail)) {
        $errText = $errText -replace [regex]::Escape($DestinationEmail.Trim()), (Format-RedactedEmail -Value $DestinationEmail.Trim())
    }
    $verdict.error = $errText
    Write-Diag "::error::$($verdict.error)"
}

$verdict | ConvertTo-Json -Depth 8
if (-not $verdict.success) { exit 1 }
exit 0
