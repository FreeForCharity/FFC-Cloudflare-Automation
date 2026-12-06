#requires -Modules @{ ModuleName = 'Pester'; ModuleVersion = '5.0.0' }
<#
    Unit tests for Get-AcceptProvisionRequest in
    scripts/whmcs-application-triage.ps1: the 701 inputs that 226 approve
    dispatches for each order it accepts ("We build by automation", Clarke,
    2026-11-29). Pure: no WHMCS or GitHub call. Field labels are the live pid 33
    labels, HTML-encoded the way WHMCS returns them.

    Run: Invoke-Pester tests/whmcs-application-accept-build.Tests.ps1
#>

BeforeAll {
    . (Join-Path $PSScriptRoot '..' 'scripts' 'whmcs-application-triage.ps1')

    $script:Candid = 'https://www.guidestar.org/profile/12-3456789'

    function New-AppFields {
        param([hashtable]$Override = @{}, [string[]]$Drop = @())
        $map = [ordered]@{
            'Organization&#039;s legal name (exactly as on your IRS letter or state filing)' = 'Riverbend Food Pantry Inc'
            'What is your organization&#039;s mission? (one or two plain sentences)'         = 'We feed families in Riverbend County every week.'
            'Public GuideStar Profile Link'                                                  = $script:Candid
            'Charity Facebook Page URL'                                                      = 'https://www.facebook.com/riverbendpantry'
            'Charity LinkedIn Page URL'                                                      = 'https://www.linkedin.com/company/riverbend-pantry/'
            'Technical Contact GitHub username (your website maintainer)'                    = '@riverbend-web'
            'Public phone number for your website footer'                                    = '(555) 010-2030'
            'Public email address for your website footer'                                   = 'info@riverbendpantry.org'
            'City &amp; state to show in your website footer'                                = 'Riverbend, OH'
            'Current public website or page, if any (even without your own domain)'          = 'https://riverbend-pantry.my.canva.site/'
            'Your website domain (your current site, or the domain you want)'                = 'https://www.RiverbendPantry.org/'
            'Which starting point fits your charity?'                                        = 'Single Page'
            'Zeffy donation form URL'                                                        = 'https://www.zeffy.com/en-US/donation-form/feed-the-valley'
        }
        foreach ($k in $Override.Keys) { $map[$k] = $Override[$k] }
        foreach ($k in $Drop) { $map.Remove($k) }
        $i = 0
        return @(foreach ($k in $map.Keys) { $i++; [pscustomobject]@{ id = "$i"; name = $k; value = [string]$map[$k] } })
    }
}

