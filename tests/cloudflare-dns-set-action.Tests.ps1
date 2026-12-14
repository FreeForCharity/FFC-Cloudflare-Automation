# Resolve-DnsSetAction: the create / update / skip decision on Update-CloudflareDns.ps1's
# SET path for the types that hold several values at one name.
#
# WHY: two real defects, both found copying centralpa4thfest.org into Cloudflare
# on 2026-12-14.
#
#   1. A-record sets OVERWROTE each other. Setting four apex addresses one run at
#      a time left ONE A record, because the single-value branch rewrites every
#      A at the name to the new address. -AddValue now adds beside them.
#   2. An MX at the wrong preference could not be corrected. Asking for
#      priority 1 over an existing record at 10 matched nothing and CREATED a
#      second record for the same host, so the zone held both.

BeforeAll {
    $script:SourcePath = (Resolve-Path (Join-Path $PSScriptRoot '..' 'Update-CloudflareDns.ps1')).Path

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
    foreach ($n in @('Normalize-TxtContent', 'Quote-TxtContent', 'Is-TxtQuoted', 'Test-DnsContentMatch', 'Resolve-MultiValueRecordMatch', 'ConvertTo-DnsRecordData', 'Test-DnsRecordDataMatch', 'Get-DnsRecordPayload', 'Resolve-DnsSetAction')) {
        . ([scriptblock]::Create((Get-FunctionFromFile -Path $script:SourcePath -Name $n).Extent.Text))
    }

    function New-Rec($id, $type, $content, $priority = $null, $proxied = $false) {
        [pscustomobject]@{ id = $id; type = $type; content = $content; priority = $priority; proxied = $proxied }
    }
}

Describe 'Resolve-DnsSetAction - MX preference' {
    It 'UPDATES the existing record when the host is present at another preference' {
        $existing = @(New-Rec 'r1' 'MX' 'aspmx.l.google.com' 10)
        $a = Resolve-DnsSetAction -Type MX -Existing $existing -DesiredContent 'aspmx.l.google.com' -Priority 1
        $a.Action | Should -Be 'update'
        $a.Record.id | Should -Be 'r1'
    }

    It 'skips when host and preference already match' {
        $existing = @(New-Rec 'r1' 'MX' 'aspmx.l.google.com' 1)
        (Resolve-DnsSetAction -Type MX -Existing $existing -DesiredContent 'aspmx.l.google.com' -Priority 1).Action |
            Should -Be 'skip'
    }

    It 'skips, and does not reset the preference, when the caller chose none' {
        $existing = @(New-Rec 'r1' 'MX' 'aspmx.l.google.com' 1)
        (Resolve-DnsSetAction -Type MX -Existing $existing -DesiredContent 'aspmx.l.google.com' -Priority $null).Action |
            Should -Be 'skip'
    }

    It 'creates when the host is not present, leaving other hosts alone' {
        $existing = @(New-Rec 'r1' 'MX' 'aspmx.l.google.com' 1)
        (Resolve-DnsSetAction -Type MX -Existing $existing -DesiredContent 'alt1.aspmx.l.google.com' -Priority 5).Action |
            Should -Be 'create'
    }

    It 'treats priority 0 as a real choice, not as "none"' {
        $existing = @(New-Rec 'r1' 'MX' 'mx.example.org' 10)
        (Resolve-DnsSetAction -Type MX -Existing $existing -DesiredContent 'mx.example.org' -Priority 0).Action |
            Should -Be 'update'
    }

    It 'creates on an empty zone ($null existing)' {
        (Resolve-DnsSetAction -Type MX -Existing $null -DesiredContent 'aspmx.l.google.com' -Priority 1).Action |
            Should -Be 'create'
    }
}

Describe 'Resolve-DnsSetAction - A/AAAA added beside existing addresses' {
    It 'creates a second apex address instead of touching the first' {
        $existing = @(New-Rec 'a1' 'A' '198.185.159.144')
        $a = Resolve-DnsSetAction -Type A -Existing $existing -DesiredContent '198.185.159.145' -Proxied $false
        $a.Action | Should -Be 'create'
    }

    It 'skips an address that is already present' {
        $existing = @(New-Rec 'a1' 'A' '198.185.159.144'), (New-Rec 'a2' 'A' '198.49.23.145')
        (Resolve-DnsSetAction -Type A -Existing $existing -DesiredContent '198.49.23.145' -Proxied $false).Action |
            Should -Be 'skip'
    }

    It 'updates only the record holding this address when just the proxy flag differs' {
        $existing = @(New-Rec 'a1' 'A' '198.185.159.144'), (New-Rec 'a2' 'A' '198.49.23.145' $null $true)
        $a = Resolve-DnsSetAction -Type A -Existing $existing -DesiredContent '198.49.23.145' -Proxied $false
        $a.Action | Should -Be 'update'
        $a.Record.id | Should -Be 'a2'
    }
}

