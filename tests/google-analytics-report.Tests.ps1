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
    if ($global:GaReportFailOn -and $Body.dateRanges[0].endDate -eq $global:GaReportFailOn) { throw 'quota' }
    if ($global:GaReportEmptyOn -and $Body.dateRanges[0].endDate -eq $global:GaReportEmptyOn) { return @{ rows = @() } }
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
        $global:GaReportFailOn = $null
        $global:GaReportEmptyOn = $null
        $script:OutPath = Join-Path $TestDrive "$([guid]::NewGuid()).json"
    }

    AfterAll {
        Remove-Variable -Name GaReportCalls, GaReportFailOn, GaReportEmptyOn -Scope Global -ErrorAction SilentlyContinue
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

    Context '-RepairZeroPoints' {
        BeforeEach {
            $script:TsPath = $script:OutPath -replace '\.json$', '.timeseries.json'
            @'
[
  { "date": "2026-07-29", "activeUsers": "274", "sessions": "310", "screenPageViews": "495" },
  { "date": "2026-09-28", "activeUsers": 0, "sessions": 0, "screenPageViews": 0 },
  { "date": "2026-09-29", "activeUsers": 0, "sessions": 0, "screenPageViews": 0 },
  { "date": "2026-09-30", "activeUsers": null, "sessions": null, "screenPageViews": null }
]
'@ | Set-Content -Path $script:TsPath -Encoding utf8
            $script:RepairArgs = @{
                SiteLabel = 'ffcadmin.org'; PropertyId = '1'; Hostname = 'ffcadmin.org'
                HostnameOnly = $true; RepairZeroPoints = $true; OutPath = $script:OutPath
            }
        }

        It 'refills zeros over the 28 days before each point and leaves other points alone' {
            & $script:ReportScript @script:RepairArgs

            $repairs = @($global:GaReportCalls | Where-Object { $_.Body.dateRanges[0].endDate -ne 'today' })
            $repairs.Count | Should -Be 2
            $repairs[0].Body.dateRanges[0].startDate | Should -Be '2026-08-31'
            $repairs[0].Body.dateRanges[0].endDate | Should -Be '2026-09-27'
            $repairs[0].Body.dimensionFilter.filter.inListFilter.values | Should -Be @('ffcadmin.org', 'www.ffcadmin.org')

            $points = @(Get-Content $script:TsPath -Raw | ConvertFrom-Json)
            $points.Count | Should -Be 5
            $points[0].sessions | Should -Be '310'
            $points[1].sessions | Should -Be '5'
            $points[2].screenPageViews | Should -Be '5'
            $points[3].sessions | Should -BeNullOrEmpty
        }

        It 'marks a point missing when Google has no figures for it' {
            $global:GaReportEmptyOn = '2026-09-27'
            & $script:ReportScript @script:RepairArgs

            $points = @(Get-Content $script:TsPath -Raw | ConvertFrom-Json)
            $points[1].date | Should -Be '2026-09-28'
            $null -eq $points[1].sessions | Should -BeTrue
            $null -eq $points[1].activeUsers | Should -BeTrue
            $points[2].sessions | Should -Be '5'
        }

        It 'still delivers the report when a repair request fails, leaving zeros to retry' {
            $global:GaReportFailOn = '2026-09-27'
            & $script:ReportScript @script:RepairArgs

            $points = @(Get-Content $script:TsPath -Raw | ConvertFrom-Json)
            $points[1].sessions | Should -Be 0
            $points[2].sessions | Should -Be 0
            $points[-1].sessions | Should -Be '5'
            Test-Path $script:OutPath | Should -BeTrue
        }

        It 'refuses to run without -HostnameOnly' {
            $script:RepairArgs.HostnameOnly = $false
            { & $script:ReportScript @script:RepairArgs } | Should -Throw '*-RepairZeroPoints needs -HostnameOnly*'
        }
    }
}
