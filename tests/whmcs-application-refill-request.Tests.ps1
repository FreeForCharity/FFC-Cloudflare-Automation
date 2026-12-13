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
