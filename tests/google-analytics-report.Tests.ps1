# ffcadmin.org shares freeforcharity.org's GA4 property, so its report is only correct if every
# request is filtered to its own hostname. The report script runs here against a stub of the API
# helper that records each request body and returns canned rows; nothing reaches Google.

BeforeAll {
    $script:WorkDir = Join-Path $TestDrive 'scripts'
    New-Item -ItemType Directory -Force -Path $script:WorkDir | Out-Null
    Copy-Item (Join-Path $PSScriptRoot '../scripts/google-analytics-report.ps1') $script:WorkDir
    $script:ReportScript = Join-Path $script:WorkDir 'google-analytics-report.ps1'

    @'
function Get-GoogleAccessToken { param([string]$Scope) return 'stub-token' }
function Get-GoogleRows { param([object]$Response) return , @($Response.rows) }
function Invoke-GoogleApi {
    param([string]$Method, [string]$Uri, [string]$AccessToken, [object]$Body)
    $global:GaReportCalls += [pscustomobject]@{ Uri = $Uri; Body = $Body }
    # Filtered requests answer 5, whole-property requests answer 100, so a figure in the
    # output says which kind of request produced it.
    $value = if ($Body.ContainsKey('dimensionFilter')) { '5' } else { '100' }
    $row = @{ metricValues = @($Body.metrics | ForEach-Object { @{ value = $value } }) }
    if ($Body.ContainsKey('dimensions')) { $row.dimensionValues = @(@{ value = 'x' }) }
    return @{ rows = @($row) }
}
'@ | Set-Content -Path (Join-Path $script:WorkDir 'google-api-common.ps1') -Encoding utf8
}

Describe 'google-analytics-report.ps1' {
    BeforeEach {
        $global:GaReportCalls = @()
        $script:OutPath = Join-Path $TestDrive "$([guid]::NewGuid()).json"
    }

    AfterAll {
        Remove-Variable -Name GaReportCalls -Scope Global -ErrorAction SilentlyContinue
    }

    It 'filters every request to the site when -HostnameOnly is set' {
        & $script:ReportScript -SiteLabel 'ffcadmin.org' -PropertyId '1' -Hostname 'ffcadmin.org' -HostnameOnly -OutPath $script:OutPath

        $global:GaReportCalls.Count | Should -Be 3
        foreach ($call in $global:GaReportCalls) {
            $call.Body.dimensionFilter.filter.fieldName | Should -Be 'hostName'
            $call.Body.dimensionFilter.filter.inListFilter.values | Should -Be @('ffcadmin.org', 'www.ffcadmin.org')
        }
        $report = Get-Content $script:OutPath -Raw | ConvertFrom-Json
        $report.metrics.sessions | Should -Be '5'
        $report.metricsProduction.sessions | Should -Be '5'
        $report.topPages[0].views | Should -Be '5'
        $report.channels[0].sessions | Should -Be '5'
    }

    It 'keeps whole-property totals beside the filtered copy without -HostnameOnly' {
        & $script:ReportScript -SiteLabel 'freeforcharity.org' -PropertyId '1' -Hostname 'freeforcharity.org' -OutPath $script:OutPath

        $global:GaReportCalls.Count | Should -Be 4
        $report = Get-Content $script:OutPath -Raw | ConvertFrom-Json
        $report.metrics.sessions | Should -Be '100'
        $report.metricsProduction.sessions | Should -Be '5'
        $report.topPages[0].views | Should -Be '100'
        $report.channels[0].sessions | Should -Be '100'
    }

    It 'refuses -HostnameOnly without a hostname, before any request' {
        { & $script:ReportScript -SiteLabel 'ffcadmin.org' -PropertyId '1' -HostnameOnly -OutPath $script:OutPath } |
            Should -Throw '*-HostnameOnly needs -Hostname*'
        $global:GaReportCalls.Count | Should -Be 0
    }
}
