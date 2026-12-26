<#
.SYNOPSIS
    Builds the refill request for ONE charity's existing site from its WHMCS
    application: the same content 226 hands 701 when it accepts the
    application. Read-only (GetClientsProducts, GetClientsDetails).

.DESCRIPTION
    Workflow 708 (Website - Refill From Application) reads the application with
    this script, then runs scripts/Update-CharitySiteFromApplication.ps1 over
    the charity's FFC-EX repo and opens a PR. Clarke, 2026-12-12: "We need to
    actually create paths to fix and update the sites not just tell them to
    review something we already reviewed and know is wrong."

    The content is Get-AcceptProvisionRequest's, so it carries only what the
    application collects for publication on the website (allowlist
    config/charity-lane-site-fields.json, plus the team names the application
    asks for "to show on your website"). Build-control inputs (dry_run,
    skip_dns, template, maintainer usernames, current site URL) are dropped.

    Source: the client's newest pid 16 / 33 / 40 onboarding service that is
    not Cancelled / Terminated / Fraud. With -Domain instead of -ClientId, the
    script sweeps every live onboarding service and takes the newest whose
    application names that website domain, so a site can be refilled from its
    repo name alone (FFC-EX-<domain>). With -Domains and -RequestDir it does
    that for a whole list in ONE sweep and writes <domain>.json per site; a
    site no live application names gets matched=false and no inputs, so 708
    still replaces Free For Charity's images there (Clarke's choice on
    2026-12-13: "One batch run, images too").

.OUTPUTS
    -RequestFile / each file in -RequestDir:
    { matched, clientId, pid, domain, charityName, inputs: { ... }, accepted,
      nameCheck: ok | missing | applicant | looks-like-a-person }.
    Exit 1 with a message when the client has no usable application.
#>
[CmdletBinding()]
param(
    [Parameter()][string]$ClientId,
    [Parameter()][string]$Domain,
    [Parameter()][string[]]$Domains,
    [Parameter()][string]$WhmcsApiUrl,
    [Parameter()][string]$RequestFile,
    [Parameter()][string]$RequestDir
)

$ErrorActionPreference = 'Stop'
if ($ClientId -and $ClientId -notmatch '^[1-9][0-9]{0,9}$') { throw "ClientId must be digits (got '$ClientId')." }
if (-not $ClientId -and -not $Domain -and -not $Domains) { throw 'Give -ClientId, -Domain or -Domains.' }
if ($Domains -and -not $RequestDir) { throw '-Domains needs -RequestDir.' }
if (-not $Domains -and -not $RequestFile) { throw '-ClientId / -Domain need -RequestFile.' }

# Names chosen not to collide with the triage script's own parameters, which
# dot-sourcing it re-declares in this scope.
$refillClientId = $ClientId
$refillDomain = ([string]$Domain).Trim().ToLowerInvariant()
$refillApiUrl = $WhmcsApiUrl
$refillRequestFile = $RequestFile
$refillDomains = @($Domains | ForEach-Object { ([string]$_).Trim().ToLowerInvariant() } | Where-Object { $_ } | Select-Object -Unique)
$refillRequestDir = $RequestDir
. (Join-Path $PSScriptRoot 'whmcs-application-triage.ps1')

# Keys of the 701 inputs that are site content; everything else steers the
# build itself and has no meaning for an existing repo.
$script:RefillInputKeys = @('charity_name', 'footer_email', 'footer_phone', 'footer_address', 'footer_ein',
    'irs_status', 'guidestar_profile_url', 'guidestar_direct_profile_url', 'social_links', 'leadership_lines',
    'mission', 'donation_url', 'volunteer_url', 'site_json')

function Select-RefillService {
    # The newest live onboarding service of a client. Pure.
    param([object[]]$Services, [int[]]$ProductPids = @(16, 33, 40))
    $dead = @('Cancelled', 'Terminated', 'Fraud')
    return @($Services | Where-Object {
            $ProductPids -contains [int]$_.pid -and $dead -notcontains [string]$_.status
        } | Sort-Object { [int]$_.id } -Descending) | Select-Object -First 1
}

function ConvertTo-RefillRequest {
    # Get-AcceptProvisionRequest's result -> the refill request. Pure.
    param([Parameter(Mandatory = $true)]$Build, [string]$ClientIdValue, [int]$ProductPid)
    $inputs = [ordered]@{}
    foreach ($k in $script:RefillInputKeys) {
        if ($Build.inputs.Contains($k) -and -not [string]::IsNullOrWhiteSpace([string]$Build.inputs[$k])) {
            # WHMCS stores answers HTML-escaped ("Bowie&#039;s"); a site shows the
            # text. &quot; stays escaped inside the JSON value, where a bare quote
            # would break it.
            $v = [string]$Build.inputs[$k]
            $inputs[$k] = if ($k -eq 'site_json') { $v -replace '&#0?39;', "'" -replace '&amp;(?!quot;)', '&' } else { [System.Net.WebUtility]::HtmlDecode($v) }
        }
    }
    return [ordered]@{
        clientId    = $ClientIdValue
        pid         = $ProductPid
        domain      = $Build.domain
        charityName = [string]$inputs['charity_name']
        inputs      = $inputs
    }
}

