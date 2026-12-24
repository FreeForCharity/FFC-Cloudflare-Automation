# Tests for the "delivered only" counting rules behind workflow 220.
#
# WHY: 220 counted every WHMCS record from its regdate, whatever its status.
# Fraud orders, unanswered applications and cancelled signups were published on
# freeforcharity.org and Candid as nonprofits served, and domains owned by
# for-profit clients as charity domains. The end-to-end case runs the real
# script against a stubbed API, so reverting any one exclusion changes a number.

BeforeAll {
    $script:Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
    . (Join-Path $script:Root 'scripts/whmcs-metrics-common.ps1')
}

Describe 'Get-DeliveryVerdict' {
    It '<Status> with a <Order> order is <Expected>' -ForEach @(
        @{ Status = 'Active'; Order = 'Active'; Expected = 'counted' }
        @{ Status = 'Active'; Order = ''; Expected = 'counted' }
        @{ Status = 'Terminated'; Order = 'Active'; Expected = 'counted' }
        @{ Status = 'Expired'; Order = 'Cancelled'; Expected = 'counted' }
        @{ Status = 'Transferred Away'; Order = ''; Expected = 'counted' }
        @{ Status = 'Cancelled'; Order = 'Active'; Expected = 'counted' }
        @{ Status = 'Cancelled'; Order = 'Cancelled'; Expected = 'excluded-never-activated' }
        @{ Status = 'Cancelled'; Order = ''; Expected = 'excluded-never-activated' }
        @{ Status = 'Cancelled'; Order = 'Fraud'; Expected = 'excluded-fraud' }
        @{ Status = 'Fraud'; Order = 'Active'; Expected = 'excluded-fraud' }
        @{ Status = 'Pending'; Order = 'Pending'; Expected = 'excluded-pending' }
        @{ Status = 'Pending Transfer'; Order = 'Active'; Expected = 'excluded-pending' }
        @{ Status = 'Brand New Status'; Order = 'Active'; Expected = 'excluded-unknown-status' }
        @{ Status = $null; Order = $null; Expected = 'excluded-unknown-status' }
    ) {
        Get-DeliveryVerdict -Status $Status -OrderStatus $Order | Should -Be $Expected
    }
}

Describe 'Get-ServiceSpanYears' {
    It 'runs an active record through the current year' {
        $s = Get-ServiceSpanYears -Status 'Active' -StartDate '2023-05-01' -EndDate '2024-05-01' -CurrentYear 2026
        $s.Start | Should -Be 2023
        $s.End | Should -Be 2026
    }
    It 'ends an ended record at its end date' {
        (Get-ServiceSpanYears -Status 'Terminated' -StartDate '2023-05-01' -EndDate '2024-05-01' -CurrentYear 2026).End | Should -Be 2024
    }
    It 'floors a zero end date at the start and caps a future one' {
        (Get-ServiceSpanYears -Status 'Cancelled' -StartDate '2025-05-01' -EndDate '0000-00-00' -CurrentYear 2026).End | Should -Be 2025
        (Get-ServiceSpanYears -Status 'Expired' -StartDate '2025-05-01' -EndDate '2030-01-01' -CurrentYear 2026).End | Should -Be 2026
    }
    It 'returns null without a usable start date' -ForEach @('', '0000-00-00', '2031-01-01') {
        Get-ServiceSpanYears -Status 'Active' -StartDate $_ -EndDate '' -CurrentYear 2026 | Should -BeNullOrEmpty
    }
}

Describe 'Get-SiteLabel' {
    It '<Domain> -> <Expected>' -ForEach @(
        @{ Domain = 'www.example.org'; Expected = 'example' }
        @{ Domain = 'https://shop.example.com/x'; Expected = 'example' }
        @{ Domain = 'example.org.au'; Expected = 'example' }
        @{ Domain = ''; Expected = '' }
    ) {
        Get-SiteLabel -Domain $Domain | Should -Be $Expected
    }
}

Describe 'Applicant matching' {
    BeforeAll { . (Join-Path $script:Root 'scripts/whmcs-applicants-common.ps1') }
    It 'reads the site from an answer and skips mailboxes and social pages' {
        Get-HostnameList -Text 'Visit https://www.example.org/x, facebook.com/y, me@other.org' | Should -Be 'example.org'
    }
    It 'reduces a legal name to the form used in a domain' {
        Get-NameKey -Name 'The Example Group, Inc.' | Should -Be 'examplegroup'
        Get-NameKey -Name 'ABC' | Should -Be ''
    }
}

