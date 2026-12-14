# ConvertFrom-DnsRecordList: the parser behind workflow 105's `records` input.
#
# WHY: the list is the only thing standing between a pasted block of text and a
# run of live writes to a zone, all behind ONE approval. Two properties matter
# most and are pinned here: every bad entry is reported, and NOTHING is returned
# when any entry is bad, so the workflow never starts a write loop it cannot
# finish.

BeforeAll {
    . (Join-Path $PSScriptRoot '..' 'scripts' 'ConvertFrom-DnsRecordList.ps1')
}

Describe 'ConvertFrom-DnsRecordList - accepted input' {
    It 'parses the Google Workspace MX set with each priority' {
        $l = ConvertFrom-DnsRecordList -Text "MX @ 1 aspmx.l.google.com`nMX @ 5 alt1.aspmx.l.google.com`nMX @ 10 alt4.aspmx.l.google.com"
        $l.Count | Should -Be 3
        $l[0].Type | Should -Be 'MX'
        $l[0].Priority | Should -Be 1
        $l[0].Content | Should -Be 'aspmx.l.google.com'
        $l[1].Priority | Should -Be 5
        $l[2].Priority | Should -Be 10
    }

    It 'keeps the spaces inside a TXT value' {
        $l = ConvertFrom-DnsRecordList -Text 'TXT @ v=spf1 include:_spf.google.com ~all'
        $l[0].Content | Should -Be 'v=spf1 include:_spf.google.com ~all'
        $l[0].Priority | Should -BeNullOrEmpty
    }

    It 'keeps a semicolon inside a TXT value (DKIM, DMARC) instead of splitting on it' {
        $l = ConvertFrom-DnsRecordList -Text 'TXT _dmarc v=DMARC1; p=none; rua=mailto:x@example.org || A @ 198.49.23.145'
        $l.Count | Should -Be 2
        $l[0].Content | Should -Be 'v=DMARC1; p=none; rua=mailto:x@example.org'
    }

    It 'splits on || so the one-line Run workflow form can carry a list' {
        $l = ConvertFrom-DnsRecordList -Text 'A @ 198.49.23.144 || A @ 198.49.23.145 || CNAME www ext-sq.squarespace.com'
        $l.Count | Should -Be 3
        $l[2].Type | Should -Be 'CNAME'
        $l[2].Name | Should -Be 'www'
    }

    It 'skips blank and # comment entries, and numbers only real entries' {
        $l = ConvertFrom-DnsRecordList -Text "# apex`n`nA @ 198.49.23.145`n   `nAAAA @ 2001:db8::1"
        $l.Count | Should -Be 2
        $l[1].Index | Should -Be 2
        $l[1].Type | Should -Be 'AAAA'
    }

    It 'upper-cases the type' {
        (ConvertFrom-DnsRecordList -Text 'mx @ 5 alt2.aspmx.l.google.com')[0].Type | Should -Be 'MX'
    }

    It 'returns an array even for one entry' {
        $l = ConvertFrom-DnsRecordList -Text 'A @ 198.49.23.145'
        , $l | Should -BeOfType [object[]]
        $l.Count | Should -Be 1
    }
}

Describe 'ConvertFrom-DnsRecordList - rejected input' {
    It 'rejects an MX without a priority instead of guessing 10' {
        { ConvertFrom-DnsRecordList -Text 'MX @ alt3.aspmx.l.google.com' } | Should -Throw '*PRIORITY*'
    }

    It 'rejects an out-of-range MX priority' {
        { ConvertFrom-DnsRecordList -Text 'MX @ 70000 alt3.aspmx.l.google.com' } | Should -Throw '*0 to 65535*'
    }

    It 'rejects a bad address, unknown type and bad name' {
        { ConvertFrom-DnsRecordList -Text 'A @ 198.49.23' } | Should -Throw '*IPv4*'
        { ConvertFrom-DnsRecordList -Text 'AAAA @ 198.49.23.145' } | Should -Throw '*IPv6*'
        { ConvertFrom-DnsRecordList -Text 'SRV @ 1 2 3 x.example.org' } | Should -Throw '*not one of*'
        { ConvertFrom-DnsRecordList -Text 'A bad/name 198.49.23.145' } | Should -Throw '*valid label*'
        { ConvertFrom-DnsRecordList -Text 'CNAME www two words' } | Should -Throw '*host name*'
    }

    It 'rejects two CNAMEs for one name' {
        { ConvertFrom-DnsRecordList -Text 'CNAME www a.example.org || CNAME WWW b.example.org' } |
            Should -Throw '*more than one CNAME*'
    }

    It 'rejects an empty list and an over-long one' {
        { ConvertFrom-DnsRecordList -Text '' } | Should -Throw '*no records*'
        { ConvertFrom-DnsRecordList -Text "# only a comment" } | Should -Throw '*no records*'
        $many = (1..51 | ForEach-Object { "TXT t$_ v=$_" }) -join "`n"
        { ConvertFrom-DnsRecordList -Text $many } | Should -Throw '*limit*'
    }

    It 'reports EVERY bad entry and returns nothing when one entry in a good list is bad' {
        $text = "A @ 198.49.23.145`nMX @ alt3.aspmx.l.google.com`nA @ 999.1.1.1`nTXT @ ok"
        $err = $null
        $out = $null
        try { $out = ConvertFrom-DnsRecordList -Text $text } catch { $err = $_.Exception.Message }
        $out | Should -BeNullOrEmpty
        $err | Should -Match 'nothing was changed'
        $err | Should -Match 'entry 2'
        $err | Should -Match 'entry 3'
        $err | Should -Not -Match 'entry 1 '
        $err | Should -Not -Match 'entry 4'
    }
}