function Protect-RefillCharityName {
    # The display name falls back to the APPLICANT's name when the application
    # names no organization. That must never become the name on a public site:
    # drop it and say so. A name that only looks like a person's ("Amplify Hope"
    # does) is kept and flagged for a human. Pure.
    param([Parameter(Mandatory = $true)]$Request, [string]$ApplicantName)
    $name = ([string]$Request.inputs['charity_name']).Trim() -replace '\s+', ' '
    $person = ([string]$ApplicantName).Trim() -replace '\s+', ' '
    $Request['nameCheck'] = 'ok'
    if (-not $name) { $Request['nameCheck'] = 'missing' }
    elseif ($person -and $name -ieq $person) {
        $Request.inputs.Remove('charity_name')
        $Request['charityName'] = ''
        $Request['nameCheck'] = 'applicant'
    }
    elseif ((Test-PersonNameCompany -Name $name).IsPerson) { $Request['nameCheck'] = 'looks-like-a-person' }
    return $Request
}

function Get-RefillServiceDomain {
    # The website domain an onboarding service's application names, or ''.
    param([Parameter(Mandatory = $true)]$Service)
    $fields = Get-CustomFieldNodes -Node $Service
    $b = Get-AcceptProvisionRequest -Fields $fields -ProductPid ([int]$Service.pid) -CharityName 'refill-lookup'
    if ($b.ok -and $b.domain) { return ([string]$b.domain).ToLowerInvariant() }
    return (ConvertTo-AcceptDomain -Value ([string]$Service.domain))
}

function Select-RefillServiceByDomain {
    # The newest live onboarding service whose application names $Domain. Pure
    # apart from the domain parse.
    param([object[]]$Services, [string]$Domain, [int[]]$ProductPids = @(16, 33, 40))
    $want = $Domain.Trim().ToLowerInvariant()
    if ($want.StartsWith('www.')) { $want = $want.Substring(4) }
    $live = @($Services | Where-Object { $ProductPids -contains [int]$_.pid })
    $hits = @($live | Where-Object { (Get-RefillServiceDomain -Service $_) -eq $want })
    return Select-RefillService -Services $hits -ProductPids $ProductPids
}

function Select-RefillServicesByDomain {
    # One pass over the services: domain -> the newest live service whose
    # application names it ($null when none does). Pure apart from the parse.
    param([object[]]$Services, [string[]]$Domains, [int[]]$ProductPids = @(16, 33, 40))
    $byDomain = @{}
    foreach ($s in @($Services | Where-Object { $ProductPids -contains [int]$_.pid })) {
        $d = Get-RefillServiceDomain -Service $s
        if (-not $d) { continue }
        if (-not $byDomain.ContainsKey($d)) { $byDomain[$d] = [System.Collections.Generic.List[object]]::new() }
        $byDomain[$d].Add($s)
    }
    $out = [ordered]@{}
    foreach ($want in $Domains) {
        $w = $want.Trim().ToLowerInvariant()
        if ($w.StartsWith('www.')) { $w = $w.Substring(4) }
        $out[$want] = if ($byDomain.ContainsKey($w)) { Select-RefillService -Services $byDomain[$w].ToArray() -ProductPids $ProductPids } else { $null }
    }
    return $out
}

if ($MyInvocation.InvocationName -eq '.') { return }

$api = Resolve-WhmcsApiUrl -ApiUrlParam $refillApiUrl
$creds = Resolve-WhmcsCredentials -IdentifierParam '' -SecretParam '' -CredentialsJsonParam ''
$auth = New-WhmcsAuthBody -Creds $creds -AccessKey (Resolve-WhmcsAccessKey -AccessKeyParam '')

function Get-AllOnboardingService {
    # Every pid 16/33/40 service, paged as the triage does.
    $all = [System.Collections.Generic.List[object]]::new()
    foreach ($productPid in @(16, 33, 40)) {
        $start = 0
        while ($true) {
            $body = $auth.Clone()
            $body.action = 'GetClientsProducts'
            $body.pid = $productPid
            $body.limitstart = $start
            $body.limitnum = 250
            $page = @(Get-ProductsFromResponse -Response (Invoke-WhmcsApi -ApiUrl $api -Body $body))
            if ($page.Count -le 0) { break }
            foreach ($s in $page) { $all.Add($s) }
            if ($page.Count -lt 250) { break }
            $start += 250
        }
    }
    return $all.ToArray()
}

