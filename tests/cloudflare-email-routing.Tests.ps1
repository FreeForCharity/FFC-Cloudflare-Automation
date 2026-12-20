# Unit tests for the decision logic in scripts/cloudflare-email-routing.ps1
# (workflow 127).
#
# WHY THESE: New-EmailRoutingPlan decides what gets written to a charity's
# live mail setup, and its two worst failure modes are silent:
#
#   - enabling routing on a zone whose MX still points at Microsoft 365 or a
#     cPanel host takes mail away from that mailbox with no error at all;
#   - re-pointing a catch-all or alias that already forwards to someone else
#     quietly reroutes their mail.
#
# Both must be BLOCKERS, never actions. The helpers below them decide what
# the plan sees (foreign MX, alias parsing) and what a public log shows
# (redaction), so they are tested too.
#
# The script runs on load (top-level try/catch), so the functions are lifted
# out by AST rather than dot-sourced -- same technique as
# tests/cloudflare-cache.Tests.ps1.

BeforeAll {
    $script:ScriptPath = (Resolve-Path (Join-Path $PSScriptRoot '..' 'scripts' 'cloudflare-email-routing.ps1')).Path

    function Get-FunctionFromFile {
        param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)][string]$Name)
        $ast = [System.Management.Automation.Language.Parser]::ParseFile($Path, [ref]$null, [ref]$null)
        $fn = $ast.Find({
                param($n)
                $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $Name
            }, $true)
        if (-not $fn) { throw "$Name not found in $Path" }
        return $fn
    }

    foreach ($n in @(
            'Test-DomainName', 'Test-EmailAddress', 'Resolve-AliasList', 'Format-RedactedEmail',
            'Get-ForeignMxRecord', 'Get-PermissionHint', 'Test-ForwardsTo', 'Find-AliasRule',
            'New-EmailRoutingPlan', 'New-ForwardRuleBody', 'New-CatchAllBody')) {
        . ([scriptblock]::Create((Get-FunctionFromFile -Path $script:ScriptPath -Name $n).Extent.Text))
    }

    function New-TestState {
        param(
            [bool]$Enabled = $false,
            [object[]]$ForeignMx = @(),
            $Destination = $null,
            [object[]]$Rules = @(),
            $CatchAll = $null
        )
        return @{
            RoutingEnabled = $Enabled
            ForeignMx      = $ForeignMx
            Destination    = $Destination
            Rules          = $Rules
            CatchAll       = $CatchAll
        }
    }

    function New-ForwardAction { param([string]$To) return @(@{ type = 'forward'; value = @($To) }) }

    $script:Domain = 'example.org'
    $script:Dest = 'club@gmail.com'
}

