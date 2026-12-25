#requires -Modules @{ ModuleName = 'Pester'; ModuleVersion = '5.0.0' }
<#
    Unit tests for the pure parts of scripts/whmcs-application-refill-request.ps1
    (workflow 708's read step): which onboarding service it reads, and that
    only site-content inputs reach the refill. No WHMCS call.

    Run: Invoke-Pester tests/whmcs-application-refill-request.Tests.ps1
#>

BeforeAll {
    . (Join-Path $PSScriptRoot '..' 'scripts' 'whmcs-application-refill-request.ps1') -ClientId 1 -RequestFile 'unused.json'
}

Describe 'Select-RefillService' {
    It 'takes the newest live onboarding service and skips cancelled ones and other products' {
        $svcs = @(
            [pscustomobject]@{ id = '10'; pid = '33'; status = 'Cancelled' },
            [pscustomobject]@{ id = '12'; pid = '16'; status = 'Active' },
            [pscustomobject]@{ id = '11'; pid = '33'; status = 'Pending' },
            [pscustomobject]@{ id = '13'; pid = '5'; status = 'Active' }
        )
        (Select-RefillService -Services $svcs).id | Should -Be '12'
    }

    It 'returns nothing when the client has no live application' {
        $svcs = @([pscustomobject]@{ id = '10'; pid = '33'; status = 'Fraud' })
        Select-RefillService -Services $svcs | Should -BeNullOrEmpty
    }
}

Describe 'ConvertTo-RefillRequest' {
    It 'keeps the site content and drops the inputs that steer a new build' {
        $build = [ordered]@{
            ok     = $true
            domain = 'riverbendpantry.org'
            inputs = [ordered]@{
                domain                        = 'riverbendpantry.org'
                dry_run                       = 'false'
                skip_dns                      = 'true'
                template_repo                 = 'FreeForCharity/FFC-IN-FFC_Single_Page_Template'
                charity_name                  = 'Riverbend Food Pantry'
                footer_email                  = 'info@riverbendpantry.org'
                leadership_lines              = "Jane Doe | Board President"
                technical_poc_github_username = 'riverbend-web'
                requester_github_username     = 'riverbend-web'
                current_website_url           = 'https://riverbend.example.org/'
                site_json                     = '{"tagline":"Food for every family"}'
                volunteer_url                 = ''
            }
        }
        $r = ConvertTo-RefillRequest -Build $build -ClientIdValue '517' -ProductPid 33
        $r.domain | Should -Be 'riverbendpantry.org'
        $r.charityName | Should -Be 'Riverbend Food Pantry'
        @($r.inputs.Keys) | Should -Be @('charity_name', 'footer_email', 'leadership_lines', 'site_json')
    }
}

Describe 'ConvertTo-RefillRequest text' {
    It 'turns HTML-escaped answers back into text and keeps site_json valid' {
        $b = [ordered]@{ domain = 'x.org'; inputs = [ordered]@{ charity_name = 'Bowie&#039;s Blessings &amp; Co'; site_json = '{"tagline":"We&#039;re here &quot;now&quot;"}' } }
        $r = ConvertTo-RefillRequest -Build $b -ClientIdValue '1' -ProductPid 33
        $r.charityName | Should -Be "Bowie's Blessings & Co"
        ($r.inputs.site_json | ConvertFrom-Json).tagline | Should -Be 'We''re here &quot;now&quot;'
    }
}

Describe 'Protect-RefillCharityName' {
    BeforeAll {
        function New-Request { param($Name) [ordered]@{ charityName = $Name; inputs = [ordered]@{ charity_name = $Name; mission = 'm' } } }
    }
    It 'never lets the applicant''s own name become the site''s name' {
        $r = Protect-RefillCharityName -Request (New-Request 'jane  Roe') -ApplicantName 'Jane Roe'
        $r.nameCheck | Should -Be 'applicant'
        $r.inputs.Contains('charity_name') | Should -Be $false
        $r.charityName | Should -Be ''
        $r.inputs.mission | Should -Be 'm'
    }
    It 'keeps an organization name and flags one that only looks like a person' {
        (Protect-RefillCharityName -Request (New-Request 'Riverbend Food Pantry Inc') -ApplicantName 'Jane Roe').nameCheck | Should -Be 'ok'
        $r = Protect-RefillCharityName -Request (New-Request 'Amplify Hope') -ApplicantName 'Jane Roe'
        $r.nameCheck | Should -Be 'looks-like-a-person'
        $r.inputs.charity_name | Should -Be 'Amplify Hope'
    }
}

Describe 'Select-RefillServiceByDomain' {
    BeforeAll {
        Mock Get-RefillServiceDomain { @{ '20' = 'riverbendpantry.org'; '21' = 'riverbendpantry.org'; '22' = 'other.org'; '23' = 'riverbendpantry.org' }[[string]$Service.id] }
    }

    It 'takes the newest live application that names the domain (www. ignored)' {
        $svcs = @(
            [pscustomobject]@{ id = '20'; pid = '33'; status = 'Active'; clientid = '517' },
            [pscustomobject]@{ id = '21'; pid = '16'; status = 'Pending'; clientid = '601' },
            [pscustomobject]@{ id = '22'; pid = '33'; status = 'Active'; clientid = '700' },
            [pscustomobject]@{ id = '23'; pid = '33'; status = 'Cancelled'; clientid = '702' }
        )
        $hit = Select-RefillServiceByDomain -Services $svcs -Domain 'www.RiverbendPantry.org'
        $hit.id | Should -Be '21'
        $hit.clientid | Should -Be '601'
    }

    It 'returns nothing when no live application names the domain' {
        $svcs = @([pscustomobject]@{ id = '22'; pid = '33'; status = 'Active'; clientid = '700' })
        Select-RefillServiceByDomain -Services $svcs -Domain 'riverbendpantry.org' | Should -BeNullOrEmpty
    }
}

Describe 'Select-RefillServicesByDomain' {
    BeforeAll {
        Mock Get-RefillServiceDomain { @{ '30' = 'riverbendpantry.org'; '31' = 'riverbendpantry.org'; '32' = 'hillsidehope.org' }[[string]$Service.id] }
    }

    It 'maps every domain in one pass and gives $null where no live application names it' {
        $svcs = @(
            [pscustomobject]@{ id = '30'; pid = '33'; status = 'Active'; clientid = '517' },
            [pscustomobject]@{ id = '31'; pid = '33'; status = 'Active'; clientid = '602' },
            [pscustomobject]@{ id = '32'; pid = '16'; status = 'Cancelled'; clientid = '700' }
        )
        $map = Select-RefillServicesByDomain -Services $svcs -Domains @('riverbendpantry.org', 'hillsidehope.org', '3dmc2.org')
        $map['riverbendpantry.org'].clientid | Should -Be '602'
        $map['hillsidehope.org'] | Should -BeNullOrEmpty
        $map['3dmc2.org'] | Should -BeNullOrEmpty
        @($map.Keys) | Should -Be @('riverbendpantry.org', 'hillsidehope.org', '3dmc2.org')
    }
}