function Get-RefillRequestForService {
    param([Parameter(Mandatory = $true)]$Service, [Parameter(Mandatory = $true)][string]$ForClientId, [hashtable]$Cache = @{})
    $fields = Get-CustomFieldNodes -Node $Service
    $details = Get-WhmcsClientDetails -Api $api -Auth $auth -ClientId $ForClientId -Cache $Cache
    $nameParts = Get-ClientNameParts -Details $details
    $charity = Get-CharityDisplayName -Fields $fields -CompanyName $nameParts.CompanyName -FallbackName $nameParts.FullName
    $build = Get-AcceptProvisionRequest -Fields $fields -ProductPid ([int]$Service.pid) -CharityName $charity
    if (-not $build.ok) {
        # No usable website domain in the application: the content is still good,
        # and 708 takes the repo from its target_repo input. Build the inputs as if
        # a domain had been given, then drop it.
        # Write-Host, not Write-Output: output would join the returned request.
        Write-Host "::warning::Client $ForClientId's application gives no usable website domain ($($build.reason)); 708 needs target_repo."
        $withDomain = @($fields) + [pscustomobject]@{ id = 'refill'; name = 'Your website domain (your current site, or the domain you want)'; value = 'no-domain.invalid' }
        $build = Get-AcceptProvisionRequest -Fields $withDomain -ProductPid ([int]$Service.pid) -CharityName $charity
        $build.domain = ''
    }
    $r = ConvertTo-RefillRequest -Build $build -ClientIdValue $ForClientId -ProductPid ([int]$Service.pid)
    $r.Insert(0, 'matched', $true)
    # Only an accepted application (Active service) may start a NEW site.
    $r['accepted'] = [string]$Service.status -eq 'Active'
    return (Protect-RefillCharityName -Request $r -ApplicantName ([string]$nameParts.FullName))
}

if ($refillDomains.Count -gt 0) {
    # List mode: one sweep for every site.
    $all = Get-AllOnboardingService
    $hits = Select-RefillServicesByDomain -Services $all -Domains $refillDomains
    New-Item -ItemType Directory -Force -Path $refillRequestDir | Out-Null
    $cache = @{}
    $found = 0
    foreach ($d in $hits.Keys) {
        $svc = $hits[$d]
        $cid = if ($svc) { [string]$svc.clientid } else { '' }
        if ($svc -and $cid -match '^[1-9][0-9]{0,9}$') {
            $r = Get-RefillRequestForService -Service $svc -ForClientId $cid -Cache $cache
            $r.domain = $d
            $found++
            Write-Host "${d}: application of client $cid (pid $($svc.pid)), fields: $(@($r.inputs.Keys) -join ', ')"
        }
        else {
            $r = [ordered]@{ matched = $false; clientId = ''; pid = 0; domain = $d; charityName = ''; inputs = [ordered]@{} }
            Write-Host "${d}: no live application names this domain; images only"
        }
        $r | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $refillRequestDir "$d.json") -Encoding utf8
    }
    Write-Host "Applications found for $found of $($refillDomains.Count) sites ($($all.Count) onboarding services read)."
    return
}

if ($refillClientId) {
    $body = $auth.Clone()
    $body.action = 'GetClientsProducts'
    $body.clientid = $refillClientId
    $services = @(Get-ProductsFromResponse -Response (Invoke-WhmcsApi -ApiUrl $api -Body $body))
    $svc = Select-RefillService -Services $services
    if (-not $svc) {
        Write-Output "::error::Client $refillClientId has no live onboarding application (pid 16/33/40)."
        exit 1
    }
}
else {
    $all = Get-AllOnboardingService
    $svc = Select-RefillServiceByDomain -Services $all -Domain $refillDomain
    if (-not $svc) {
        Write-Output "::error::No live onboarding application (pid 16/33/40) names the website domain '$refillDomain' ($($all.Count) services read). Run 708 with that charity's client_id instead."
        exit 1
    }
    $refillClientId = [string]$svc.clientid
    if ($refillClientId -notmatch '^[1-9][0-9]{0,9}$') { throw "Service $($svc.id) has no usable client id." }
}
$request = Get-RefillRequestForService -Service $svc -ForClientId $refillClientId

$dir = Split-Path -Parent $refillRequestFile
if ($dir) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
$request | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $refillRequestFile -Encoding utf8
Write-Host "Refill request for client $refillClientId (pid $($svc.pid), service $($svc.id)): domain '$($request.domain)', fields: $(@($request.inputs.Keys) -join ', ')"
