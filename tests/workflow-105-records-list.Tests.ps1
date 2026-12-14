# Workflow 105's records-list mode: several records in one run, one approval.
#
# As in workflow-105-invocation.Tests.ps1, this extracts the REAL run: block of
# the "Manage DNS Record" step and runs it against a stub script that records
# every call it receives. Asserting on the bound parameters is what pins the
# two things a list run must get right: A/AAAA are ADDED (not overwritten), and
# MX carries its own priority.

BeforeAll {
    $script:Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
    $script:WorkflowPath = Join-Path $script:Root '.github' 'workflows' '105-manage-record.yml'

    function Get-StepRunBlock {
        param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)][string]$StepName)
        $lines = [System.IO.File]::ReadAllLines($Path)
        $start = -1
        for ($i = 0; $i -lt $lines.Count; $i++) {
            if ($lines[$i] -match "^\s*-\s+name:\s+$([regex]::Escape($StepName))\s*$") { $start = $i; break }
        }
        if ($start -lt 0) { throw "Step '$StepName' not found in $Path" }
        $runAt = -1
        for ($i = $start; $i -lt $lines.Count; $i++) {
            if ($lines[$i] -match '^\s*run:\s*\|\s*$') { $runAt = $i; break }
            if ($i -gt $start -and $lines[$i] -match '^\s*-\s+name:\s+') { break }
        }
        if ($runAt -lt 0) { throw "No 'run: |' block for step '$StepName'" }
        $indent = ($lines[$runAt] -replace '\S.*$', '').Length + 2
        $body = New-Object System.Collections.Generic.List[string]
        for ($i = $runAt + 1; $i -lt $lines.Count; $i++) {
            $line = $lines[$i]
            if ($line.Trim() -eq '') { $body.Add(''); continue }
            if (($line -replace '\S.*$', '').Length -lt $indent) { break }
            $body.Add($line.Substring($indent))
        }
        return ($body -join "`n")
    }

    # Runs the step in a sandbox holding the real parser and a stub
    # Update-CloudflareDns.ps1. Returns every call's bound parameters in order,
    # and the error the step ended with (or $null).
    function Invoke-ListStep {
        param([Parameter(Mandatory)][string]$StepBody, [Parameter(Mandatory)][hashtable]$Env, [string]$FailOn = '')

        $sandbox = Join-Path ([System.IO.Path]::GetTempPath()) ("ffc105l-" + [guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path (Join-Path $sandbox 'scripts') -Force | Out-Null
        try {
            Copy-Item (Join-Path $script:Root 'scripts' 'ConvertFrom-DnsRecordList.ps1') (Join-Path $sandbox 'scripts')
            @"
[CmdletBinding(DefaultParameterSetName = 'Set')]
param(
    [Parameter(Mandatory = `$true)][string]`$Zone,
    [Parameter(ParameterSetName = 'Set', Mandatory = `$true)][Parameter(ParameterSetName = 'Remove', Mandatory = `$true)][string]`$Name,
    [Parameter(ParameterSetName = 'Set', Mandatory = `$true)][Parameter(ParameterSetName = 'Remove')][ValidateSet('A','AAAA','CNAME','MX','TXT','CAA','SRV')][string]`$Type,
    [Parameter(ParameterSetName = 'Set', Mandatory = `$true)][Parameter(ParameterSetName = 'Remove')][string]`$Content,
    [Parameter(ParameterSetName = 'Set')][int]`$Priority = 10,
    [Parameter(ParameterSetName = 'Set')][int]`$Ttl = 1,
    [Parameter(ParameterSetName = 'Set')][switch]`$Proxied,
    [Parameter(ParameterSetName = 'Set')][switch]`$AddValue,
    [Parameter(ParameterSetName = 'Remove', Mandatory = `$true)][switch]`$Remove,
    [Parameter(ParameterSetName = 'Status', Mandatory = `$true)][switch]`$ZoneStatus,
    [switch]`$DryRun
)
if (`$ZoneStatus) {
    `$st = if (`$env:FFC_TEST_ZONE_STATUS) { `$env:FFC_TEST_ZONE_STATUS } else { 'pending' }
    Write-Output `$st
    return
}
`$out = @{}
foreach (`$k in `$PSBoundParameters.Keys) {
    `$v = `$PSBoundParameters[`$k]
    `$out[`$k] = if (`$v -is [switch]) { [bool]`$v } else { [string]`$v }
}
(`$out | ConvertTo-Json -Compress) | Add-Content -Path (Join-Path `$PSScriptRoot 'calls.jsonl') -Encoding utf8
if ('$FailOn' -ne '' -and `$Content -eq '$FailOn') { throw 'simulated Cloudflare error' }
"@ | Set-Content -Path (Join-Path $sandbox 'Update-CloudflareDns.ps1') -Encoding utf8

            $prev = @{}
            foreach ($k in $Env.Keys) { $prev[$k] = [Environment]::GetEnvironmentVariable($k); [Environment]::SetEnvironmentVariable($k, $Env[$k]) }
            $oldCwd = Get-Location
            $err = $null
            try {
                Set-Location $sandbox
                try { & ([scriptblock]::Create($StepBody)) *> $null } catch { $err = $_.Exception.Message }
            }
            finally {
                Set-Location $oldCwd
                foreach ($k in $Env.Keys) { [Environment]::SetEnvironmentVariable($k, $prev[$k]) }
            }

            $calls = @()
            $log = Join-Path $sandbox 'calls.jsonl'
            if (Test-Path $log) {
                foreach ($l in (Get-Content $log)) {
                    $j = $l | ConvertFrom-Json
                    $h = @{}
                    foreach ($p in $j.PSObject.Properties) { $h[$p.Name] = $p.Value }
                    $calls += $h
                }
            }
            return [pscustomobject]@{ Calls = $calls; Error = $err }
        }
        finally {
            Remove-Item -Path $sandbox -Recurse -Force -ErrorAction SilentlyContinue
        }
    }

    $script:ManageBody = Get-StepRunBlock -Path $script:WorkflowPath -StepName 'Manage DNS Record'
    $script:CheckBody = Get-StepRunBlock -Path $script:WorkflowPath -StepName 'Check Records List'

    # The single-record fields still carry their defaults on a list dispatch;
    # the list must win over them.
    $script:BaseEnv = @{
        REC_DOMAIN           = 'centralpa4thfest.org'
        REC_TYPE             = 'TXT'
        REC_NAME             = '@'
        REC_CONTENT          = 'v=spf1 include:spf.protection.outlook.com -all'
        REC_ACTION           = 'set'
        REC_PRIORITY         = ''
        REC_ALLOW_ACTIVE     = 'false'
        FFC_TEST_ZONE_STATUS = 'pending'
        REC_LIST             = 'A @ 198.49.23.145 || MX @ 10 alt3.aspmx.l.google.com || MX @ 1 aspmx.l.google.com || TXT @ v=spf1 include:_spf.google.com ~all'
    }
}

Describe '105 records list mode' {
    It 'makes one call per entry, in order, and ignores the single-record defaults' {
        $r = Invoke-ListStep -StepBody $script:ManageBody -Env $script:BaseEnv
        $r.Error | Should -BeNullOrEmpty
        $r.Calls.Count | Should -Be 4
        $r.Calls[0]['Zone'] | Should -Be 'centralpa4thfest.org'
        ($r.Calls | ForEach-Object { $_['Content'] }) | Should -Not -Contain 'v=spf1 include:spf.protection.outlook.com -all'
        $r.Calls[3]['Content'] | Should -Be 'v=spf1 include:_spf.google.com ~all'
    }

    It 'ADDS A records (-AddValue) so several apex addresses survive' {
        $r = Invoke-ListStep -StepBody $script:ManageBody -Env $script:BaseEnv
        $r.Calls[0]['Type'] | Should -Be 'A'
        $r.Calls[0]['AddValue'] | Should -BeTrue
    }

    It 'passes each MX its own priority' {
        $r = Invoke-ListStep -StepBody $script:ManageBody -Env $script:BaseEnv
        $r.Calls[1]['Priority'] | Should -Be 10
        $r.Calls[2]['Priority'] | Should -Be 1
        $r.Calls[2]['Content'] | Should -Be 'aspmx.l.google.com'
    }

    It 'never passes -AddValue or -Priority where they do not belong' {
        $r = Invoke-ListStep -StepBody $script:ManageBody -Env $script:BaseEnv
        $r.Calls[1].ContainsKey('AddValue') | Should -BeFalse
        $r.Calls[3].ContainsKey('Priority') | Should -BeFalse
        $r.Calls[3].ContainsKey('Remove') | Should -BeFalse
    }

    It 'writes NOTHING when any entry is invalid' {
        $e = $script:BaseEnv.Clone()
        $e['REC_LIST'] = 'A @ 198.49.23.145 || MX @ alt3.aspmx.l.google.com'
        $r = Invoke-ListStep -StepBody $script:ManageBody -Env $e
        $r.Calls.Count | Should -Be 0
        $r.Error | Should -Match 'nothing was changed'
    }

    It 'still attempts every entry when one write fails, then fails naming it' {
        $r = Invoke-ListStep -StepBody $script:ManageBody -Env $script:BaseEnv -FailOn 'alt3.aspmx.l.google.com'
        $r.Calls.Count | Should -Be 4
        $r.Error | Should -Match '1 of 4'
        $r.Error | Should -Match 'entry 2'
    }

    It 'applies a pasted zone-file export, relative to the dispatched zone' {
        $e = $script:BaseEnv.Clone()
        $e['REC_LIST'] = "@ 3600 IN A 198.49.23.145`n     3600 IN MX 5 alt1.aspmx.l.google.com.`nwww IN CNAME ext-sq.squarespace.com."
        $r = Invoke-ListStep -StepBody $script:ManageBody -Env $e
        $r.Error | Should -BeNullOrEmpty
        $r.Calls.Count | Should -Be 3
        $r.Calls[1]['Name'] | Should -Be '@'
        $r.Calls[1]['Priority'] | Should -Be 5
        $r.Calls[1]['Content'] | Should -Be 'alt1.aspmx.l.google.com'
        $r.Calls[2]['Content'] | Should -Be 'ext-sq.squarespace.com'
    }

    It 'refuses an ACTIVE zone and writes nothing, unless allow_active_zone is set' {
        $e = $script:BaseEnv.Clone(); $e['FFC_TEST_ZONE_STATUS'] = 'active'; $e['REC_ALLOW_ACTIVE'] = 'false'
        $r = Invoke-ListStep -StepBody $script:ManageBody -Env $e
        $r.Calls.Count | Should -Be 0
        $r.Error | Should -Match 'ACTIVE'

        $e['REC_ALLOW_ACTIVE'] = 'true'
        $r = Invoke-ListStep -StepBody $script:ManageBody -Env $e
        $r.Error | Should -BeNullOrEmpty
        $r.Calls.Count | Should -Be 4
    }

    It 'passes CAA and SRV through as content for the script to structure' {
        $e = $script:BaseEnv.Clone()
        $e['REC_LIST'] = 'CAA @ 0 issue letsencrypt.org || SRV _sip._tls 100 1 443 sipdir.online.lync.com'
        $r = Invoke-ListStep -StepBody $script:ManageBody -Env $e
        $r.Error | Should -BeNullOrEmpty
        $r.Calls[0]['Type'] | Should -Be 'CAA'
        $r.Calls[0]['Content'] | Should -Be '0 issue letsencrypt.org'
        $r.Calls[1]['Name'] | Should -Be '_sip._tls'
        $r.Calls[1].ContainsKey('AddValue') | Should -BeFalse
    }

    It 'leaves single-record mode alone when the list is blank' {
        $e = $script:BaseEnv.Clone(); $e['REC_LIST'] = ''
        $r = Invoke-ListStep -StepBody $script:ManageBody -Env $e
        $r.Calls.Count | Should -Be 1
        $r.Calls[0]['Content'] | Should -Be 'v=spf1 include:spf.protection.outlook.com -all'
        $r.Calls[0].ContainsKey('Priority') | Should -BeFalse -Because 'a blank record_priority must not reset an MX to 10'
    }
}

Describe '105 single-record record_priority' {
    It 'passes record_priority to an MX' {
        $e = $script:BaseEnv.Clone()
        $e['REC_LIST'] = ''; $e['REC_TYPE'] = 'MX'; $e['REC_CONTENT'] = 'aspmx.l.google.com'; $e['REC_PRIORITY'] = '1'
        $r = Invoke-ListStep -StepBody $script:ManageBody -Env $e
        $r.Calls[0]['Priority'] | Should -Be 1
    }

    It 'ignores record_priority for a non-MX type' {
        $e = $script:BaseEnv.Clone(); $e['REC_LIST'] = ''; $e['REC_PRIORITY'] = '5'
        $r = Invoke-ListStep -StepBody $script:ManageBody -Env $e
        $r.Calls[0].ContainsKey('Priority') | Should -BeFalse
    }

    It 'refuses a priority that is not 0-65535 before writing' {
        $e = $script:BaseEnv.Clone()
        $e['REC_LIST'] = ''; $e['REC_TYPE'] = 'MX'; $e['REC_CONTENT'] = 'aspmx.l.google.com'; $e['REC_PRIORITY'] = 'high'
        $r = Invoke-ListStep -StepBody $script:ManageBody -Env $e
        $r.Calls.Count | Should -Be 0
        $r.Error | Should -Match '0 to 65535'
    }
}

Describe '105 Check Records List step (ungated, read-only)' {
    It 'rejects a bad list before the write gate' {
        $e = @{ REC_LIST = 'MX @ alt3.aspmx.l.google.com' }
        $r = Invoke-ListStep -StepBody $script:CheckBody -Env $e
        $r.Error | Should -Match 'nothing was changed'
        $r.Calls.Count | Should -Be 0
    }

    It 'accepts a good list and calls nothing' {
        $r = Invoke-ListStep -StepBody $script:CheckBody -Env @{ REC_LIST = $script:BaseEnv['REC_LIST'] }
        $r.Error | Should -BeNullOrEmpty
        $r.Calls.Count | Should -Be 0
    }
}
