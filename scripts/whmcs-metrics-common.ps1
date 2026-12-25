<#
.SYNOPSIS
    Shared helpers for the WHMCS metrics workflows (214-219 family).

.DESCRIPTION
    Dot-source AFTER whmcs-api-common.ps1:
        . (Join-Path $PSScriptRoot 'whmcs-api-common.ps1')
        . (Join-Path $PSScriptRoot 'whmcs-metrics-common.ps1')

    Provides:
      - Get-WhmcsListFromResponse: extracts item lists from nested, flat, or
        XML WHMCS response shapes.
      - Invoke-WhmcsGet: JSON-first request with automatic XML fallback when
        WHMCS's JSON encoder rejects a record containing malformed UTF-8
        ("Error generating JSON encoded response"). PowerShell property access
        works the same on the parsed XML root, so callers are format-agnostic.
      - Get-YearFromDate: safe YYYY extraction from WHMCS date strings.
      - Get-DeliveryVerdict: whether a service/domain record was ever delivered
        (the rule that keeps fraud, pending and never-accepted orders out).
      - Get-ServiceSpanYears: first and last year a delivered record was in force.
      - Test-InternalDomain: whether a domain is FFC's own infrastructure.
#>

function Get-WhmcsListFromResponse {
    param(
        [Parameter(Mandatory = $true)] $Response,
        [Parameter(Mandatory = $true)] [string]$Container,
        [Parameter(Mandatory = $true)] [string]$Item
    )

    $node = $Response.$Container
    if ($node) {
        if ($node.$Item) { return @($node.$Item) }
        if ($node -is [System.Array]) { return @($node) }
    }

    $rx = '^' + [regex]::Escape($Container) + '\[' + [regex]::Escape($Item) + '\]\[(\d+)\]\[([^\]]+)\]$'
    $byIndex = @{}
    foreach ($prop in $Response.PSObject.Properties) {
        $m = [regex]::Match($prop.Name, $rx)
        if (-not $m.Success) { continue }
        $idx = [int]$m.Groups[1].Value
        if (-not $byIndex.ContainsKey($idx)) { $byIndex[$idx] = @{} }
        $byIndex[$idx][$m.Groups[2].Value] = $prop.Value
    }
    if ($byIndex.Count -le 0) { return @() }

    $items = @()
    foreach ($idx in ($byIndex.Keys | Sort-Object)) { $items += [PSCustomObject]$byIndex[$idx] }
    return $items
}

function Get-YearFromDate {
    param([string]$Date)
    if ($Date -match '^(\d{4})-\d{2}-\d{2}') { return [int]$Matches[1] }
    return $null
}

function Get-DeliveryVerdict {
    # Decides whether a WHMCS service or domain record was ever DELIVERED.
    # Returns 'counted', or 'excluded-<reason>' so every exclusion is tallied.
    #
    # WHY: every record carries a regdate from the moment it is ORDERED, so
    # counting on regdate alone counts fraud orders, unanswered applications
    # and cancelled signups as nonprofits served.
    #
    # Cancelled is the one ambiguous status: it covers both a signup that was
    # never accepted and a service that ran and then ended. The parent order
    # separates them. An accepted order is Active and stays Active when one of
    # its services is cancelled later; an order that was never accepted is
    # itself Cancelled, Pending or Fraud. No readable order = not counted.
    param(
        [AllowNull()][AllowEmptyString()][string]$Status,
        [AllowNull()][AllowEmptyString()][string]$OrderStatus
    )
    $delivered = @('Active', 'Suspended', 'Completed', 'Terminated', 'Expired', 'Grace', 'Redemption', 'Transferred Away')
    $s = "$Status".Trim()
    if ($s -eq 'Fraud') { return 'excluded-fraud' }
    if ($s -like 'Pending*') { return 'excluded-pending' }
    if ("$OrderStatus".Trim() -eq 'Fraud') { return 'excluded-fraud' }
    if ($delivered -contains $s) { return 'counted' }
    if ($s -eq 'Cancelled') {
        if ("$OrderStatus".Trim() -eq 'Active') { return 'counted' }
        return 'excluded-never-activated'
    }
    return 'excluded-unknown-status'
}

function Get-ServiceSpanYears {
    # First and last calendar year a DELIVERED record was in force, or $null
    # when it has no usable start date. Active and Suspended records run through
    # the current year; ended ones run to their end date, floored at the start
    # and never past the current year.
    param(
        [AllowNull()][AllowEmptyString()][string]$Status,
        [AllowNull()][AllowEmptyString()][string]$StartDate,
        [AllowNull()][AllowEmptyString()][string]$EndDate,
        [Parameter(Mandatory = $true)][int]$CurrentYear
    )
    $start = Get-YearFromDate $StartDate
    if ($null -eq $start -or $start -lt 1990 -or $start -gt $CurrentYear) { return $null }
    if (@('Active', 'Suspended') -contains "$Status".Trim()) { $end = $CurrentYear }
    else {
        $end = Get-YearFromDate $EndDate
        if ($null -eq $end -or $end -lt $start) { $end = $start }
        if ($end -gt $CurrentYear) { $end = $CurrentYear }
    }
    return [PSCustomObject]@{ Start = [int]$start; End = [int]$end }
}