Describe 'Test-InternalDomain' {
    It '<Domain> -> <Expected>' -ForEach @(
        @{ Domain = 'ffcadmin.org'; Expected = $true }
        @{ Domain = 'Staging.FFCadmin.org'; Expected = $true }
        @{ Domain = 'notffcadmin.org'; Expected = $false }
        @{ Domain = ''; Expected = $false }
    ) {
        Test-InternalDomain -Domain $Domain -InternalDomains @('ffcadmin.org') | Should -Be $Expected
    }
}

Describe 'whmcs-served-metrics.ps1 end to end against a stubbed API' {
    BeforeAll {
        $dir = Join-Path $TestDrive 'scripts'
        New-Item -ItemType Directory -Path $dir | Out-Null
        Copy-Item (Join-Path $script:Root 'scripts/whmcs-served-metrics.ps1') $dir
        Copy-Item (Join-Path $script:Root 'scripts/whmcs-metrics-common.ps1') $dir
        Copy-Item (Join-Path $script:Root 'scripts/whmcs-applicants-common.ps1') $dir
        # Stands in for GitHub: two site repositories.
        "function Get-FfcSiteRepoDomain { @{ 'applied.org' = 'live'; 'sitecharity.org' = 'live' } }" | Set-Content (Join-Path $dir 'domain-repo-coverage-common.ps1')
        $y = (Get-Date).ToUniversalTime().Year
        $p = $y - 1
        $fixture = @{
            GetProducts        = @{ products = @{ product = @(
                        # Real product ids: 33 onboarding, 6 service, 24 supporting,
                        # 9 excluded. All share a group, as in WHMCS today.
                        @{ pid = 33; gid = 12; name = 'Onboarding' }
                        @{ pid = 6; gid = 12; name = 'Charity hosting' }
                        @{ pid = 24; gid = 12; name = 'Premium hosting' }
                        @{ pid = 9; gid = 12; name = 'Business hosting' })
                }
            }
            GetClients         = @{ clients = @{ client = @(1..13 | ForEach-Object { @{ id = $_; groupid = $(if ($_ -eq 7) { 1 } else { 0 }); companyname = $(if ($_ -eq 12) { 'The Applied, Inc.' } else { "Org $_" }) } }) } }
            GetOrders          = @{ orders = @{ order = @(
                        @{ id = 11; userid = 1; status = 'Active'; date = "$p-01-01" }
                        @{ id = 12; userid = 2; status = 'Fraud'; date = "$p-01-01" }
                        @{ id = 13; userid = 3; status = 'Pending'; date = "$p-01-01" }
                        @{ id = 14; userid = 4; status = 'Cancelled'; date = "$p-01-01" }
                        @{ id = 24; userid = 13; status = 'Active'; date = "$y-01-01" }
                        @{ id = 15; userid = 5; status = 'Active'; date = "$p-01-01" })
                }
            }
            GetClientsProducts = @{ products = @{ product = @(
                        @{ clientid = 1; pid = 6; orderid = 11; status = 'Active'; regdate = "$p-02-01"; nextduedate = '0000-00-00' }
                        @{ clientid = 2; pid = 33; orderid = 12; status = 'Fraud'; regdate = "$p-02-01"; nextduedate = "$y-02-01" }
                        @{ clientid = 3; pid = 33; orderid = 13; status = 'Pending'; regdate = "$p-02-01"; nextduedate = "$y-02-01" }
                        @{ clientid = 4; pid = 33; orderid = 14; status = 'Cancelled'; regdate = "$p-02-01"; nextduedate = "$y-02-01" }
                        @{ clientid = 5; pid = 6; orderid = 15; status = 'Cancelled'; regdate = "$p-02-01"; nextduedate = "$p-12-01" }
                        @{ clientid = 6; pid = 33; orderid = 16; status = 'Active'; regdate = "$y-02-01"; nextduedate = '0000-00-00' }
                        @{ clientid = 12; pid = 33; orderid = 23; status = 'Active'; regdate = "$y-02-01"; nextduedate = '0000-00-00'
                            customfields = @{ customfield = @(@{ name = 'What is your current/desired domain name?'; value = 'https://www.applied.org or me@gmail.com' }) }
                        }
                        @{ clientid = 13; pid = 33; orderid = 24; status = 'Cancelled'; regdate = "$y-02-01"; nextduedate = '0000-00-00' }
                        @{ clientid = 7; pid = 6; orderid = 17; status = 'Active'; regdate = "$p-02-01"; nextduedate = '0000-00-00' }
                        @{ clientid = 8; pid = 9; orderid = 18; status = 'Active'; regdate = "$p-02-01"; nextduedate = '0000-00-00' }
                        @{ clientid = 9; pid = 24; orderid = 19; status = 'Active'; regdate = "$p-02-01"; nextduedate = '0000-00-00'; domain = 'shop.com' }
                        @{ clientid = 11; pid = 24; orderid = 22; status = 'Active'; regdate = "$p-02-01"; nextduedate = '0000-00-00'; domain = 'www.sitecharity.org' }
                        @{ clientid = 10; pid = 24; orderid = 20; status = 'Active'; regdate = "$p-02-01"; nextduedate = '0000-00-00' }
                        @{ clientid = 10; pid = 33; orderid = 21; status = 'Active'; regdate = "$y-02-01"; nextduedate = '0000-00-00' })
                }
            }
            GetClientsDomains  = @{ domains = @{ domain = @(
                        @{ userid = 1; orderid = 11; domainname = 'good.org'; status = 'Active'; regdate = "$p-02-01"; expirydate = "$y-12-31" }
                        @{ userid = 1; orderid = 11; domainname = 'ffcadmin.org'; status = 'Active'; regdate = "$p-02-01"; expirydate = "$y-12-31" }
                        @{ userid = 1; orderid = 12; domainname = 'fraud.org'; status = 'Fraud'; regdate = "$p-02-01"; expirydate = "$y-12-31" }
                        @{ userid = 7; orderid = 17; domainname = 'business.com'; status = 'Active'; regdate = "$p-02-01"; expirydate = "$y-12-31" }
                        @{ userid = 8; orderid = 18; domainname = 'other.com'; status = 'Active'; regdate = "$p-02-01"; expirydate = "$y-12-31" })
                }
            }
            GetInvoices        = @{ invoices = @{ invoice = @() } }
            # Client 6 was helped in a conversation; 12 was written to and never answered.
            GetTickets         = @{ tickets = @{ ticket = @(@{ id = 1; userid = 6 }, @{ id = 2; userid = 12 }, @{ id = 3; userid = 7 }) } }
            'GetTicket-1'      = @{ replies = @{ reply = @(
                        @{ date = "$y-03-01 09:00:00"; admin = ''; message = 'secret-text' }
                        @{ date = "$y-03-02 09:00:00"; admin = 'Staff'; message = 'x' }
                        @{ date = "$y-03-03 09:00:00"; admin = ''; message = 'x' })
                }
            }
            'GetTicket-2'      = @{ replies = @{ reply = @(@{ date = "$y-03-01 09:00:00"; admin = '' }, @{ date = "$y-03-02 09:00:00"; admin = 'Staff' }) } }
        }
        $fixture | ConvertTo-Json -Depth 8 | Set-Content (Join-Path $dir 'fixture.json')
        # Stands in for the API helpers; everything else is the shipped code.
        @'
function Resolve-WhmcsApiUrl { param($ApiUrlParam) 'https://stub.invalid' }
function Resolve-WhmcsCredentials { param($IdentifierParam, $SecretParam, $CredentialsJsonParam) @{ Identifier = 'x'; Secret = 'x' } }
function Resolve-WhmcsAccessKey { param($AccessKeyParam) '' }
function Invoke-WhmcsApi {
    param($ApiUrl, $Body)
    $all = Get-Content -Raw (Join-Path $PSScriptRoot 'fixture.json') | ConvertFrom-Json
    if ([int]$Body.limitstart -gt 0) { return [pscustomobject]@{} }
    if ($Body.action -eq 'GetTicket') { return $all."GetTicket-$($Body.ticketid)" }
    $all.($Body.action)
}
'@ | Set-Content (Join-Path $dir 'whmcs-api-common.ps1')
        $script:Out = Join-Path $TestDrive 'out.json'
        $pwshExe = (Get-Process -Id $PID).Path
        $cfg = Join-Path $script:Root 'config'
        # sitecharity.org has a charity site repo; shop.com's repo is for-profit.
        $sitesFile = Join-Path $dir 'sites.json'
        ConvertTo-Json @(
            @{ Domain = 'sitecharity.org'; Section = 'Active'; 'Repo URL' = 'https://github.com/FreeForCharity/FFC-EX-sitecharity.org' }
            @{ Domain = 'orphan.org'; Section = 'Active'; 'Site Health' = 'Live'; 'Host Category' = 'Hostinger' }
            @{ Domain = 'www.orphan.com'; Section = 'Active'; 'Site Health' = 'Live'; 'Host Category' = 'Hostinger' }
            @{ Domain = 'good.org'; Section = 'Active'; 'Site Health' = 'Live'; 'Host Category' = 'GitHub Pages' }
            @{ Domain = 'parked.org'; Section = 'Active'; 'Site Health' = 'Live'; 'Host Category' = 'Unresolved/Parked' }
            @{ Domain = 'business.com'; Section = 'Active'; 'Site Health' = 'Live'; 'Host Category' = 'Hostinger' }
            @{ Domain = 'shop.com'; Section = 'For-Profit'; 'Repo URL' = 'https://github.com/FreeForCharity/FFC-EX-shop.com' }
        ) | Set-Content $sitesFile
        $common = @('-NoProfile', '-File', (Join-Path $dir 'whmcs-served-metrics.ps1'), '-InternalDomainsPath', (Join-Path $cfg 'metrics-internal-domains.json'), '-SitesListPath', $sitesFile)
        $script:Log = & $pwshExe @common -OutputFile $script:Out -ProductsPath (Join-Path $cfg 'metrics-charity-products.json') 2>&1 | Out-String
        $script:Exit = $LASTEXITCODE
        # The same run with one product missing from the classification.
        $partial = Get-Content -Raw (Join-Path $cfg 'metrics-charity-products.json') | ConvertFrom-Json
        $partial.products.PSObject.Properties.Remove('24')
        $partial | ConvertTo-Json -Depth 5 | Set-Content (Join-Path $dir 'partial.json')
        $script:PartialOut = Join-Path $TestDrive 'partial-out.json'
        $script:PartialLog = & $pwshExe @common -OutputFile $script:PartialOut -ProductsPath (Join-Path $dir 'partial.json') 2>&1 | Out-String
        $script:PartialExit = $LASTEXITCODE
        $script:R = if (Test-Path $script:Out) { Get-Content -Raw $script:Out | ConvertFrom-Json }
        $script:Y = "$y"; $script:P = "$p"
    }

    It 'succeeds' { $script:Exit | Should -Be 0 -Because $script:Log }
    It 'counts last year only the delivered services of nonprofits (clients 1, 5, 10 and 11)' {
        $script:R.years.($script:P).servedNonprofit | Should -Be 4
        $script:R.years.($script:P).newNonprofit | Should -Be 4
    }
    It 'drops the ended service and counts an application accepted this year (clients 6, 12 and 13)' {
        $script:R.years.($script:Y).servedNonprofit | Should -Be 6
        $script:R.years.($script:Y).onboardingOnly | Should -Be 3
        $script:R.years.($script:Y).newNonprofit | Should -Be 3
    }
    It 'counts a supporting product only for a known nonprofit (10 by product, 11 by its site repo, not 9)' {
        $script:R.serviceRecords.'counted-supporting' | Should -Be 2
        $script:R.serviceRecords.'excluded-supporting-product-not-a-known-nonprofit' | Should -Be 1
    }
    It 'stops, and writes nothing, when a product is not classified' {
        $script:PartialExit | Should -Be 1
        Test-Path $script:PartialOut | Should -Be $false
        $script:PartialLog | Should -Match 'Unclassified WHMCS products: 24'
    }
    It 'counts one charity domain: not the FFC, fraud, or business ones' {
        $script:R.years.($script:Y).charityDomains | Should -Be 1
        $script:R.totals.charityDomainsActive | Should -Be 1
    }
    It 'adds a live charity site with no customer record once, and nothing else' {
        # orphan.org and orphan.com are one charity; good.org has a customer;
        # parked.org has no hosting of ours; business.com is a for-profit client.
        $script:R.totals.siteOnlyActiveNow | Should -Be 1
        $script:R.totals.siteOnlyThisYear | Should -Be 1
        $script:R.totals.charitiesSupportedNow | Should -Be ($script:R.totals.nonprofitClientsActive + 1)
    }
    It 'sorts accepted applicants into helped, matched to a repository, and backlog' {
        $a = $script:R.applicants
        $a.'accepted, no recorded service' | Should -Be 3
        $a.'site repository, matched by domain' | Should -Be 1
        $a.'helped: two-way support conversation' | Should -Be 1
        $a.'staff wrote, applicant did not reply' | Should -Be 1
        $a.'no staff message on record' | Should -Be 1
        $a.'no repository, application open (build backlog)' | Should -Be 1
        $a.'no repository, application closed' | Should -Be 1
        $a.'tickets read' | Should -Be 2
        $script:R.applicantYears.($script:Y).helpedNotServed | Should -Be 1
        $script:R.applicantYears.($script:Y).acceptedNoConversation | Should -Be 2
        # applied.org has a repository, so it is not on the missing list either.
        $script:Log | Should -Not -Match 'secret-text|applied\.org|The Applied'
    }
    It 'accounts for every service record exactly once' {
        $sum = ($script:R.serviceRecords.PSObject.Properties.Value | Measure-Object -Sum).Sum
        $sum | Should -Be $script:R.totals.services
        $script:R.totals.services | Should -Be 14
        $script:R.serviceRecords.'excluded-never-activated' | Should -Be 1
        $script:R.serviceRecords.'excluded-fraud' | Should -Be 1
        $script:R.serviceRecords.'excluded-pending' | Should -Be 1
    }
    It 'keeps the JSON result out of the log and leaks no domain or client name' {
        $script:Log | Should -Not -Match 'schemaVersion'
        $script:Log | Should -Not -Match 'good\.org|business\.com'
    }
}
