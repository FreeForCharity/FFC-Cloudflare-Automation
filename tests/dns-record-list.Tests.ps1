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

    It 'reads CAA and SRV in the short form' {
        $l = ConvertFrom-DnsRecordList -Text 'CAA @ 0 issue letsencrypt.org || SRV _sip._tls 100 1 443 sipdir.online.lync.com'
        $l[0].Content | Should -Be '0 issue letsencrypt.org'
        $l[1].Type | Should -Be 'SRV'
        $l[1].Name | Should -Be '_sip._tls'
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
        { ConvertFrom-DnsRecordList -Text 'PTR @ host.example.org' -Zone example.org } | Should -Throw '*not supported*'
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

Describe 'ConvertFrom-DnsRecordList - zone-file (BIND) form' {
    # The cases a pasted export from a DNS host actually contains. Several were
    # found wrong in an earlier zone-file importer review, so each is pinned.

    It 'reads owner, TTL and class, and makes names relative to the zone' {
        $text = "`$ORIGIN example.org.`n`$TTL 3600`n@ 3600 IN A 192.0.2.10`nwww.example.org. IN CNAME example.org.`nblog 300 IN CNAME www"
        $l = ConvertFrom-DnsRecordList -Text $text -Zone 'example.org'
        $l.Count | Should -Be 3
        $l[0].Name | Should -Be '@'
        $l[0].Content | Should -Be '192.0.2.10'
        $l[1].Name | Should -Be 'www'
        $l[1].Content | Should -Be 'example.org'
        $l[2].Content | Should -Be 'www.example.org' -Because 'a relative target is completed with the origin'
    }

    It 'gives an indented line the previous owner instead of reading it as a junk record' {
        $text = "@ 3600 IN MX 10 mx1.example.net.`n      3600 IN MX 20 mx2.example.net.`nmail IN A 192.0.2.20`n   IN AAAA 2001:db8::20"
        $l = ConvertFrom-DnsRecordList -Text $text -Zone 'example.org'
        $l.Count | Should -Be 4
        $l[1].Name | Should -Be '@'
        $l[1].Priority | Should -Be 20
        $l[1].Content | Should -Be 'mx2.example.net'
        $l[3].Name | Should -Be 'mail'
        $l[3].Type | Should -Be 'AAAA'
    }

    It 'drops a comment after a quoted TXT without corrupting the value' {
        $l = ConvertFrom-DnsRecordList -Text '@ IN TXT "v=spf1 include:_spf.google.com ~all" ; Google SPF' -Zone 'example.org'
        $l[0].Content | Should -Be 'v=spf1 include:_spf.google.com ~all'
    }

    It 'keeps a semicolon INSIDE quotes (DKIM and DMARC use them)' {
        $l = ConvertFrom-DnsRecordList -Text '_dmarc IN TXT "v=DMARC1; p=none; rua=mailto:d@example.org"' -Zone 'example.org'
        $l[0].Content | Should -Be 'v=DMARC1; p=none; rua=mailto:d@example.org'
    }

    It 'joins a DKIM key split into several quoted strings, whole' {
        $seg1 = 'v=DKIM1; k=rsa; p=' + ('A' * 230)
        $seg2 = 'B' * 150 + 'IDAQAB'
        $l = ConvertFrom-DnsRecordList -Text "google._domainkey 3600 IN TXT `"$seg1`" `"$seg2`"" -Zone 'example.org'
        $l[0].Name | Should -Be 'google._domainkey'
        $l[0].Content | Should -Be ($seg1 + $seg2)
    }

    It 'refuses a TXT that mixes quoted strings and bare words' {
        { ConvertFrom-DnsRecordList -Text 'x IN TXT "quoted" bare' -Zone 'example.org' } | Should -Throw '*quote the whole value*'
    }

    It 'skips SOA and apex NS, and keeps going' {
        $text = "@ IN SOA ns1.host.net. admin.example.org. 1 7200 3600 1209600 3600`n@ IN NS ns1.host.net.`n@ IN A 192.0.2.10"
        $l = ConvertFrom-DnsRecordList -Text $text -Zone 'example.org' 3>$null
        $l.Count | Should -Be 1
        $l[0].Type | Should -Be 'A'
    }

    It 'reads CAA, with the quoted value unwrapped' {
        $l = ConvertFrom-DnsRecordList -Text '@ 3600 IN CAA 0 issue "letsencrypt.org"' -Zone 'example.org'
        $l[0].Type | Should -Be 'CAA'
        $l[0].Content | Should -Be '0 issue letsencrypt.org'
    }

    It 'reads SRV and completes a relative target' {
        $l = ConvertFrom-DnsRecordList -Text "_sip._tls IN SRV 100 1 443 sipdir.online.lync.com.`n_x._tcp IN SRV 10 5 5060 sip" -Zone 'example.org'
        $l[0].Name | Should -Be '_sip._tls'
        $l[0].Content | Should -Be '100 1 443 sipdir.online.lync.com'
        $l[1].Content | Should -Be '10 5 5060 sip.example.org'
    }

    It 'refuses a malformed CAA or SRV' {
        { ConvertFrom-DnsRecordList -Text '@ IN CAA 0 issue' -Zone 'example.org' } | Should -Throw '*CAA needs*'
        { ConvertFrom-DnsRecordList -Text '@ IN CAA 0 bogus "x"' -Zone 'example.org' } | Should -Throw '*issuewild*'
        { ConvertFrom-DnsRecordList -Text '_s._tcp IN SRV 1 2 70000 t.example.org.' -Zone 'example.org' } | Should -Throw '*PRIORITY WEIGHT PORT TARGET*'
    }

    It 'refuses types this workflow cannot write (delegated NS, PTR) by name' {
        { ConvertFrom-DnsRecordList -Text 'sub IN NS ns1.other.net.' -Zone 'example.org' } | Should -Throw '*NS is not supported*'
        { ConvertFrom-DnsRecordList -Text 'x IN PTR host.example.org.' -Zone 'example.org' } | Should -Throw '*PTR is not supported*'
    }

    It 'refuses a name outside the zone, a parenthesised record and an unterminated quote' {
        { ConvertFrom-DnsRecordList -Text 'other.net. IN A 192.0.2.1' -Zone 'example.org' } | Should -Throw '*outside the zone*'
        { ConvertFrom-DnsRecordList -Text '@ IN TXT ( "a"' -Zone 'example.org' } | Should -Throw '*parentheses*'
        { ConvertFrom-DnsRecordList -Text '@ IN TXT "never closed' -Zone 'example.org' } | Should -Throw '*unterminated*'
    }

    It 'refuses a CNAME beside another record at the same name' {
        { ConvertFrom-DnsRecordList -Text "www IN CNAME example.org.`nwww IN TXT `"x`"" -Zone 'example.org' } |
            Should -Throw '*must stand alone*'
    }

    It 'needs the zone name for a zone-file list' {
        { ConvertFrom-DnsRecordList -Text '@ IN A 192.0.2.10' } | Should -Throw '*needs the zone name*'
    }
}