Describe 'New-EmailRoutingPlan' {
    It 'plans the full setup in order on a fresh zone' {
        $plan = New-EmailRoutingPlan -State (New-TestState) -Domain $Domain -DestinationEmail $Dest -Aliases @('info')
        @($plan.Blockers).Count | Should -Be 0
        @($plan.Actions | ForEach-Object { $_.type }) |
            Should -Be @('enable-routing', 'add-destination', 'create-rule', 'set-catch-all')
        $plan.Actions[2].address | Should -Be 'info@example.org'
    }

    It 'is a no-op when everything is already in place' {
        $state = New-TestState -Enabled $true -Destination @{ id = 'a1'; verified = $true } `
            -Rules @(@{ id = 'r1'; enabled = $true; matchers = @(@{ type = 'literal'; field = 'to'; value = 'info@example.org' }); actions = (New-ForwardAction $Dest) }) `
            -CatchAll @{ enabled = $true; actions = (New-ForwardAction $Dest) }
        $plan = New-EmailRoutingPlan -State $state -Domain $Domain -DestinationEmail $Dest -Aliases @('info')
        @($plan.Actions).Count | Should -Be 0
        @($plan.Blockers).Count | Should -Be 0
    }

    It 'BLOCKS enabling routing while MX points at another provider' {
        $mx = @(@{ type = 'MX'; name = 'example.org'; content = 'example-org.mail.protection.outlook.com' })
        $plan = New-EmailRoutingPlan -State (New-TestState -ForeignMx $mx) -Domain $Domain -DestinationEmail $Dest
        @($plan.Blockers).Count | Should -Be 1
        $plan.Blockers[0] | Should -Match 'mail.protection.outlook.com'
        @($plan.Actions | Where-Object { $_.type -eq 'enable-routing' }).Count | Should -Be 0
    }

    It 'BLOCKS adding rules while routing is on but MX still points at another provider' {
        # Routing "on" with M365's MX beside it: rules would be written and the run
        # would end green while no mail ever reached Cloudflare.
        $mx = @(@{ type = 'MX'; name = 'example.org'; content = 'example-org.mail.protection.outlook.com' })
        $state = New-TestState -Enabled $true -ForeignMx $mx -Destination @{ id = 'a1'; verified = $true }
        $plan = New-EmailRoutingPlan -State $state -Domain $Domain -DestinationEmail $Dest
        ($plan.Blockers -join ' ') | Should -Match 'mail.protection.outlook.com'
    }

    It 'BLOCKS a zone that is not active yet (nameservers not on Cloudflare)' {
        $state = New-TestState
        $state.ZoneStatus = 'pending'
        $plan = New-EmailRoutingPlan -State $state -Domain $Domain -DestinationEmail $Dest
        ($plan.Blockers -join ' ') | Should -Match 'pending'
    }

    It 'does not block an active zone' {
        $state = New-TestState
        $state.ZoneStatus = 'active'
        $plan = New-EmailRoutingPlan -State $state -Domain $Domain -DestinationEmail $Dest
        @($plan.Blockers).Count | Should -Be 0
    }

    It 'notes a routing status other than ready' {
        $state = New-TestState -Enabled $true -Destination @{ id = 'a1'; verified = $true } `
            -CatchAll @{ enabled = $true; actions = (New-ForwardAction $Dest) }
        $state.RoutingStatus = 'misconfigured'
        $plan = New-EmailRoutingPlan -State $state -Domain $Domain -DestinationEmail $Dest
        ($plan.Notes -join ' ') | Should -Match 'misconfigured'
    }

    It "does not note Cloudflare's own SPF record" {
        $state = New-TestState
        $state.SpfRecords = @('v=spf1 include:_spf.mx.cloudflare.net ~all')
        $plan = New-EmailRoutingPlan -State $state -Domain $Domain -DestinationEmail $Dest
        ($plan.Notes -join ' ') | Should -Not -Match 'SPF'
    }

    It 'notes a leftover SPF record even when routing is already on' {
        $state = New-TestState -Enabled $true -Destination @{ id = 'a1'; verified = $true } `
            -CatchAll @{ enabled = $true; actions = (New-ForwardAction $Dest) }
        $state.SpfRecords = @('v=spf1 include:_spf.mx.cloudflare.net ~all', 'v=spf1 a mx ~all')
        $plan = New-EmailRoutingPlan -State $state -Domain $Domain -DestinationEmail $Dest
        ($plan.Notes -join ' ') | Should -Match 'two SPF records'
    }

    It 'notes an existing non-Cloudflare SPF record before enabling' {
        $state = New-TestState
        $state.SpfRecords = @('v=spf1 include:spf.protection.outlook.com -all')
        $plan = New-EmailRoutingPlan -State $state -Domain $Domain -DestinationEmail $Dest
        ($plan.Notes -join ' ') | Should -Match 'two SPF records'
    }

    It 'BLOCKS re-pointing a catch-all that forwards elsewhere' {
        $state = New-TestState -Enabled $true -Destination @{ id = 'a1'; verified = $true } `
            -CatchAll @{ enabled = $true; actions = (New-ForwardAction 'someone@else.org') }
        $plan = New-EmailRoutingPlan -State $state -Domain $Domain -DestinationEmail $Dest
        @($plan.Blockers).Count | Should -Be 1
        $plan.Blockers[0] | Should -Match 'replace_existing'
        @($plan.Actions | Where-Object { $_.type -eq 'set-catch-all' }).Count | Should -Be 0
    }

    It 're-points that catch-all only with ReplaceExisting' {
        $state = New-TestState -Enabled $true -Destination @{ id = 'a1'; verified = $true } `
            -CatchAll @{ enabled = $true; actions = (New-ForwardAction 'someone@else.org') }
        $plan = New-EmailRoutingPlan -State $state -Domain $Domain -DestinationEmail $Dest -ReplaceExisting $true
        @($plan.Blockers).Count | Should -Be 0
        @($plan.Actions | ForEach-Object { $_.type }) | Should -Be @('set-catch-all')
    }

    It "overwrites Cloudflare's default drop catch-all without needing ReplaceExisting" {
        $state = New-TestState -Enabled $true -Destination @{ id = 'a1'; verified = $true } `
            -CatchAll @{ enabled = $true; actions = @(@{ type = 'drop' }) }
        $plan = New-EmailRoutingPlan -State $state -Domain $Domain -DestinationEmail $Dest
        @($plan.Blockers).Count | Should -Be 0
        @($plan.Actions | ForEach-Object { $_.type }) | Should -Be @('set-catch-all')
    }

    It 'BLOCKS replacing a DISABLED catch-all that forwards elsewhere' {
        $state = New-TestState -Enabled $true -Destination @{ id = 'a1'; verified = $true } `
            -CatchAll @{ enabled = $false; actions = (New-ForwardAction 'treasurer@other.org') }
        $plan = New-EmailRoutingPlan -State $state -Domain $Domain -DestinationEmail $Dest
        ($plan.Blockers -join ' ') | Should -Match 'currently disabled'
        @($plan.Actions | Where-Object { $_.type -eq 'set-catch-all' }).Count | Should -Be 0
    }

    It 'BLOCKS replacing a catch-all that hands mail to a Worker' {
        $state = New-TestState -Enabled $true -Destination @{ id = 'a1'; verified = $true } `
            -CatchAll @{ enabled = $true; actions = @(@{ type = 'worker'; value = @('mail-worker') }) }
        $plan = New-EmailRoutingPlan -State $state -Domain $Domain -DestinationEmail $Dest
        @($plan.Blockers).Count | Should -Be 1
    }

    It 'BLOCKS a catch-all that forwards to the destination AND someone else' {
        $state = New-TestState -Enabled $true -Destination @{ id = 'a1'; verified = $true } `
            -CatchAll @{ enabled = $true; actions = @(@{ type = 'forward'; value = @($Dest, 'other@else.org') }) }
        $plan = New-EmailRoutingPlan -State $state -Domain $Domain -DestinationEmail $Dest
        @($plan.Blockers).Count | Should -Be 1
    }

    It 'BLOCKS an alias whose existing rule drops mail' {
        $rule = @{ id = 'r1'; enabled = $true; matchers = @(@{ type = 'literal'; field = 'to'; value = 'info@example.org' }); actions = @(@{ type = 'drop' }) }
        $plan = New-EmailRoutingPlan -State (New-TestState -Enabled $true -Destination @{ id = 'a1'; verified = $true } -Rules @($rule)) `
            -Domain $Domain -DestinationEmail $Dest -Aliases @('info') -CatchAll $false
        @($plan.Blockers).Count | Should -Be 1
    }

    It 'BLOCKS an alias with more than one rule' {
        $m = @(@{ type = 'literal'; field = 'to'; value = 'info@example.org' })
        $rules = @(
            @{ id = 'r1'; enabled = $true; matchers = $m; actions = (New-ForwardAction $Dest) },
            @{ id = 'r2'; enabled = $true; matchers = $m; actions = (New-ForwardAction 'old@else.org') }
        )
        $plan = New-EmailRoutingPlan -State (New-TestState -Enabled $true -Destination @{ id = 'a1'; verified = $true } -Rules $rules) `
            -Domain $Domain -DestinationEmail $Dest -Aliases @('info') -CatchAll $false -ReplaceExisting $true
        ($plan.Blockers -join ' ') | Should -Match '2 routing rules'
    }

    It 'BLOCKS re-pointing an alias rule that forwards elsewhere' {
        $rule = @{ id = 'r1'; enabled = $true; matchers = @(@{ type = 'literal'; field = 'to'; value = 'info@example.org' }); actions = (New-ForwardAction 'old@else.org') }
        $plan = New-EmailRoutingPlan -State (New-TestState -Enabled $true -Destination @{ id = 'a1'; verified = $true } -Rules @($rule)) `
            -Domain $Domain -DestinationEmail $Dest -Aliases @('info') -CatchAll $false
        @($plan.Blockers).Count | Should -Be 1
        $plan.Blockers[0] | Should -Match 'info@example.org'
    }

    It 'updates (not duplicates) an alias rule with ReplaceExisting, keeping its id' {
        $rule = @{ id = 'r1'; enabled = $true; matchers = @(@{ type = 'literal'; field = 'to'; value = 'info@example.org' }); actions = (New-ForwardAction 'old@else.org') }
        $plan = New-EmailRoutingPlan -State (New-TestState -Enabled $true -Destination @{ id = 'a1'; verified = $true } -Rules @($rule)) `
            -Domain $Domain -DestinationEmail $Dest -Aliases @('info') -CatchAll $false -ReplaceExisting $true
        @($plan.Actions | ForEach-Object { $_.type }) | Should -Be @('update-rule')
        $plan.Actions[0].ruleId | Should -Be 'r1'
    }

    It 're-enables a disabled alias rule that already points at the destination' {
        $rule = @{ id = 'r1'; enabled = $false; matchers = @(@{ type = 'literal'; field = 'to'; value = 'info@example.org' }); actions = (New-ForwardAction $Dest) }
        $plan = New-EmailRoutingPlan -State (New-TestState -Enabled $true -Destination @{ id = 'a1'; verified = $true } -Rules @($rule)) `
            -Domain $Domain -DestinationEmail $Dest -Aliases @('info') -CatchAll $false
        @($plan.Blockers).Count | Should -Be 0
        @($plan.Actions | ForEach-Object { $_.type }) | Should -Be @('update-rule')
    }

    It 'notes an added but unverified destination instead of re-adding it' {
        $state = New-TestState -Enabled $true -Destination @{ id = 'a1'; verified = $false } `
            -CatchAll @{ enabled = $true; actions = (New-ForwardAction $Dest) }
        $plan = New-EmailRoutingPlan -State $state -Domain $Domain -DestinationEmail $Dest
        @($plan.Actions).Count | Should -Be 0
        ($plan.Notes -join ' ') | Should -Match 'NOT verified'
    }

    It 'BLOCKS a destination on the same domain (mail loop)' {
        $plan = New-EmailRoutingPlan -State (New-TestState) -Domain $Domain -DestinationEmail 'info@example.org'
        ($plan.Blockers -join ' ') | Should -Match 'loops'
    }

    It 'BLOCKS a run with no catch-all and no aliases' {
        $plan = New-EmailRoutingPlan -State (New-TestState) -Domain $Domain -DestinationEmail $Dest -CatchAll $false
        ($plan.Blockers -join ' ') | Should -Match 'Nothing to route'
    }

    It 'never puts the full destination address in plan text' {
        $plan = New-EmailRoutingPlan -State (New-TestState) -Domain $Domain -DestinationEmail $Dest -Aliases @('info')
        $text = (@($plan.Actions | ForEach-Object { $_.detail }) + @($plan.Notes) + @($plan.Blockers)) -join "`n"
        $text | Should -Not -Match ([regex]::Escape($Dest))
        $text | Should -Match ([regex]::Escape('c***@gmail.com'))
    }
}

