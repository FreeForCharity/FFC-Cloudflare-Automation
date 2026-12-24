# Served-per-year metrics from service/domain SPANS (no PII).
#
# FFC's services are free, so billing events systematically undercount service
# delivery. This script counts a nonprofit as SERVED in year Y when a charity
# service or registered domain was DELIVERED and in force during Y.
#
# "Delivered" is the load-bearing word (Get-DeliveryVerdict in
# whmcs-metrics-common.ps1). Until 2026-12-24 every record counted from its
# regdate, whatever its status, so fraud orders, unanswered applications and
# cancelled signups were published as nonprofits served, and domains owned by
# for-profit clients were published as charity domains.
#
# Emitted per year:
#   - servedNonprofit      nonprofits with a delivered service or domain in force
#   - onboardingOnly       NOT in servedNonprofit: accepted applicants with no
#                          domain, hosting, email or other service yet
#   - newNonprofit         nonprofits whose first delivered service was that year
#   - charityDomains       registered domains of nonprofits in force that year
#   - billingActive        event-dated comparison series, not for publication
# plus current totals, and a tally of every excluded record by reason.
#
# PRIVACY: aggregate integer counts and product-group names only; no client
# id, name, email, or domain is persisted or printed.

[CmdletBinding()]
param(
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
    [string]$InternalDomainsPath = 'config/metrics-internal-domains.json',

    [Parameter()]
    [string]$ProductsPath = 'config/metrics-charity-products.json',

    [Parameter()]
    [string]$OutputFile = 'artifacts/whmcs/whmcs_served_metrics.json',

    [Parameter()]
    [ValidateRange(1, 250)]
    [int]$PageSize = 250,

    # Retired: products are classified by id in $ProductsPath. Still accepted
    # because workflow 220 passes it; the value is ignored, with a warning.
    [Parameter()]
    [string]$CharityGids = ''
)

$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot 'whmcs-api-common.ps1')
. (Join-Path $PSScriptRoot 'whmcs-metrics-common.ps1')

