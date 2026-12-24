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
        $y = (Get-Date).ToUniversalTime().Year
        $p = $y - 1
        $fixture = @{
            GetProducts        = @{ products = @{ product = @(
                        @{ pid = 1; gid = 6; name = '501c3 Onboarding'; groupname = 'Charity' }
                        @{ pid = 2; gid = 6; name = 'Nonprofit Hosting'; groupname = 'Charity' }
                        @{ pid = 9; gid = 3; name = 'Business Hosting'; groupname = 'Business' })
                }
            }
            GetClients         = @{ clients = @{ client = @(1..8 | ForEach-Object { @{ id = $_; groupid = $(if ($_ -eq 7) { 1 } else { 0 }) } }) } }
            GetOrders          = @{ orders = @{ order = @(
                        @{ id = 11; userid = 1; status = 'Active'; date = "$p-01-01" }
                        @{ id = 12; userid = 2; status = 'Fraud'; date = "$p-01-01" }
                        @{ id = 13; userid = 3; status = 'Pending'; date = "$p-01-01" }
                        @{ id = 14; userid = 4; status = 'Cancelled'; date = "$p-01-01" }
                        @{ id = 15; userid = 5; status = 'Active'; date = "$p-01-01" })
                }
            }
            GetClientsProducts = @{ products = @{ product = @(
                        @{ clientid = 1; pid = 2; orderid = 11; status = 'Active'; regdate = "$p-02-01"; nextduedate = '0000-00-00' }
                        @{ clientid = 2; pid = 1; orderid = 12; status = 'Fraud'; regdate = "$p-02-01"; nextduedate = "$y-02-01" }
                        @{ clientid = 3; pid = 1; orderid = 13; status = 'Pending'; regdate = "$p-02-01"; nextduedate = "$y-02-01" }
                        @{ clientid = 4; pid = 1; orderid = 14; status = 'Cancelled'; regdate = "$p-02-01"; nextduedate = "$y-02-01" }
                        @{ clientid = 5; pid = 2; orderid = 15; status = 'Cancelled'; regdate = "$p-02-01"; nextduedate = "$p-12-01" }
                        @{ clientid = 6; pid = 1; orderid = 16; status = 'Active'; regdate = "$y-02-01"; nextduedate = '0000-00-00' }
                        @{ clientid = 7; pid = 2; orderid = 17; status = 'Active'; regdate = "$p-02-01"; nextduedate = '0000-00-00' }
                        @{ clientid = 8; pid = 9; orderid = 18; status = 'Active'; regdate = "$p-02-01"; nextduedate = '0000-00-00' })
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
    $all.($Body.action)
}
'@ | Set-Content (Join-Path $dir 'whmcs-api-common.ps1')
        $script:Out = Join-Path $TestDrive 'out.json'
        $pwshExe = (Get-Process -Id $PID).Path
        $script:Log = & $pwshExe -NoProfile -File (Join-Path $dir 'whmcs-served-metrics.ps1') -OutputFile $script:Out -InternalDomainsPath (Join-Path $script:Root 'config/metrics-internal-domains.json') 2>&1 | Out-String
        $script:Exit = $LASTEXITCODE
        $script:R = if (Test-Path $script:Out) { Get-Content -Raw $script:Out | ConvertFrom-Json }
        $script:Y = "$y"; $script:P = "$p"
    }

    It 'succeeds' { $script:Exit | Should -Be 0 -Because $script:Log }
    It 'counts last year only the delivered services of nonprofits (clients 1 and 5)' {
        $script:R.years.($script:P).servedNonprofit | Should -Be 2
        $script:R.years.($script:P).newNonprofit | Should -Be 2
    }
    It 'drops the ended service this year and separates onboarding-only (client 6)' {
        $script:R.years.($script:Y).servedNonprofit | Should -Be 2
        $script:R.years.($script:Y).servedOnboardingOnly | Should -Be 1
    }
    It 'counts one charity domain: not the FFC, fraud, or business ones' {
        $script:R.years.($script:Y).charityDomains | Should -Be 1
        $script:R.totals.charityDomainsActive | Should -Be 1
    }
    It 'accounts for every service record exactly once' {
        $sum = ($script:R.serviceRecords.PSObject.Properties.Value | Measure-Object -Sum).Sum
        $sum | Should -Be $script:R.totals.services
        $script:R.totals.services | Should -Be 8
        $script:R.serviceRecords.'excluded-never-activated' | Should -Be 1
        $script:R.serviceRecords.'excluded-fraud' | Should -Be 1
        $script:R.serviceRecords.'excluded-pending' | Should -Be 1
    }
    It 'prints the result on one line and leaks no domain or client name' {
        $script:Log | Should -Match 'SERVED_METRICS_JSON \{'
        $script:Log | Should -Not -Match 'good\.org|business\.com'
    }
}