Describe 'Get-ForeignMxRecord' {
    It "ignores Cloudflare's own route MX hosts" {
        $records = @(
            @{ type = 'MX'; name = 'example.org'; content = 'route1.mx.cloudflare.net' },
            @{ type = 'MX'; name = 'example.org'; content = 'route2.mx.cloudflare.net.' }
        )
        @(Get-ForeignMxRecord -Records $records -Domain 'example.org').Count | Should -Be 0
    }

    It 'returns apex MX for another provider' {
        $records = @(
            @{ type = 'MX'; name = 'example.org'; content = 'mail.hostpapa.example' },
            @{ type = 'MX'; name = 'sub.example.org'; content = 'mail.other.example' }
        )
        $foreign = @(Get-ForeignMxRecord -Records $records -Domain 'example.org')
        @($foreign).Count | Should -Be 1
        $foreign[0].content | Should -Be 'mail.hostpapa.example'
    }

    It 'does not treat a look-alike host as Cloudflare' {
        $records = @(@{ type = 'MX'; name = 'example.org'; content = 'mx.cloudflare.net.evil.example' })
        @(Get-ForeignMxRecord -Records $records -Domain 'example.org').Count | Should -Be 1
    }

    It 'handles an empty record list' {
        @(Get-ForeignMxRecord -Records @() -Domain 'example.org').Count | Should -Be 0
    }
}

