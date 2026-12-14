#requires -Modules @{ ModuleName = 'Pester'; ModuleVersion = '5.0.0' }
<#
.SYNOPSIS
    Unit tests for the pure functions of scripts/whmcs-application-ein-check.ps1
    (workflow 237). No network: the script is dot-sourced, which defines
    functions only.
#>

BeforeAll {
    . (Join-Path $PSScriptRoot '..' 'scripts' 'whmcs-application-ein-check.ps1')
}

Describe 'Get-EinDigitDifference' {
    It 'counts differing positions so a one-digit typo shows as 1' {
        Get-EinDigitDifference -A '42-4096124' -B '424096123' | Should -Be 1
        Get-EinDigitDifference -A '12-3456789' -B '12-3456789' | Should -Be 0
        Get-EinDigitDifference -A '12-3456789' -B '21-3456789' | Should -Be 2
    }
    It 'returns -1 when either value is not a 9-digit EIN' {
        Get-EinDigitDifference -A '12-345' -B '123456789' | Should -Be -1
    }
}

Describe 'Get-EinCheckIrsLabel' {
    It 'labels each IRS outcome' {
        Get-EinCheckIrsLabel -Status $null | Should -Be 'not checked'
        Get-EinCheckIrsLabel -Status ([pscustomobject]@{ Checked = $true; Revoked = $true; InPub78 = $false }) | Should -Be 'revoked'
        Get-EinCheckIrsLabel -Status ([pscustomobject]@{ Checked = $true; Revoked = $false; InPub78 = $true }) | Should -Be 'pub78'
        Get-EinCheckIrsLabel -Status ([pscustomobject]@{ Checked = $true; Revoked = $false; InPub78 = $false }) | Should -Be 'not listed'
    }
}

Describe 'Get-EinCheckProPublicaLabel' {
    It 'tells a 501(c)(3), another subsection, not found and a failed lookup apart' {
        Get-EinCheckProPublicaLabel -Result ([pscustomobject]@{ Verified = $true; Is501c3 = $true; SubsectionCode = 3; NotFound = $false }) | Should -Be '501c3'
        Get-EinCheckProPublicaLabel -Result ([pscustomobject]@{ Verified = $true; Is501c3 = $false; SubsectionCode = 4; NotFound = $false }) | Should -Be 'subsection 4'
        Get-EinCheckProPublicaLabel -Result ([pscustomobject]@{ Verified = $false; Is501c3 = $null; SubsectionCode = $null; NotFound = $true }) | Should -Be 'not found'
        Get-EinCheckProPublicaLabel -Result ([pscustomobject]@{ Verified = $false; Is501c3 = $null; SubsectionCode = $null; NotFound = $false }) | Should -Be 'lookup failed'
    }
}

Describe 'Get-EinCheckVerdict' {
    It 'puts a revocation ahead of everything else' {
        Get-EinCheckVerdict -HasEin $true -Irs 'revoked' -ProPublica '501c3' -SiteCompare 'differs (1 of 9 digits)' -NameMismatch $true | Should -Be 'revoked'
    }
    It 'reports a site/application mismatch next' {
        Get-EinCheckVerdict -HasEin $true -Irs 'pub78' -ProPublica '501c3' -SiteCompare 'differs (1 of 9 digits)' -NameMismatch $false | Should -Be 'site EIN differs from application'
    }
    It 'tells an EIN found nowhere from one missing only from Pub 78' {
        Get-EinCheckVerdict -HasEin $true -Irs 'not listed' -ProPublica 'not found' -SiteCompare 'same' -NameMismatch $false | Should -Be 'in no IRS list or ProPublica'
        Get-EinCheckVerdict -HasEin $true -Irs 'not listed' -ProPublica '501c3' -SiteCompare 'same' -NameMismatch $false | Should -Be 'not in Pub 78'
    }
    It 'is ok only for a listed EIN whose IRS name matches' {
        Get-EinCheckVerdict -HasEin $true -Irs 'pub78' -ProPublica '501c3' -SiteCompare 'same' -NameMismatch $false | Should -Be 'ok'
        Get-EinCheckVerdict -HasEin $true -Irs 'pub78' -ProPublica '501c3' -SiteCompare 'same' -NameMismatch $true | Should -Be 'IRS name differs from application'
        Get-EinCheckVerdict -HasEin $false -Irs 'not checked' -ProPublica 'not checked' -SiteCompare 'no FFC site' -NameMismatch $false | Should -Be 'no EIN on the application'
    }
}

Describe 'ConvertFrom-IrsBmfLine' {
    It 'reads the fields the report uses and skips the header' {
        ConvertFrom-IrsBmfLine -Line 'EIN,NAME,ICO,STREET,CITY,STATE' | Should -BeNullOrEmpty
        $r = ConvertFrom-IrsBmfLine -Line '462471893,FREE FOR CHARITY,,PO BOX 1,STATE COLLEGE,PA,16804,0000,03,3,1000,201404,1,15,000000000,1,01,202512,1,1,02,0,12,1,1,1,T50,'
        $r.Ein | Should -Be '462471893'
        $r.State | Should -Be 'PA'
        $r.Subsection | Should -Be '03'
        $r.TaxPeriod | Should -Be '202512'
    }
    It 'keeps a quoted name with a comma in one field' {
        $r = ConvertFrom-IrsBmfLine -Line '123456789,"FRIENDS, INC",,1 MAIN,TUCSON,AZ,85701,0000,03,3,1000,201901,1,15,000000000,1,01,202312,1,1,01,0,12,1,1,1,,'
        $r.Name | Should -Be 'FRIENDS, INC'
        $r.State | Should -Be 'AZ'
    }
}

Describe 'Get-EinCheckIrsLabel reinstatement' {
    It 'reads a revoked EIN that is back in Pub 78 as pub78' {
        Get-EinCheckIrsLabel -Status ([pscustomobject]@{ Checked = $true; Revoked = $true; InPub78 = $true }) | Should -Be 'pub78'
        Get-EinCheckIrsLabel -Status ([pscustomobject]@{ Checked = $true; Revoked = $true; InPub78 = $false }) | Should -Be 'revoked'
    }
}

Describe 'Get-BmfLabel' {
    It 'tells not checked, not in BMF and a listed EIN apart' {
        Get-BmfLabel -Row $null -Loaded $false | Should -Be 'not checked'
        Get-BmfLabel -Row $null -Loaded $true | Should -Be 'not in BMF'
        $row = [pscustomobject]@{ Subsection = '03'; Status = '01'; Ruling = '201404'; TaxPeriod = '202512'; FilingReq = '02'; Deductibility = '1'; Foundation = '15' }
        Get-BmfLabel -Row $row -Loaded $true | Should -Be '501(c)(3), status 01, ruled 2014, last return 2025-12, filing code 02, deductibility 1, foundation 15'
    }
}

Describe 'Get-ClientStateLabel' {
    It 'returns only state and country, flat or nested' {
        Get-ClientStateLabel -Details $null | Should -Be ''
        Get-ClientStateLabel -Details ([pscustomobject]@{ state = 'Arizona'; countrycode = 'US'; address1 = '1 Main' }) | Should -Be 'Arizona, US'
        Get-ClientStateLabel -Details ([pscustomobject]@{ client = [pscustomobject]@{ state = 'PA'; countrycode = 'US' } }) | Should -Be 'PA, US'
    }
}