Describe 'Get-AcceptProvisionRequest' {
    It 'builds the 701 inputs from the application, never touching DNS' {
        $r = Get-AcceptProvisionRequest -Fields (New-AppFields) -ProductPid 33 -CharityName 'Riverbend'
        $r.ok | Should -BeTrue
        $r.domain | Should -Be 'riverbendpantry.org'
        $r.inputs.domain | Should -Be 'riverbendpantry.org'
        $r.inputs.dry_run | Should -Be 'false'
        $r.inputs.skip_dns | Should -Be 'true'
        $r.inputs.charity_name | Should -Be 'Riverbend Food Pantry Inc'
        $r.inputs.footer_email | Should -Be 'info@riverbendpantry.org'
        $r.inputs.footer_address | Should -Be 'Riverbend, OH'
        $r.inputs.template_repo | Should -Be 'FreeForCharity/FFC-IN-FFC_Single_Page_Template'
        $r.inputs.social_links | Should -Match '(?m)^facebook: https://www\.facebook\.com/riverbendpantry$'
    }

    It "makes the applicant's GitHub account the site maintainer" {
        $r = Get-AcceptProvisionRequest -Fields (New-AppFields) -ProductPid 33
        $r.inputs.technical_poc_github_username | Should -Be 'riverbend-web'
        $r.inputs.requester_github_username | Should -Be 'riverbend-web'
    }

    It 'never builds a repo named after a platform host' -ForEach @(
        @{ v = 'https://www.facebook.com/riverbendpantry' }
        @{ v = 'riverbend.wixsite.com/home' }
        @{ v = 'https://riverbend-pantry.my.canva.site/' }
        @{ v = 'linktr.ee/riverbend' }
    ) {
        $r = Get-AcceptProvisionRequest -Fields (New-AppFields -Override @{ 'Your website domain (your current site, or the domain you want)' = $v }) -ProductPid 33
        $r.ok | Should -BeFalse
        $r.reason | Should -Be 'NO_DESIRED_DOMAIN'
    }

    It 'drops a phone 701 would reject instead of failing the build' -ForEach @(
        @{ v = '555-0102' }
        @{ v = '+44 20 7946 0958' }
    ) {
        $r = Get-AcceptProvisionRequest -Fields (New-AppFields -Override @{ 'Public phone number for your website footer' = $v }) -ProductPid 33
        $r.ok | Should -BeTrue
        $r.inputs.Contains('footer_phone') | Should -BeFalse
        $r.dropped | Should -Contain 'footer_phone'
    }

    It 'keeps a US phone' {
        $r = Get-AcceptProvisionRequest -Fields (New-AppFields) -ProductPid 33
        $r.inputs.footer_phone | Should -Be '(555) 010-2030'
        @($r.dropped).Count | Should -Be 0
    }

    It 'keeps a footer location 701 accepts' -ForEach @(
        @{ v = 'Riverbend, OH' }
        @{ v = 'Riverbend, Ohio' }
        @{ v = 'Riverbend OH' }
        @{ v = 'Saint Louis, MO 63101' }
    ) {
        $r = Get-AcceptProvisionRequest -Fields (New-AppFields -Override @{ 'City &amp; state to show in your website footer' = $v }) -ProductPid 33
        $r.inputs.footer_address | Should -Be $v
        @($r.dropped).Count | Should -Be 0
    }

    It 'drops a footer location 701 would reject' -ForEach @(
        @{ v = 'Riverbend' }
        @{ v = 'Toronto, Ontario' }
        @{ v = 'Riverbend (Lake County), OH' }
        @{ v = 'Riverbend, Lake County, OH' }
        @{ v = 'Saint-Jérôme, PR' }
    ) {
        $r = Get-AcceptProvisionRequest -Fields (New-AppFields -Override @{ 'City &amp; state to show in your website footer' = $v }) -ProductPid 33
        $r.inputs.Contains('footer_address') | Should -BeFalse
        $r.dropped | Should -Contain 'footer_address'
    }

    It 'reads the domain from the current form label' {
        $label = 'Current or desired website domain (e.g. yourcharity.org)'
        $fields = New-AppFields -Drop @('Your website domain (your current site, or the domain you want)') -Override @{ $label = 'riverbendpantry.org' }
        $r = Get-AcceptProvisionRequest -Fields $fields -ProductPid 33
        $r.ok | Should -BeTrue
        $r.domain | Should -Be 'riverbendpantry.org'
    }

    It 'reads the domain from the pid 16 form label' {
        $fields = New-AppFields -Drop @('Your website domain (your current site, or the domain you want)') -Override @{ 'What is your current/desired domain name?' = 'https://www.RiverbendPantry.org/' }
        $r = Get-AcceptProvisionRequest -Fields $fields -ProductPid 16
        $r.ok | Should -BeTrue
        $r.domain | Should -Be 'riverbendpantry.org'
    }

    It 'never takes the domain from the current-website answer' {
        $r = Get-AcceptProvisionRequest -Fields (New-AppFields -Drop @('Your website domain (your current site, or the domain you want)')) -ProductPid 33
        $r.ok | Should -BeFalse
        $r.reason | Should -Be 'NO_DESIRED_DOMAIN'
        $r.inputs | Should -BeNullOrEmpty
    }

    It 'refuses an email address as the domain' {
        $r = Get-AcceptProvisionRequest -Fields (New-AppFields -Override @{ 'Your website domain (your current site, or the domain you want)' = 'info@riverbendpantry.org' }) -ProductPid 33
        $r.ok | Should -BeFalse
    }

    It 'marks a pid 33 charity 501(c)(3) with both Candid links' {
        $r = Get-AcceptProvisionRequest -Fields (New-AppFields) -ProductPid 33
        $r.inputs.irs_status | Should -Be '501(c)(3) (approved)'
        $r.inputs.guidestar_profile_url | Should -Be $script:Candid
        $r.inputs.guidestar_direct_profile_url | Should -Be $script:Candid
    }

    It 'leaves the IRS status unset for pid 33 without a Candid link, so 701 does not fail' {
        $r = Get-AcceptProvisionRequest -Fields (New-AppFields -Drop @('Public GuideStar Profile Link')) -ProductPid 33
        $r.ok | Should -BeTrue
        $r.inputs.Contains('irs_status') | Should -BeFalse
    }

    It 'marks a pid 16 charity pre-501(c)(3)' {
        $r = Get-AcceptProvisionRequest -Fields (New-AppFields) -ProductPid 16
        $r.inputs.irs_status | Should -Be 'Not yet / pending (pre-501(c)(3))'
    }

    It 'uses only names 701 accepts as inputs' {
        $allowed = @('domain', 'dry_run', 'skip_dns', 'template_repo', 'charity_name', 'footer_email', 'footer_phone',
            'footer_address', 'footer_ein', 'irs_status', 'guidestar_profile_url', 'guidestar_direct_profile_url',
            'current_website_url', 'technical_poc_github_username', 'requester_github_username', 'social_links', 'mission',
            'donation_url', 'volunteer_url')
        $r = Get-AcceptProvisionRequest -Fields (New-AppFields) -ProductPid 33
        foreach ($k in $r.inputs.Keys) { $allowed | Should -Contain $k }
    }
}