Describe 'Resolve-AliasList' {
    It 'splits, trims, lower-cases and de-duplicates' {
        $r = @(Resolve-AliasList -Value "Info, contact`nINFO  board" -Domain 'example.org')
        $r | Should -Be @('info', 'contact', 'board')
    }

    It 'accepts full addresses on the same domain' {
        @(Resolve-AliasList -Value 'info@example.org' -Domain 'example.org') | Should -Be @('info')
    }

    It 'rejects an address on another domain' {
        { Resolve-AliasList -Value 'info@other.org' -Domain 'example.org' } | Should -Throw '*not*example.org*'
    }

    It 'rejects invalid local parts' {
        { Resolve-AliasList -Value 'bad alias!' -Domain 'example.org' } | Should -Throw
        { Resolve-AliasList -Value '-info' -Domain 'example.org' } | Should -Throw
    }

    It 'returns an empty list for blank input' {
        @(Resolve-AliasList -Value '' -Domain 'example.org').Count | Should -Be 0
    }
}

Describe 'Test-EmailAddress' {
    It 'accepts ordinary addresses' {
        Test-EmailAddress -Value 'armstrong.aces@gmail.com' | Should -BeTrue
        Test-EmailAddress -Value 'a+b@sub.example.org' | Should -BeTrue
    }

    It 'rejects malformed addresses' {
        Test-EmailAddress -Value 'no-at-sign.example.org' | Should -BeFalse
        Test-EmailAddress -Value 'two@@example.org' | Should -BeFalse
        Test-EmailAddress -Value 'space in@example.org' | Should -BeFalse
        Test-EmailAddress -Value '.lead@example.org' | Should -BeFalse
        Test-EmailAddress -Value 'x@nodot' | Should -BeFalse
        Test-EmailAddress -Value ('a' * 80 + '@example.org') | Should -BeFalse
    }
}