function Get-SiteLabel {
    # The organization part of a domain: example for example.org, www.example.com
    # and shop.example.org. Used to avoid counting one charity twice.
    param([AllowNull()][AllowEmptyString()][string]$Domain)
    $d = "$Domain".Trim().ToLowerInvariant() -replace '^https?://', '' -replace '/.*$', ''
    $parts = @($d -split '\.' | Where-Object { $_ })
    if ($parts.Count -lt 2) { return '' }
    # Two-part public suffixes such as org.au and co.uk.
    if ($parts.Count -ge 3 -and $parts[-1].Length -eq 2 -and @('org', 'com', 'co', 'net') -contains $parts[-2]) { return $parts[-3] }
    return $parts[-2]
}

function Test-InternalDomain {
    # True when the domain is FFC's own, or a subdomain of one.
    param(
        [AllowNull()][AllowEmptyString()][string]$Domain,
        [AllowEmptyCollection()][string[]]$InternalDomains = @()
    )
    $d = "$Domain".Trim().ToLowerInvariant()
    foreach ($i in $InternalDomains) {
        if ($d -eq $i -or $d.EndsWith(".$i")) { return $true }
    }
    return $false
}

function ConvertFrom-WhmcsXml {
    param([Parameter(Mandatory = $true)][string]$RawXml)

    $clean = $RawXml -replace "[\x00-\x08\x0B\x0C\x0E-\x1F]", ''
    try {
        return [xml]$clean
    }
    catch {
        $snippet = if ($clean.Length -gt 400) { $clean.Substring(0, 400) + '...' } else { $clean }
        throw "Failed to parse WHMCS XML response. Snippet: $snippet"
    }
}

function Invoke-WhmcsApiXml {
    param(
        [Parameter(Mandatory = $true)][string]$ApiUrl,
        [Parameter(Mandatory = $true)][hashtable]$Body
    )

    $allowedHosts = @('apim-ffc-gateway-prod.azure-api.net', 'freeforcharity.org')
    $parsedUri = $null
    if (-not [Uri]::TryCreate($ApiUrl, [UriKind]::Absolute, [ref]$parsedUri) -or $parsedUri.Scheme -ne 'https' -or $allowedHosts -notcontains $parsedUri.Host) {
        throw "Refusing to send WHMCS credentials to '$ApiUrl': host is not in the allowlist ($($allowedHosts -join ', '))."
    }

    $headers = @{
        'Accept'     = '*/*'
        'User-Agent' = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'
    }
    if (-not [string]::IsNullOrWhiteSpace($env:WHMCS_APIM_SUBSCRIPTION_KEY)) {
        $headers['Ocp-Apim-Subscription-Key'] = $env:WHMCS_APIM_SUBSCRIPTION_KEY
    }

    $resp = Invoke-RestMethod -Method Post -Uri $ApiUrl -Headers $headers -Body $Body -ContentType 'application/x-www-form-urlencoded' -ErrorAction Stop

    if ($resp -is [xml]) {
        $xml = $resp
    }
    elseif ($resp -is [string]) {
        $xml = ConvertFrom-WhmcsXml -RawXml $resp
    }
    else {
        $raw = $resp | Out-String
        $xml = ConvertFrom-WhmcsXml -RawXml $raw
    }

    $root = $xml.whmcsapi
    if (-not $root) {
        throw 'WHMCS API returned XML but did not contain <whmcsapi> root.'
    }
    if ($root.result -ne 'success') {
        $msg = $null
        if ($root.message) { $msg = [string]$root.message }
        elseif ($root.errormessage) { $msg = [string]$root.errormessage }
        if ([string]::IsNullOrWhiteSpace($msg)) { $msg = 'Unknown WHMCS API error.' }
        throw "WHMCS API error: $msg"
    }
    return $root
}

function Invoke-WhmcsGet {
    param(
        [Parameter(Mandatory = $true)][string]$ApiUrl,
        [Parameter(Mandatory = $true)][hashtable]$Body
    )
    try {
        return Invoke-WhmcsApi -ApiUrl $ApiUrl -Body $Body
    }
    catch {
        if ("$($_.Exception.Message)" -notmatch 'Malformed UTF-8|JSON encoded response') { throw }
        Write-Warning "WHMCS JSON encoding failed for action '$($Body.action)'; retrying as XML."
    }
    $xmlBody = @{}
    foreach ($k in $Body.Keys) { $xmlBody[$k] = $Body[$k] }
    $xmlBody.responsetype = 'xml'
    return Invoke-WhmcsApiXml -ApiUrl $ApiUrl -Body $xmlBody
}
