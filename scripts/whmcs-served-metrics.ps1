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
#   - onboardingOnly       the part of servedNonprofit that rests on
#                          the accepted application alone: no
#                          domain, hosting, email or other service yet
#   - newNonprofit         nonprofits whose first delivered service was that year
#   - charityDomains       registered domains of nonprofits in force that year
#   - billingActive        event-dated comparison series, not for publication
# plus current totals, and a tally of every excluded record by reason.
#
# PRIVACY: aggregate integer counts and product-group names only; no client
# id, name or email is persisted or printed. The one list printed is the bare
# domains that accepted applicants asked for and that have no repository yet.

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
    [string]$SitesListPath = 'sites-list/sites_list.json',

    # Read support tickets and GitHub to report on accepted applicants with no
    # recorded service: who was helped, and who is still waiting for a site.
    [Parameter()]
    [switch]$SkipApplicants,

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
. (Join-Path $PSScriptRoot 'whmcs-applicants-common.ps1')
. (Join-Path $PSScriptRoot 'domain-repo-coverage-common.ps1')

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

    # Second proof that a customer is a nonprofit: we keep a site repository for
    # its domain and the inventory does not file that site as for-profit. Many
    # hosting customers never filed an onboarding order, so product alone misses them.
    $charitySiteDomains = New-Object 'System.Collections.Generic.HashSet[string]'
    foreach ($row in (Get-Content -Raw -Path $SitesListPath | ConvertFrom-Json)) {
        $rd = "$($row.Domain)".Trim().ToLowerInvariant() -replace '^www\.', ''
        if ("$($row.'Repo URL')" -match '/FFC-EX-' -and $row.Section -ne 'For-Profit' -and -not (Test-InternalDomain -Domain $rd -InternalDomains $internalDomains)) {
            [void]$charitySiteDomains.Add($rd)
        }
    }
    # Live charity sites we run or keep a repository for, one per organization
    # name (example.org and example.com are one). Same tests as the site's
    # refresh-impact.mjs, without its hand-confirmed list.
    $ourHosting = '^(GitHub Pages|Hostinger|HostPapa|Krystal\.io|InterServer( .*)?)$'
    $liveSites = @{}
    foreach ($row in (Get-Content -Raw -Path $SitesListPath | ConvertFrom-Json)) {
        $rd = ("$($row.Domain)".Trim().ToLowerInvariant() -replace '^www\.', '') -replace '/.*$', ''
        if ($row.'Site Health' -ne 'Live' -or @('For-Profit', 'Subdomain') -contains $row.Section) { continue }
        if ($row.'Left FFC' -or $row.'Is Staging' -or @('Fraud', 'Transferred Away') -contains $row.Status) { continue }
        if (Test-InternalDomain -Domain $rd -InternalDomains $internalDomains) { continue }
        $hasRepo = "$($row.'Repo URL')" -match '/FFC-EX-' -and $row.'Repo Archived' -ne 'Yes'
        if (-not $hasRepo -and "$($row.'Host Category')" -notmatch $ourHosting -and $row.'In WPMUDEV' -ne 'Yes') { continue }
        $liveSites[$rd] = Get-SiteLabel -Domain $rd
    }

    if ($charitySiteDomains.Count -le 0) { throw "No charity site repositories found in '$SitesListPath'." }

    # Client group 1 is WHMCS's native "For Profit Organization" label.
    $forProfitClients = New-Object 'System.Collections.Generic.HashSet[string]'
    $clientNameKey = @{}
    Invoke-Paged -Action 'GetClients' -Container 'clients' -Item 'client' -OnItem {
        param($c)
        $clientNameKey["$($c.id)"] = Get-NameKey -Name ([string]$c.companyname)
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
    $labelClients = @{}      # site label -> HashSet[clientid], any status
    $applicantLabels = @{}   # clientid -> HashSet[label] from the application's domain answers
    $applicantHosts = @{}    # clientid -> domains given on the application
    $applicantYear = @{}     # clientid -> first year of an accepted application
    $applicantOpen = New-Object 'System.Collections.Generic.HashSet[string]' # application still active
    function Add-Label {
        param([string]$Domain, [string]$Cid)
        $l = Get-SiteLabel -Domain $Domain
        if ([string]::IsNullOrWhiteSpace($l) -or [string]::IsNullOrWhiteSpace($Cid)) { return }
        if (-not $labelClients.ContainsKey($l)) { $labelClients[$l] = New-Object 'System.Collections.Generic.HashSet[string]' }
        [void]$labelClients[$l].Add($Cid)
    }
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

    Invoke-Paged -Action 'GetClientsProducts' -Container 'products' -Item 'product' -OnItem {
        param($s)
        $script:svcCount++
        Add-Label -Domain ([string]$s.domain) -Cid "$($s.clientid)"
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
            $script:supportingSpans += [PSCustomObject]@{ Cid = $cid; Span = $span; Active = ([string]$s.status -eq 'Active'); Domain = ("$($s.domain)".Trim().ToLowerInvariant() -replace '^www\.', '') }
            return
        }
        Add-Tally $serviceTally "counted-$class"
        [void]$npClients.Add($cid)
        if ($class -eq 'onboarding') {
            if (-not $applicantYear.ContainsKey($cid) -or $span.Start -lt $applicantYear[$cid]) { $applicantYear[$cid] = $span.Start }
            if ([string]$s.status -eq 'Active') { [void]$applicantOpen.Add($cid) }
            if (-not $applicantLabels.ContainsKey($cid)) { $applicantLabels[$cid] = New-Object 'System.Collections.Generic.HashSet[string]' }
            foreach ($f in (Get-WhmcsListFromResponse -Response $s -Container 'customfields' -Item 'customfield')) {
                if ("$($f.name) $($f.fieldname)" -notmatch 'domain|website') { continue }
                foreach ($h in (Get-HostnameList -Text ([string]$f.value))) {
                    [void]$applicantLabels[$cid].Add((Get-SiteLabel -Domain $h))
                    $applicantHosts[$cid] = @($applicantHosts[$cid]) + $h
                }
            }
        }
        if ($class -eq 'onboarding') {
            # Accepting an application is help in itself: FFC worked with the
            # charity to form and formalize. It counts in the year it happened,
            # not in every later year the record stays open.
            Add-Span -Map $clientServed -Key $cid -Span ([PSCustomObject]@{ Start = $span.Start; End = $span.Start })
            if ([string]$s.status -eq 'Active' -and $span.Start -eq $currentYear) { [void]$clientActiveNow.Add($cid) }
        }
        else { Add-Span -Map $clientServed -Key $cid -Span $span }
        if ($class -eq 'service') {
            Add-Span -Map $clientSubstantive -Key $cid -Span $span
            if ([string]$s.status -eq 'Active') { [void]$clientActiveNow.Add($cid) }
        }
    }

    Invoke-Paged -Action 'GetClientsDomains' -Container 'domains' -Item 'domain' -OnItem {
        param($d)
        $cid = "$($d.userid)"
        $name = if ($d.domainname) { [string]$d.domainname } else { [string]$d.domain }
        $name = $name.Trim().ToLowerInvariant()
        Add-Bill -Cid $cid -Year (Get-YearFromDate ([string]$d.regdate))
        Add-Label -Domain $name -Cid $cid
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

    foreach ($x in $supportingSpans) {
        if ($charitySiteDomains.Contains($x.Domain)) { [void]$npClients.Add($x.Cid) }
    }
    foreach ($n in $domainOwner.Keys) {
        if ($charitySiteDomains.Contains($n)) { foreach ($o in $domainOwner[$n]) { [void]$npClients.Add($o) } }
    }
    foreach ($x in $supportingSpans) {
        if (-not $npClients.Contains($x.Cid)) { Add-Tally $serviceTally 'excluded-supporting-product-not-a-known-nonprofit'; continue }
        Add-Tally $serviceTally 'counted-supporting'
        Add-Span -Map $clientServed -Key $x.Cid -Span $x.Span
        Add-Span -Map $clientSubstantive -Key $x.Cid -Span $x.Span
        if ($x.Active) { [void]$clientActiveNow.Add($x.Cid) }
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
    # "Served" is a delivered service, or an application accepted that year
    # (Clarke, 2026-12-24: accepted is the help). onboardingOnly is the part of
    # the served count that rests on the acceptance alone.
    $servedClients = @($npClients | Where-Object { $clientServed.ContainsKey($_) })
    if ($servedClients.Count -le 0) { throw 'No nonprofit has a delivered service - refusing to write an empty metrics file.' }
    $firstServed = @{}
    foreach ($cid in $servedClients) { $firstServed[$cid] = (@($clientServed[$cid]) | Measure-Object -Minimum).Minimum }
    $firstYear = [int]($firstServed.Values | Measure-Object -Minimum).Minimum

    $years = [ordered]@{}
    $cum = 0
    for ($y = $firstYear; $y -le $currentYear; $y++) {
        $served = 0; $onb = 0; $new = 0; $bill = 0; $dom = 0
        foreach ($cid in $npClients) {
            if ($clientServed.ContainsKey($cid) -and $clientServed[$cid].Contains($y)) {
                $served++
                if (-not ($clientSubstantive.ContainsKey($cid) -and $clientSubstantive[$cid].Contains($y))) { $onb++ }
            }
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

    # Charities with a live site whose customer record is missing, or shows
    # nothing active. The site is the proof of service, but it carries no start
    # date, so it can be counted for today and this year, never for a past year.
    $siteOnlyNow = New-Object 'System.Collections.Generic.HashSet[string]'
    $siteOnlyYear = New-Object 'System.Collections.Generic.HashSet[string]'
    foreach ($l in $liveSites.Values) {
        $activeOwner = $false
        $yearOwner = $false
        $forProfitOwner = $false
        if ($labelClients.ContainsKey($l)) {
            foreach ($o in $labelClients[$l]) {
                if ($forProfitClients.Contains($o)) { $forProfitOwner = $true }
                if ($npClients.Contains($o)) {
                    if ($clientActiveNow.Contains($o)) { $activeOwner = $true }
                    if ($clientServed.ContainsKey($o) -and $clientServed[$o].Contains($currentYear)) { $yearOwner = $true }
                }
            }
        }
        if ($forProfitOwner) { continue }
        if (-not $activeOwner) { [void]$siteOnlyNow.Add($l) }
        if (-not $yearOwner) { [void]$siteOnlyYear.Add($l) }
    }
    $activeCustomers = @($servedClients | Where-Object { $clientActiveNow.Contains($_) }).Count

    # Accepted applicants with no recorded service. Two questions: did we help
    # them anyway, and do they still need a site?
    $applicants = [ordered]@{}
    $applicantYears = [ordered]@{}
    if (-not $SkipApplicants) {
        $repoLabels = @{}
        $repoDomains = Get-FfcSiteRepoDomain
        foreach ($d in $repoDomains.Keys) { if ($repoDomains[$d] -eq 'live') { $repoLabels[(Get-SiteLabel -Domain $d)] = $true } }
        $repoKeys = @{}
        foreach ($l in $repoLabels.Keys) { $repoKeys[($l -replace '[^a-z0-9]', '' -replace '^the', '')] = $l }
        $liveLabels = @($liveSites.Values)

        $talk = @{}       # clientid -> HashSet[int] years staff wrote in a two-way ticket
        $staffOnly = New-Object 'System.Collections.Generic.HashSet[string]'
        $ticketIds = New-Object 'System.Collections.Generic.List[object]'
        Invoke-Paged -Action 'GetTickets' -Container 'tickets' -Item 'ticket' -OnItem {
            param($t)
            if ($npClients.Contains("$($t.userid)")) { $ticketIds.Add([PSCustomObject]@{ Id = "$($t.id)"; Cid = "$($t.userid)" }) }
        }
        $unread = 0
        foreach ($t in $ticketIds) {
            $b = New-Body 'GetTicket'
            $b.ticketid = $t.Id
            try { $h = Get-TicketHelpEntry -Ticket (Invoke-WhmcsGet -ApiUrl $api -Body $b) }
            catch { $unread++; continue }
            if ($h.StaffYears.Count -le 0) { continue }
            if (-not $h.ClientWrote) { [void]$staffOnly.Add($t.Cid); continue }
            if (-not $talk.ContainsKey($t.Cid)) { $talk[$t.Cid] = New-Object 'System.Collections.Generic.HashSet[int]' }
            foreach ($hy in $h.StaffYears) { [void]$talk[$t.Cid].Add($hy) }
        }

        $labelsByClient = @{}
        foreach ($l in $labelClients.Keys) { foreach ($o in $labelClients[$l]) { $labelsByClient[$o] = @($labelsByClient[$o]) + $l } }
        $script:backlogDomains = New-Object 'System.Collections.Generic.HashSet[string]'
        foreach ($k in 'accepted, no recorded service', 'site repository, matched by domain', 'site repository, matched by name only', 'site repository and site is live',
            'no repository, application open (build backlog)', 'no repository, application closed',
            'helped: two-way support conversation', 'staff wrote, applicant did not reply', 'no staff message on record',
            'backlog, two-way support conversation', 'backlog, gave a domain') { $applicants[$k] = 0 }
        $backlogYears = @{}
        foreach ($cid in $npClients) {
            if ($clientSubstantive.ContainsKey($cid)) { continue }
            $applicants['accepted, no recorded service']++
            $labels = @(@($labelsByClient[$cid]) + @($applicantLabels[$cid]) | Where-Object { $_ })
            $match = @($labels | Where-Object { $repoLabels.ContainsKey($_) }) | Select-Object -First 1
            if ($match) { $applicants['site repository, matched by domain']++ }
            elseif ($clientNameKey[$cid] -and $repoKeys.ContainsKey($clientNameKey[$cid])) {
                $match = $repoKeys[$clientNameKey[$cid]]
                $applicants['site repository, matched by name only']++
            }
            $talked = $talk.ContainsKey($cid)
            if ($talked) { $applicants['helped: two-way support conversation']++ }
            elseif ($staffOnly.Contains($cid)) { $applicants['staff wrote, applicant did not reply']++ }
            else { $applicants['no staff message on record']++ }
            if ($match) { if ($liveLabels -contains $match) { $applicants['site repository and site is live']++ }; continue }
            if (-not $applicantOpen.Contains($cid)) { $applicants['no repository, application closed']++; continue }
            $applicants['no repository, application open (build backlog)']++
            if ($talked) { $applicants['backlog, two-way support conversation']++ }
            if ($labels.Count -gt 0) { $applicants['backlog, gave a domain']++ }
            foreach ($h in @($applicantHosts[$cid] | Where-Object { $_ })) { [void]$backlogDomains.Add($h) }
            $by = "$($applicantYear[$cid])"
            $backlogYears[$by] = 1 + [int]$backlogYears[$by]
        }
        foreach ($k in ($backlogYears.Keys | Sort-Object)) { $applicants["backlog accepted in $k"] = $backlogYears[$k] }
        $applicants['tickets read'] = $ticketIds.Count - $unread
        $applicants['tickets that could not be read'] = $unread

        # Per year: application help that the served count above does not hold.
        for ($y = $firstYear; $y -le $currentYear; $y++) {
            $extra = 0; $acceptedOnly = 0
            foreach ($cid in $npClients) {
                if ($clientSubstantive.ContainsKey($cid) -and $clientSubstantive[$cid].Contains($y)) { continue }
                if ($talk.ContainsKey($cid) -and $talk[$cid].Contains($y)) { $extra++ }
                elseif ($applicantYear.ContainsKey($cid) -and $applicantYear[$cid] -eq $y) { $acceptedOnly++ }
            }
            $applicantYears["$y"] = [ordered]@{ helpedNotServed = $extra; acceptedNoConversation = $acceptedOnly }
        }
    }

    # What is still left out for lack of proof, as totals a person can judge.
    $unproven = @{}
    $unprovenOwners = New-Object 'System.Collections.Generic.HashSet[string]'
    foreach ($n in $domainYears.Keys) {
        if ($charityDomains -contains $n) { continue }
        foreach ($o in $domainOwner[$n]) { [void]$unprovenOwners.Add($o) }
        $state = if ($domainActiveNow.Contains($n)) { 'active' } else { 'ended' }
        $tld = if ($n -like '*.org') { '.org' } else { 'other' }
        Add-Tally $unproven "$state $tld"
    }

    $sortTally = { param($t) $o = [ordered]@{}; foreach ($k in ($t.Keys | Sort-Object)) { $o[$k] = [int]$t[$k] }; $o }

    $result = [ordered]@{
        schemaVersion   = 2
        generatedAt     = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
        runId           = "$env:GITHUB_RUN_ID"
        definition      = [ordered]@{
            served         = 'Distinct nonprofit clients with a delivered service or registered domain in force at any time during the year, or an application accepted during it'
            delivered      = 'Fraud and pending records never count. A cancelled record counts only when its order was accepted. For-profit clients and FFC-owned domains are excluded'
            charityDomains = 'Distinct registered domains owned by those nonprofits and in force at any time during the year'
            caveat         = 'WHMCS exposes no termination date, so an ended service is taken to run to its next-due or expiry date'
        }
        totals          = [ordered]@{
            services                          = $script:svcCount
            nonprofitClients                  = $npClients.Count
            nonprofitClientsServed            = $servedClients.Count
            nonprofitClientsActive            = @($servedClients | Where-Object { $clientActiveNow.Contains($_) }).Count
            deliveredDomainsOwnerNotNonprofit = @($domainYears.Keys | Where-Object { $charityDomains -notcontains $_ }).Count
            liveCharitySites                  = @($liveSites.Values | Sort-Object -Unique).Count
            siteOnlyActiveNow                 = $siteOnlyNow.Count
            siteOnlyThisYear                  = $siteOnlyYear.Count
            charitiesSupportedNow             = $activeCustomers + $siteOnlyNow.Count
            unprovenDomainOwners              = $unprovenOwners.Count
            charityDomainsAllTime             = $charityDomains.Count
            charityDomainsActive              = @($charityDomains | Where-Object { $domainActiveNow.Contains($_) }).Count
        }
        serviceRecords  = & $sortTally $serviceTally
        domainRecords   = & $sortTally $domainTally
        unprovenDomains = & $sortTally $unproven
        applicants      = $applicants
        applicantYears  = $applicantYears
        years           = $years
    }

    $dir = Split-Path -Parent $OutputFile
    if (-not [string]::IsNullOrWhiteSpace($dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    $result | ConvertTo-Json -Depth 6 | Out-File -FilePath $OutputFile -Encoding utf8

    $lines = @(
        '## WHMCS served-per-year metrics (delivered services only, no PII)'
        ''
        "- Nonprofits served all-time: $($result.totals.nonprofitClientsServed); with something active now: $($result.totals.nonprofitClientsActive)"
        "- Charities supported today: $($result.totals.charitiesSupportedNow) (customers above, plus $($result.totals.siteOnlyActiveNow) with a live site and no active customer record)"
        "- Live-site charities to add to this year's served count: $($result.totals.siteOnlyThisYear) (of $($result.totals.liveCharitySites) organizations with a live site)"
        "- Charity domains active now: $($result.totals.charityDomainsActive)"
        ''
        '| Year | Served | Of these, application accepted only | New | Cumulative | Charity domains | Billing-active |'
        '| ---- | ------ | ---------------------------------- | --- | ---------- | --------------- | -------------- |'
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
    foreach ($k in $result.unprovenDomains.Keys) { $lines += "| domain, owner not shown to be a nonprofit | $k | $($result.unprovenDomains[$k]) |" }
    $lines += "| owners of those domains | distinct | $($result.totals.unprovenDomainOwners) |"
    $lines += "| domain | delivered, owner not a nonprofit client | $($result.totals.deliveredDomainsOwnerNotNonprofit) |"
    $lines += ''
    if ($applicants.Count -gt 0) {
        $lines += '| Accepted applicants with no recorded service | Charities |'
        $lines += '| -------------------------------------------- | --------- |'
        foreach ($k in $applicants.Keys) { $lines += "| $k | $($applicants[$k]) |" }
        $lines += ''
        $lines += '| Year | Helped in a support conversation, not in the served count | Application accepted, no conversation on record |'
        $lines += '| ---- | --------------------------------------------------------- | ----------------------------------------------- |'
        foreach ($y in $applicantYears.Keys) { $lines += "| $y | $($applicantYears[$y].helpedNotServed) | $($applicantYears[$y].acceptedNoConversation) |" }
        $lines += ''
    }

    if ($env:GITHUB_STEP_SUMMARY) {
        $lines -join "`n" | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
    }
    $lines | ForEach-Object { Write-Host $_ }
    # The names the missing repositories would take, for workflow 732. Bare
    # domains, sorted, tied to no client; the pipeline already publishes these.
    if (-not $SkipApplicants) { Write-Host "BACKLOG_DOMAINS $(@($backlogDomains | Sort-Object) -join ' ')" }

    Write-Host ("Served matrix built: {0}-{1} -> {2}" -f $firstYear, $currentYear, $OutputFile)
    exit 0
}
catch {
    Write-Error $_
    exit 1
}