Describe 'Format-RedactedEmail' {
    It 'keeps the first character and the domain only' {
        Format-RedactedEmail -Value 'armstrong.aces@gmail.com' | Should -Be 'a***@gmail.com'
    }

    It 'redacts something that is not an address to ***' {
        Format-RedactedEmail -Value 'nonsense' | Should -Be '***'
    }
}

Describe 'Get-PermissionHint' {
    It 'names the account-level addresses permission' {
        Get-PermissionHint -Path '/accounts/abc/email/routing/addresses' | Should -Match 'Email Routing Addresses'
    }

    It 'names the rules permission for rules and the catch-all' {
        Get-PermissionHint -Path '/zones/z/email/routing/rules/catch_all' | Should -Match 'Email Routing Rules'
    }

    It 'names Zone Settings for the routing settings and DNS enable' {
        Get-PermissionHint -Path '/zones/z/email/routing' | Should -Match 'Zone Settings'
        Get-PermissionHint -Path '/zones/z/email/routing/dns' | Should -Match 'Zone Settings'
    }
}

Describe 'Request bodies' {
    It 'builds a literal forward rule' {
        $b = New-ForwardRuleBody -Address 'info@example.org' -Email 'club@gmail.com'
        $b.enabled | Should -BeTrue
        $b.matchers[0].type | Should -Be 'literal'
        $b.matchers[0].field | Should -Be 'to'
        $b.matchers[0].value | Should -Be 'info@example.org'
        $b.actions[0].type | Should -Be 'forward'
        @($b.actions[0].value) | Should -Be @('club@gmail.com')
    }

    It 'builds a catch-all forward whose value stays an array in JSON' {
        $json = New-CatchAllBody -Email 'club@gmail.com' | ConvertTo-Json -Depth 10 -Compress
        $json | Should -Match '"matchers":\[\{"type":"all"\}\]'
        $json | Should -Match '"value":\["club@gmail.com"\]'
    }
}

