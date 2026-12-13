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
    repo name alone (FFC-EX-<domain>).

.OUTPUTS
    -RequestFile: { clientId, pid, domain, charityName, inputs: { ... } }.
    Exit 1 with a message when the client has no usable application.
#>
[CmdletBinding()]
param(
    [Parameter()][string]$ClientId,
    [Parameter()][string]$Domain,
    [Parameter()][string]$WhmcsApiUrl,
    [Parameter(Mandatory = $true)][string]$RequestFile
)

$ErrorActionPreference = 'Stop'
if ($ClientId -and $ClientId -notmatch '^[1-9][0-9]{0,9}$') { throw "ClientId must be digits (got '$ClientId')." }
if (-not $ClientId -and -not $Domain) { throw 'Give -ClientId or -Domain.' }

# Names chosen not to collide with the triage script's own parameters, which
# dot-sourcing it re-declares in this scope.
$refillClientId = $ClientId
$refillDomain = ([string]$Domain).Trim().ToLowerInvariant()
$refillApiUrl = $WhmcsApiUrl
$refillRequestFile = $RequestFile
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
            $inputs[$k] = [string]$Build.inputs[$k]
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

if ($MyInvocation.InvocationName -eq '.') { return }

$api = Resolve-WhmcsApiUrl -ApiUrlParam $refillApiUrl
$creds = Resolve-WhmcsCredentials -IdentifierParam '' -SecretParam '' -CredentialsJsonParam ''
$auth = New-WhmcsAuthBody -Creds $creds -AccessKey (Resolve-WhmcsAccessKey -AccessKeyParam '')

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
    # Sweep every onboarding service (paged, as the triage does) and match the
    # application's website domain.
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
    $svc = Select-RefillServiceByDomain -Services $all.ToArray() -Domain $refillDomain
    if (-not $svc) {
        Write-Output "::error::No live onboarding application (pid 16/33/40) names the website domain '$refillDomain' ($($all.Count) services read). Run 708 with that charity's client_id instead."
        exit 1
    }
    $refillClientId = [string]$svc.clientid
    if ($refillClientId -notmatch '^[1-9][0-9]{0,9}$') { throw "Service $($svc.id) has no usable client id." }
}
$fields = Get-CustomFieldNodes -Node $svc
$details = Get-WhmcsClientDetails -Api $api -Auth $auth -ClientId $refillClientId -Cache @{}
$nameParts = Get-ClientNameParts -Details $details
$charity = Get-CharityDisplayName -Fields $fields -CompanyName $nameParts.CompanyName -FallbackName $nameParts.FullName

$build = Get-AcceptProvisionRequest -Fields $fields -ProductPid ([int]$svc.pid) -CharityName $charity
if (-not $build.ok) {
    # No usable website domain in the application: the content is still good,
    # and 708 takes the repo from its target_repo input. Build the inputs as if
    # a domain had been given, then drop it.
    Write-Output "::warning::Client $refillClientId's application gives no usable website domain ($($build.reason)); 708 needs target_repo."
    $withDomain = @($fields) + [pscustomobject]@{ id = 'refill'; name = 'Your website domain (your current site, or the domain you want)'; value = 'no-domain.invalid' }
    $build = Get-AcceptProvisionRequest -Fields $withDomain -ProductPid ([int]$svc.pid) -CharityName $charity
    $build.domain = ''
}
$request = ConvertTo-RefillRequest -Build $build -ClientIdValue $refillClientId -ProductPid ([int]$svc.pid)

$dir = Split-Path -Parent $refillRequestFile
if ($dir) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
$request | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $refillRequestFile -Encoding utf8
Write-Host "Refill request for client $refillClientId (pid $($svc.pid), service $($svc.id)): domain '$($request.domain)', fields: $(@($request.inputs.Keys) -join ', ')"