Describe 'Resolve-DnsSetAction - TXT keeps its existing behaviour' {
    It 'skips a present value and creates a new one' {
        $existing = @(New-Rec 't1' 'TXT' '"v=spf1 include:_spf.google.com ~all"')
        (Resolve-DnsSetAction -Type TXT -Existing $existing -DesiredContent 'v=spf1 include:_spf.google.com ~all').Action |
            Should -Be 'skip'
        (Resolve-DnsSetAction -Type TXT -Existing $existing -DesiredContent 'google-site-verification=abc').Action |
            Should -Be 'create'
    }
}

Describe 'CAA and SRV' {
    It 'turns CAA text into the data object Cloudflare expects' {
        $d = ConvertTo-DnsRecordData -Type CAA -Content '0 issue "letsencrypt.org"'
        $d.flags | Should -Be 0
        $d.tag | Should -Be 'issue'
        $d.value | Should -Be 'letsencrypt.org'
    }

    It 'turns SRV text into priority, weight, port and target' {
        $d = ConvertTo-DnsRecordData -Type SRV -Content '100 1 443 sipdir.online.lync.com.'
        $d.priority | Should -Be 100
        $d.weight | Should -Be 1
        $d.port | Should -Be 443
        $d.target | Should -Be 'sipdir.online.lync.com'
    }

    It 'throws on malformed CAA and SRV instead of sending a guess' {
        { ConvertTo-DnsRecordData -Type CAA -Content '0 issue' } | Should -Throw
        { ConvertTo-DnsRecordData -Type CAA -Content '300 issue x' } | Should -Throw
        { ConvertTo-DnsRecordData -Type SRV -Content '1 2 port target' } | Should -Throw
    }

    It 'sends CAA and SRV as data, with no content and no proxied flag' {
        $p = Get-DnsRecordPayload -Type CAA -RecordName 'example.org' -Content '0 issue letsencrypt.org' -Ttl 1 -Proxied $false -Priority 10
        $p.ContainsKey('content') | Should -BeFalse
        $p.ContainsKey('proxied') | Should -BeFalse
        $p.data.tag | Should -Be 'issue'
        $p = Get-DnsRecordPayload -Type SRV -RecordName '_sip._tls.example.org' -Content '100 1 443 sipdir.online.lync.com' -Ttl 1 -Proxied $false -Priority 10
        $p.data.port | Should -Be 443
        $p.ContainsKey('priority') | Should -BeFalse
    }

    It 'skips a CAA already present and adds a second issuer beside it' {
        $existing = @([pscustomobject]@{ id = 'c1'; type = 'CAA'; data = [pscustomobject]@{ flags = 0; tag = 'issue'; value = 'letsencrypt.org' } })
        (Resolve-DnsSetAction -Type CAA -Existing $existing -DesiredContent '0 issue letsencrypt.org').Action | Should -Be 'skip'
        (Resolve-DnsSetAction -Type CAA -Existing $existing -DesiredContent '0 issue pki.goog').Action | Should -Be 'create'
    }

    It 'matches SRV on all four fields, ignoring a trailing dot' {
        $existing = @([pscustomobject]@{ id = 's1'; type = 'SRV'; data = [pscustomobject]@{ priority = 100; weight = 1; port = 443; target = 'sipdir.online.lync.com.' } })
        (Resolve-DnsSetAction -Type SRV -Existing $existing -DesiredContent '100 1 443 sipdir.online.lync.com').Action | Should -Be 'skip'
        (Resolve-DnsSetAction -Type SRV -Existing $existing -DesiredContent '100 1 5061 sipdir.online.lync.com').Action | Should -Be 'create'
    }
}

Describe 'SET path wiring' {
    # The decision is only worth testing if the SET path actually consults it
    # for A/AAAA under -AddValue and passes a priority only when one was chosen.
    BeforeAll { $script:Src = Get-Content -Raw -Path $script:SourcePath }

    It 'routes A/AAAA under -AddValue through the multi-value branch' {
        $script:Src | Should -Match ([regex]::Escape("(`$AddValue -and `$Type -in @('A', 'AAAA'))"))
    }

    It 'routes CAA and SRV through the multi-value branch, and refuses to remove them' {
        $script:Src | Should -Match ([regex]::Escape("`$Type -in @('MX', 'TXT', 'CAA', 'SRV') -or"))
        $script:Src | Should -Match 'Removing \$Type records is not supported'
    }

    It 'passes a priority to the decision only when -Priority was bound' {
        $script:Src | Should -Match ([regex]::Escape("`$PSBoundParameters.ContainsKey('Priority')) { `$Priority } else { `$null }"))
    }
}