try {
    $api = Resolve-WhmcsApiUrl -ApiUrlParam $ApiUrl
    $creds = Resolve-WhmcsCredentials -IdentifierParam $Identifier -SecretParam $Secret -CredentialsJsonParam $CredentialsJson
    $accessKey = Resolve-WhmcsAccessKey -AccessKeyParam $AccessKey
    if (-not [string]::IsNullOrWhiteSpace($CharityGids)) {
        Write-Warning "charity_gids is ignored. Products are classified by id in $ProductsPath."
    }
    $currentYear = (Get-Date).ToUniversalTime().Year

    function New-Body {
        param([string]$Action)
        $b = @{
            identifier   = $creds.Identifier
            secret       = $creds.Secret
            action       = $Action
            responsetype = 'json'
        }
        if (-not [string]::IsNullOrWhiteSpace($accessKey)) { $b.accesskey = $accessKey }
        return $b
    }

    function Invoke-Paged {
        param(
            [string]$Action,
            [string]$Container,
            [string]$Item,
            [scriptblock]$OnItem
        )
        $start = 0
        while ($true) {
            $b = New-Body $Action
            $b.limitstart = $start
            $b.limitnum = $PageSize
            $r = Invoke-WhmcsGet -ApiUrl $api -Body $b
            $items = Get-WhmcsListFromResponse -Response $r -Container $Container -Item $Item
            if ($items.Count -le 0) { break }
            foreach ($i in $items) { & $OnItem $i }
            $start += $items.Count
            $total = 0
            if ($r.totalresults) { [void][int]::TryParse($r.totalresults.ToString(), [ref]$total) }
            if ($total -gt 0 -and $start -ge $total) { break }
        }
    }

    # --- 1. Catalog, client groups, orders -------------------------------------
    $internalDomains = @((Get-Content -Raw -Path $InternalDomainsPath | ConvertFrom-Json).domains | ForEach-Object { "$_".ToLowerInvariant() })
    if ($internalDomains.Count -le 0) { throw "No internal domains read from '$InternalDomainsPath'." }

    # Products are classified by id. A product nobody has classified stops the
    # run: skipping it is how most charities once dropped out of the count.
    $classes = (Get-Content -Raw -Path $ProductsPath | ConvertFrom-Json).products
    $catalog = @{}
    $unclassified = @()
    $rp = Invoke-WhmcsGet -ApiUrl $api -Body (New-Body 'GetProducts')
    foreach ($p in (Get-WhmcsListFromResponse -Response $rp -Container 'products' -Item 'product')) {
        if ($null -eq $p.pid) { continue }
        $class = [string]$classes."$($p.pid)".class
        if (@('service', 'onboarding', 'supporting', 'excluded') -notcontains $class) { $unclassified += "$($p.pid) ($($p.name))" }
        $catalog["$($p.pid)"] = $class
    }
    if ($catalog.Count -le 0) { throw 'WHMCS returned no products.' }
    if ($unclassified.Count -gt 0) { throw "Unclassified WHMCS products: $($unclassified -join '; '). Add each one to $ProductsPath, then run again." }

    # Client group 1 is WHMCS's native "For Profit Organization" label.
    $forProfitClients = New-Object 'System.Collections.Generic.HashSet[string]'
    Invoke-Paged -Action 'GetClients' -Container 'clients' -Item 'client' -OnItem {
        param($c)
        if ("$($c.groupid)" -eq '1') { [void]$forProfitClients.Add("$($c.id)") }
    }

    $billActivity = @{}     # clientid -> HashSet[int] years with a billing event (216 notion)
    function Add-Bill {
        param([string]$Cid, $Year)
        if ($null -eq $Year -or [string]::IsNullOrWhiteSpace($Cid)) { return }
        if (-not $billActivity.ContainsKey($Cid)) { $billActivity[$Cid] = New-Object 'System.Collections.Generic.HashSet[int]' }
        [void]$billActivity[$Cid].Add([int]$Year)
    }

    # Orders are read BEFORE services: a cancelled service counts only when its
    # order was accepted.
    $orderStatus = @{}
    Invoke-Paged -Action 'GetOrders' -Container 'orders' -Item 'order' -OnItem {
        param($o)
        $orderStatus["$($o.id)"] = [string]$o.status
        Add-Bill -Cid "$($o.userid)" -Year (Get-YearFromDate ([string]$o.date))
    }
    if ($orderStatus.Count -le 0) { throw 'No orders returned - refusing to classify cancelled services without them.' }

    # --- 2. Spans --------------------------------------------------------------
    $npClients = New-Object 'System.Collections.Generic.HashSet[string]'
    $clientServed = @{}      # clientid -> HashSet[int] any delivered evidence
    $clientSubstantive = @{} # clientid -> HashSet[int] evidence beyond onboarding
    $clientActiveNow = New-Object 'System.Collections.Generic.HashSet[string]'
    $domainYears = @{}       # domain -> HashSet[int]
    $domainOwner = @{}       # domain -> HashSet[clientid]
    $domainActiveNow = New-Object 'System.Collections.Generic.HashSet[string]'
    $serviceTally = @{}
    $domainTally = @{}
    $script:supportingSpans = @()   # held until every nonprofit is known
    $script:svcCount = 0

    function Add-Span {
        param([hashtable]$Map, [string]$Key, $Span)
        if ([string]::IsNullOrWhiteSpace($Key) -or $null -eq $Span) { return }
        if (-not $Map.ContainsKey($Key)) { $Map[$Key] = New-Object 'System.Collections.Generic.HashSet[int]' }
        for ($y = $Span.Start; $y -le $Span.End; $y++) { [void]$Map[$Key].Add($y) }
    }
    function Add-Tally {
        param([hashtable]$Map, [string]$Key)
        $Map[$Key] = 1 + [int]$Map[$Key]
    }

    $script:diagSvc = @()
    $script:diagDom = @{}
    Invoke-Paged -Action 'GetClientsProducts' -Container 'products' -Item 'product' -OnItem {
        param($s)
        $script:svcCount++
        $txt = ((@($s.customfields.customfield) | ForEach-Object { "$($_.value)" }) -join ' ') + ' ' + "$($s.domain)"
        $txt = $txt.ToLowerInvariant() -replace '[a-z0-9._%+-]+@[a-z0-9.-]+', ' '
        $doms = @([regex]::Matches($txt, '(?:[a-z0-9-]+\.)+[a-z]{2,}') | ForEach-Object { $_.Value -replace '^www\.', '' } | Sort-Object -Unique)
        $script:diagSvc += [PSCustomObject]@{ Cid = "$($s.clientid)"; Pid2 = "$($s.pid)"; Class = [string]$catalog["$($s.pid)"]; Status = "$($s.status)"; Order = "$($orderStatus["$($s.orderid)"])"; Reg = "$($s.regdate)"; Doms = $doms; FP = $forProfitClients.Contains("$($s.clientid)") }
        $cid = "$($s.clientid)"
        Add-Bill -Cid $cid -Year (Get-YearFromDate ([string]$s.regdate))
        $class = [string]$catalog["$($s.pid)"]
        if ([string]::IsNullOrWhiteSpace($class)) { Add-Tally $serviceTally 'excluded-product-deleted'; return }
        if ($class -eq 'excluded') { Add-Tally $serviceTally 'excluded-for-profit-or-internal-product'; return }
        if ($forProfitClients.Contains($cid)) { Add-Tally $serviceTally 'excluded-for-profit-client'; return }
        $verdict = Get-DeliveryVerdict -Status ([string]$s.status) -OrderStatus ([string]$orderStatus["$($s.orderid)"])
        if ($verdict -ne 'counted') { Add-Tally $serviceTally $verdict; return }
        $span = Get-ServiceSpanYears -Status ([string]$s.status) -StartDate ([string]$s.regdate) -EndDate ([string]$s.nextduedate) -CurrentYear $currentYear
        if ($null -eq $span) { Add-Tally $serviceTally 'excluded-no-start-date'; return }
        if ($class -eq 'supporting') {
            $script:supportingSpans += [PSCustomObject]@{ Cid = $cid; Span = $span; Active = ([string]$s.status -eq 'Active') }
            return
        }
        Add-Tally $serviceTally "counted-$class"
        [void]$npClients.Add($cid)
        Add-Span -Map $clientServed -Key $cid -Span $span
        if ($class -eq 'service') {
            Add-Span -Map $clientSubstantive -Key $cid -Span $span
            if ([string]$s.status -eq 'Active') { [void]$clientActiveNow.Add($cid) }
        }
    }

    foreach ($x in $supportingSpans) {
        if (-not $npClients.Contains($x.Cid)) { Add-Tally $serviceTally 'excluded-supporting-product-not-a-known-nonprofit'; continue }
        Add-Tally $serviceTally 'counted-supporting'
        Add-Span -Map $clientServed -Key $x.Cid -Span $x.Span
        Add-Span -Map $clientSubstantive -Key $x.Cid -Span $x.Span
        if ($x.Active) { [void]$clientActiveNow.Add($x.Cid) }
    }

    Invoke-Paged -Action 'GetClientsDomains' -Container 'domains' -Item 'domain' -OnItem {
        param($d)
        $cid = "$($d.userid)"
        $name = if ($d.domainname) { [string]$d.domainname } else { [string]$d.domain }
        $name = $name.Trim().ToLowerInvariant()
        Add-Bill -Cid $cid -Year (Get-YearFromDate ([string]$d.regdate))
        $script:diagDom[$cid] = @($script:diagDom[$cid]) + @($name)
        if ([string]::IsNullOrWhiteSpace($name)) { Add-Tally $domainTally 'excluded-no-name'; return }
        if (Test-InternalDomain -Domain $name -InternalDomains $internalDomains) { Add-Tally $domainTally 'excluded-ffc-internal'; return }
        if ($forProfitClients.Contains($cid)) { Add-Tally $domainTally 'excluded-for-profit-client'; return }
        $verdict = Get-DeliveryVerdict -Status ([string]$d.status) -OrderStatus ([string]$orderStatus["$($d.orderid)"])
        if ($verdict -ne 'counted') { Add-Tally $domainTally $verdict; return }
        $end = [string]$d.expirydate
        if ($null -eq (Get-YearFromDate $end)) { $end = [string]$d.nextduedate }
        $span = Get-ServiceSpanYears -Status ([string]$d.status) -StartDate ([string]$d.regdate) -EndDate $end -CurrentYear $currentYear
        if ($null -eq $span) { Add-Tally $domainTally 'excluded-no-start-date'; return }
        # Whether the owner is a nonprofit is settled below, once every service
        # has been read.
        Add-Tally $domainTally 'delivered'
        Add-Span -Map $domainYears -Key $name -Span $span
        if (-not $domainOwner.ContainsKey($name)) { $domainOwner[$name] = New-Object 'System.Collections.Generic.HashSet[string]' }
        [void]$domainOwner[$name].Add($cid)
        Add-Span -Map $clientServed -Key $cid -Span $span
        Add-Span -Map $clientSubstantive -Key $cid -Span $span
        if ([string]$d.status -eq 'Active') { [void]$domainActiveNow.Add($name); [void]$clientActiveNow.Add($cid) }
    }

    Invoke-Paged -Action 'GetInvoices' -Container 'invoices' -Item 'invoice' -OnItem {
        param($i)
        Add-Bill -Cid "$($i.userid)" -Year (Get-YearFromDate ([string]$i.date))
    }

    if ($npClients.Count -le 0) { throw 'No delivered charity services found - refusing to write an empty metrics file.' }

    # --- 3. Per-year series (nonprofit clients only) ----------------------------
    $charityDomains = @($domainYears.Keys | Where-Object {
            $hit = $false
            foreach ($o in $domainOwner[$_]) { if ($npClients.Contains($o)) { $hit = $true } }
            $hit
        })
    # "Served" needs a delivered service beyond onboarding. An accepted
    # applicant that is still waiting is reported on its own.
    $servedClients = @($npClients | Where-Object { $clientSubstantive.ContainsKey($_) })
    if ($servedClients.Count -le 0) { throw 'No nonprofit has a delivered service - refusing to write an empty metrics file.' }
    $firstServed = @{}
    foreach ($cid in $servedClients) { $firstServed[$cid] = (@($clientSubstantive[$cid]) | Measure-Object -Minimum).Minimum }
    $firstYear = [int]($firstServed.Values | Measure-Object -Minimum).Minimum

    $years = [ordered]@{}
    $cum = 0
    for ($y = $firstYear; $y -le $currentYear; $y++) {
        $served = 0; $onb = 0; $new = 0; $bill = 0; $dom = 0
        foreach ($cid in $npClients) {
            if ($clientSubstantive.ContainsKey($cid) -and $clientSubstantive[$cid].Contains($y)) { $served++ }
            elseif ($clientServed[$cid].Contains($y)) { $onb++ }
            if ($firstServed.ContainsKey($cid) -and $firstServed[$cid] -eq $y) { $new++ }
            if ($billActivity.ContainsKey($cid) -and $billActivity[$cid].Contains($y)) { $bill++ }
        }
        foreach ($n in $charityDomains) { if ($domainYears[$n].Contains($y)) { $dom++ } }
        $cum += $new
        $years["$y"] = [ordered]@{
            servedNonprofit     = $served
            onboardingOnly      = $onb
            newNonprofit        = $new
            cumulativeNonprofit = $cum
            charityDomains      = $dom
            billingActive       = $bill
        }
    }

    $sortTally = { param($t) $o = [ordered]@{}; foreach ($k in ($t.Keys | Sort-Object)) { $o[$k] = [int]$t[$k] }; $o }

    $result = [ordered]@{
        schemaVersion  = 2
        generatedAt    = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
        runId          = "$env:GITHUB_RUN_ID"
        definition     = [ordered]@{
            served         = 'Distinct nonprofit clients with a delivered service or registered domain in force at any time during the year. Onboarding alone does not count'
            delivered      = 'Fraud and pending records never count. A cancelled record counts only when its order was accepted. For-profit clients and FFC-owned domains are excluded'
            charityDomains = 'Distinct registered domains owned by those nonprofits and in force at any time during the year'
            caveat         = 'WHMCS exposes no termination date, so an ended service is taken to run to its next-due or expiry date'
        }
        totals         = [ordered]@{
            services                          = $script:svcCount
            nonprofitClients                  = $npClients.Count
            nonprofitClientsServed            = $servedClients.Count
            nonprofitClientsActive            = @($servedClients | Where-Object { $clientActiveNow.Contains($_) }).Count
            deliveredDomainsOwnerNotNonprofit = @($domainYears.Keys | Where-Object { $charityDomains -notcontains $_ }).Count
            charityDomainsAllTime             = $charityDomains.Count
            charityDomainsActive              = @($charityDomains | Where-Object { $domainActiveNow.Contains($_) }).Count
        }
        serviceRecords = & $sortTally $serviceTally
        domainRecords  = & $sortTally $domainTally
        years          = $years
    }

    # --- TEMPORARY diagnostic: TOTALS ONLY. No client id, name or domain. ---
    $inv = @{}
    foreach ($row in (Get-Content -Raw 'sites-list/sites_list.json' | ConvertFrom-Json)) { $inv["$($row.Domain)".ToLowerInvariant()] = $row }
    function Get-SiteState {
        param($Doms)
        foreach ($x in @($Doms)) {
            if ($x -and $inv.ContainsKey($x) -and -not (Test-InternalDomain -Domain $x -InternalDomains $internalDomains)) {
                $v = $inv[$x]; $repo = if ("$($v.'Repo URL')" -match 'FFC-EX-') { 'with site repo' } else { 'no site repo' }
                return "$($v.'Site Health'), $repo"
            }
        }
        return 'no site in our inventory'
    }
    $t = @{}
    foreach ($cid in $npClients) {
        if (-not $clientServed[$cid].Contains($currentYear)) { continue }
        if ($clientSubstantive.ContainsKey($cid) -and $clientSubstantive[$cid].Contains($currentYear)) { continue }
        $mine = @($script:diagSvc | Where-Object { $_.Cid -eq $cid })
        $on = @($mine | Where-Object { $_.Class -eq 'onboarding' -and (Get-DeliveryVerdict -Status $_.Status -OrderStatus $_.Order) -eq 'counted' } | Sort-Object Reg)
        Add-Tally $t "waiting | track | product $((@($on | ForEach-Object { $_.Pid2 }) | Sort-Object -Unique) -join '+')"
        Add-Tally $t "waiting | accepted application dated | $(Get-YearFromDate $on[0].Reg)"
        $o = @($mine | Where-Object { $_.Class -ne 'onboarding' } | ForEach-Object { $_.Status } | Sort-Object -Unique) -join '+'
        Add-Tally $t "waiting | other service orders | $(if ($o) { $o } else { 'none' })"
        Add-Tally $t "waiting | website | $(Get-SiteState (@($mine | ForEach-Object { $_.Doms }) + @($script:diagDom[$cid])))"
        Add-Tally $t "waiting | served in an earlier year | $($clientSubstantive.ContainsKey($cid))"
    }
    $who = New-Object 'System.Collections.Generic.HashSet[string]'
    foreach ($x in $script:diagSvc) {
        if ($x.Class -ne 'supporting' -or $x.FP -or $npClients.Contains($x.Cid)) { continue }
        if ((Get-DeliveryVerdict -Status $x.Status -OrderStatus $x.Order) -ne 'counted') { continue }
        [void]$who.Add($x.Cid)
        Add-Tally $t "unproven | product | $($x.Pid2)"
        Add-Tally $t "unproven | status | $($x.Status)"
        Add-Tally $t "unproven | started | $(Get-YearFromDate $x.Reg)"
        $all = @($x.Doms) + @($script:diagDom[$x.Cid])
        Add-Tally $t "unproven | has a .org | $([bool](@($all | Where-Object { $_ -like '*.org' }).Count))"
        Add-Tally $t "unproven | website | $(Get-SiteState $all)"
    }
    $t['unproven | distinct customers | all'] = $who.Count
    foreach ($k in ($t.Keys | Sort-Object)) { Write-Host "TOTAL | $k | $($t[$k])" }

    $dir = Split-Path -Parent $OutputFile
    if (-not [string]::IsNullOrWhiteSpace($dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    $result | ConvertTo-Json -Depth 6 | Out-File -FilePath $OutputFile -Encoding utf8

    $lines = @(
        '## WHMCS served-per-year metrics (delivered services only, no PII)'
        ''
        "- Nonprofits served all-time: $($result.totals.nonprofitClientsServed); with something active now: $($result.totals.nonprofitClientsActive)"
        "- Charity domains active now: $($result.totals.charityDomainsActive)"
        ''
        '| Year | Served | Also accepted, onboarding only | New | Cumulative | Charity domains | Billing-active |'
        '| ---- | ------ | ------------------------------ | --- | ---------- | --------------- | -------------- |'
    )
    foreach ($y in $years.Keys) {
        $m = $years[$y]
        $lines += "| $y | $($m.servedNonprofit) | $($m.onboardingOnly) | $($m.newNonprofit) | $($m.cumulativeNonprofit) | $($m.charityDomains) | $($m.billingActive) |"
    }
    $lines += ''
    $lines += '| Record type | Outcome | Records |'
    $lines += '| ----------- | ------- | ------- |'
    foreach ($k in $result.serviceRecords.Keys) { $lines += "| service | $k | $($result.serviceRecords[$k]) |" }
    foreach ($k in $result.domainRecords.Keys) { $lines += "| domain | $k | $($result.domainRecords[$k]) |" }
    $lines += "| domain | delivered, owner not a nonprofit client | $($result.totals.deliveredDomainsOwnerNotNonprofit) |"
    $lines += ''

    if ($env:GITHUB_STEP_SUMMARY) {
        $lines -join "`n" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
    }
    $lines | ForEach-Object { Write-Host $_ }

    Write-Host ("Served matrix built: {0}-{1} -> {2}" -f $firstYear, $currentYear, $OutputFile)
    exit 0
}
catch {
    Write-Error $_
    exit 1
}