Describe 'script run against a mocked Cloudflare API' {
    # The repository and its Actions logs (and step summaries, which GitHub masks
    # do not cover) are public, so the script's own redaction is what keeps a
    # charity's inbox out of them. Run the REAL script with Invoke-RestMethod
    # replaced, and check stdout + stderr for the address on both the success and
    # the error path.
    BeforeEach {
        $global:ErMock = @{
            enabled     = $false
            addresses   = @()
            rules       = @()
            writes      = @()
            failAddress = $false
            mx          = @()
            zoneStatus  = 'active'
            catch       = @{ enabled = $false; matchers = @(@{ type = 'all' }); actions = @(@{ type = 'drop' }) }
        }
        function global:Invoke-RestMethod {
            param($Method, $Uri, $Headers, $TimeoutSec, $ErrorAction, $Body)
            $path = $Uri -replace '^https://api\.cloudflare\.com/client/v4', ''
            $b = $null
            if ($Body) { $b = $Body | ConvertFrom-Json }
            $ok = { param($r) [pscustomobject]@{ success = $true; result = $r; result_info = @{ total_pages = 1 } } }
            if ($Method -ne 'GET') { $global:ErMock.writes += "$Method $path" }
            if ($path -like '/zones?name=*') { return & $ok @(@{ id = 'Z1'; name = 'example.org' }) }
            if ($path -eq '/zones/Z1') { return & $ok @{ id = 'Z1'; status = $global:ErMock.zoneStatus; account = @{ id = 'A1' } } }
            if ($path -eq '/zones/Z1/email/routing') { return & $ok @{ enabled = $global:ErMock.enabled; status = $(if ($global:ErMock.enabled) { 'ready' } else { 'unconfigured' }) } }
            if ($path -like '/zones/Z1/dns_records*type=MX*') { return & $ok $global:ErMock.mx }
            if ($path -like '/zones/Z1/dns_records*') { return & $ok @() }
            if ($path -like '/accounts/A1/email/routing/addresses*' -and $Method -eq 'GET') { return & $ok $global:ErMock.addresses }
            if ($path -eq '/zones/Z1/email/routing/rules/catch_all' -and $Method -eq 'GET') { return & $ok $global:ErMock.catch }
            if ($path -like '/zones/Z1/email/routing/rules*' -and $Method -eq 'GET') { return & $ok $global:ErMock.rules }
            if ($path -eq '/zones/Z1/email/routing/dns') { $global:ErMock.enabled = $true; $global:ErMock.enableBody = $Body; return & $ok @() }
            if ($path -eq '/accounts/A1/email/routing/addresses') {
                if ($global:ErMock.failAddress) { throw "Cloudflare API error (POST $path): [{`"code`":1000,`"message`":`"bad address $($b.email.ToUpperInvariant())`"}]" }
                $global:ErMock.addresses += [pscustomobject]@{ id = 'D1'; email = $b.email; verified = $null }
                return & $ok @{}
            }
            if ($path -eq '/zones/Z1/email/routing/rules') { $global:ErMock.rules += $b; return & $ok @{} }
            if ($path -eq '/zones/Z1/email/routing/rules/catch_all') { $global:ErMock.catch = $b; return & $ok @{} }
            throw "unmocked $Method $path"
        }
        $env:CLOUDFLARE_API_TOKEN_FFC = 'test-token'
        $env:CLOUDFLARE_API_TOKEN_CM = ''

        # The script writes its human log with [Console]::Error.WriteLine, which
        # bypasses PowerShell's streams, so `2>&1` would not see it. Swap the
        # console's error writer to capture both stdout (the verdict) and the log.
        function Invoke-Captured {
            param([hashtable]$ScriptArgs)
            $sw = [System.IO.StringWriter]::new()
            $old = [Console]::Error
            [Console]::SetError($sw)
            try { $stdout = & $ScriptPath @ScriptArgs | Out-String }
            finally { [Console]::SetError($old) }
            return @{ Exit = $LASTEXITCODE; Text = $stdout + $sw.ToString() }
        }
    }

    AfterEach {
        Remove-Item function:global:Invoke-RestMethod -ErrorAction SilentlyContinue
        Remove-Item Env:CLOUDFLARE_API_TOKEN_FFC -ErrorAction SilentlyContinue
    }

    It 'applies the full setup and never prints the address' {
        $r = Invoke-Captured @{ Domain = 'example.org'; DestinationEmail = 'Club@Gmail.com'; Aliases = 'info' }
        $out = $r.Text
        $r.Exit | Should -Be 0
        $global:ErMock.writes | Should -Be @(
            'POST /zones/Z1/email/routing/dns',
            'POST /accounts/A1/email/routing/addresses',
            'POST /zones/Z1/email/routing/rules',
            'PUT /zones/Z1/email/routing/rules/catch_all')
        $out | Should -Not -Match '(?i)club@gmail\.com'
        $out | Should -Match ([regex]::Escape('c***@gmail.com'))
        # The apex enable must not send a 'name' (Cloudflare 2007 on the apex).
        $global:ErMock.enableBody | Should -Not -Match '"name"'
    }

    It 'reads the MX records into the plan and writes nothing over another provider' {
        $global:ErMock.mx = @(@{ type = 'MX'; name = 'example.org'; content = 'example-org.mail.protection.outlook.com' })
        $r = Invoke-Captured @{ Domain = 'example.org'; DestinationEmail = 'club@gmail.com' }
        $r.Exit | Should -Be 1
        $r.Text | Should -Match 'mail.protection.outlook.com'
        @($global:ErMock.writes).Count | Should -Be 0
    }

    It 'reads the zone status into the plan and writes nothing on a pending zone' {
        $global:ErMock.zoneStatus = 'pending'
        $r = Invoke-Captured @{ Domain = 'example.org'; DestinationEmail = 'club@gmail.com' }
        $r.Exit | Should -Be 1
        $r.Text | Should -Match 'pending'
        @($global:ErMock.writes).Count | Should -Be 0
    }

    It 'strips control characters so an input cannot inject a workflow command' {
        $r = Invoke-Captured @{ Domain = "example.org`n::warning::injected"; DestinationEmail = 'club@gmail.com'; DryRun = $true }
        ($r.Text -split "`n" | Where-Object { $_ -match '^::warning::injected' }).Count | Should -Be 0
    }

    It 'a dry run writes nothing' {
        $r = Invoke-Captured @{ Domain = 'example.org'; DestinationEmail = 'club@gmail.com'; DryRun = $true }
        $r.Exit | Should -Be 0
        @($global:ErMock.writes).Count | Should -Be 0
    }

    It 'redacts the address when a Cloudflare error echoes it back' {
        $global:ErMock.failAddress = $true
        $r = Invoke-Captured @{ Domain = 'example.org'; DestinationEmail = 'club@gmail.com' }
        $out = $r.Text
        $r.Exit | Should -Be 1
        $out | Should -Match 'bad address'
        $out | Should -Not -Match '(?i)club@gmail\.com'
    }
}
