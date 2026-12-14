# Parses the `records` input of workflow 105 (several DNS records in one run).
#
# Dot-source this file, then call ConvertFrom-DnsRecordList. It is a separate
# file, not inline in the workflow, so the parser can be tested directly.
#
# Two input formats are accepted, decided for the whole list:
#
# 1. SHORT form, one record per entry, type first:
#
#      A @ 198.49.23.145
#      MX @ 5 alt1.aspmx.l.google.com
#      TXT @ v=spf1 include:_spf.google.com ~all     (spaces kept)
#      CAA @ 0 issue letsencrypt.org
#      SRV _sip._tls 100 1 443 sipdir.online.lync.com  (priority weight port target)
#
#    Entries are separated by a newline or by `||` (the Actions "Run workflow"
#    form only takes one line).
#
# 2. ZONE-FILE (BIND) form, as exported by most DNS hosts:
#
#      $ORIGIN example.org.
#      @        3600 IN A     192.0.2.10
#               3600 IN MX    10 mail.example.org.   ; owner inherited
#      www           IN CNAME example.org.
#      sel._domainkey IN TXT  "v=DKIM1; k=rsa; " "p=MIIB..."
#
#    Owner names may be relative, `@`, or absolute (trailing dot). A line that
#    starts with whitespace reuses the previous owner, as in BIND. Comments
#    after `;` are dropped, but never inside a quoted string. A TXT value made
#    of several quoted strings is joined, which is how a long DKIM key is
#    written. TTLs are read and ignored: records are created with automatic TTL.
#    SOA and apex NS lines are skipped (Cloudflare manages both) and reported.
#    Multi-line records in parentheses, and types other than A, AAAA, CNAME,
#    MX, TXT, CAA and SRV (delegated NS, PTR, ...), are refused rather than
#    guessed at.
#
# The input is a zone file when any record line does not start with a record
# type (it starts with an owner name, a directive, or whitespace).
#
# The WHOLE list is validated before anything is returned, and any error throws
# with every bad entry listed. That is deliberate: a parse error found halfway
# through a write loop would leave the zone half-changed, so the caller must
# not write anything until the list as a whole is known to be good.

$script:DnsListTypes = @('A', 'AAAA', 'CNAME', 'MX', 'TXT', 'CAA', 'SRV')

function Split-DnsZoneLine {
    # Splits one zone-file line into tokens, honouring double quotes and
    # backslash escapes, and dropping a `;` comment that is outside quotes.
    # Quoted tokens come back with Quoted = $true so TXT can tell a quoted
    # string from a bare word. Throws on an unterminated quote.
    param([string]$Line)

    $tokens = New-Object System.Collections.Generic.List[object]
    $sb = New-Object System.Text.StringBuilder
    $inQuote = $false
    $quotedToken = $false
    $have = $false
    $i = 0
    while ($i -lt $Line.Length) {
        $c = $Line[$i]
        if ($inQuote) {
            if ($c -eq '\' -and $i + 1 -lt $Line.Length) { [void]$sb.Append($Line[$i + 1]); $i += 2; continue }
            if ($c -eq '"') { $inQuote = $false; $i++; continue }
            [void]$sb.Append($c); $i++; continue
        }
        if ($c -eq ';') { break }
        if ($c -eq '"') { $inQuote = $true; $quotedToken = $true; $have = $true; $i++; continue }
        if ([char]::IsWhiteSpace($c)) {
            if ($have) { $tokens.Add([pscustomobject]@{ Text = $sb.ToString(); Quoted = $quotedToken }) }
            [void]$sb.Clear(); $have = $false; $quotedToken = $false; $i++; continue
        }
        [void]$sb.Append($c); $have = $true; $i++
    }
    if ($inQuote) { throw 'unterminated quoted string' }
    if ($have) { $tokens.Add([pscustomobject]@{ Text = $sb.ToString(); Quoted = $quotedToken }) }
    return , $tokens.ToArray()
}

function ConvertTo-DnsRelativeName {
    # Owner name -> '@' or a name relative to the zone. Returns $null when an
    # absolute name lies outside the zone.
    param([string]$Raw, [string]$Origin, [string]$Zone)

    $full = if ($Raw -eq '@') { $Origin }
    elseif ($Raw.EndsWith('.')) { $Raw.TrimEnd('.') }
    else { "$Raw.$Origin" }
    $full = $full.ToLowerInvariant()
    $z = $Zone.ToLowerInvariant()
    if ($full -eq $z) { return '@' }
    if ($full.EndsWith(".$z")) { return $full.Substring(0, $full.Length - $z.Length - 1) }
    return $null
}

function ConvertTo-DnsTargetHost {
    # A host in CNAME/MX rdata: absolute (trailing dot) loses the dot; a
    # relative one is completed with the origin, as BIND would.
    param([string]$Raw, [string]$Origin)
    if ($Raw -eq '@') { return $Origin }
    if ($Raw.EndsWith('.')) { return $Raw.TrimEnd('.') }
    return "$Raw.$Origin"
}

function Test-DnsListValue {
    # Content checks shared by both formats. Returns an error message or $null.
    param([string]$Type, [string]$Content)
    $ip = $null
    switch ($Type) {
        'A' {
            if (-not [System.Net.IPAddress]::TryParse($Content, [ref]$ip) -or
                $ip.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork -or
                $Content -notmatch '^\d{1,3}(\.\d{1,3}){3}$') { return "'$Content' is not an IPv4 address" }
        }
        'AAAA' {
            if (-not [System.Net.IPAddress]::TryParse($Content, [ref]$ip) -or
                $ip.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetworkV6) { return "'$Content' is not an IPv6 address" }
        }
        { $_ -in @('CNAME', 'MX') } {
            if ($Content -notmatch '^[A-Za-z0-9_]([A-Za-z0-9_.-]*[A-Za-z0-9])?\.?$') { return "'$Content' is not a host name" }
        }
        'TXT' {
            if ([string]::IsNullOrEmpty($Content)) { return 'the TXT value is empty' }
        }
        'CAA' {
            if ($Content -notmatch '^(\d{1,3})\s+(issue|issuewild|iodef)\s+\S' -or [int]$Matches[1] -gt 255) {
                return "'$Content' is not 'FLAGS(0-255) issue|issuewild|iodef VALUE'"
            }
        }
        'SRV' {
            $f = $Content -split '\s+'
            $ok = $f.Count -eq 4
            for ($k = 0; $ok -and $k -lt 3; $k++) {
                $v = 0
                $ok = [int]::TryParse($f[$k], [ref]$v) -and $v -ge 0 -and $v -le 65535
            }
            if (-not $ok -or $f[3] -notmatch '^[A-Za-z0-9_]([A-Za-z0-9_.-]*[A-Za-z0-9])?\.?$') {
                return "'$Content' is not 'PRIORITY WEIGHT PORT TARGET'"
            }
        }
        default { return "type '$Type' is not one of A, AAAA, CNAME, MX, TXT, CAA, SRV" }
    }
    return $null
}

function ConvertFrom-DnsRecordList {
    param(
        [AllowNull()][AllowEmptyString()][string]$Text,
        # The zone the records belong to. Needed for the zone-file form, whose
        # names may be absolute; optional for the short form.
        [string]$Zone = '',
        [int]$MaxEntries = 50
    )

    if ($null -eq $Text) { $Text = '' }
    $Zone = $Zone.Trim().TrimEnd('.')

    # Format detection: one record line that does not begin with a known type.
    $isZoneFile = $false
    foreach ($raw in ($Text -split "\r?\n")) {
        $t = $raw.TrimStart()
        if ($t -eq '' -or $t.StartsWith('#') -or $t.StartsWith(';')) { continue }
        if ($raw -match '^\s' -or $t.StartsWith('$')) { $isZoneFile = $true; break }
        $first = ($t -split '\s+')[0]
        if ($first.ToUpperInvariant() -notin $script:DnsListTypes) { $isZoneFile = $true; break }
    }

    $entries = @()
    $errors = @()
    $skipped = @()
    $n = 0

    if ($isZoneFile) {
        if (-not $Zone) { throw 'records list rejected, nothing was changed: a zone-file list needs the zone name' }
        $origin = $Zone.ToLowerInvariant()
        $lastOwner = $null
        $lineNo = 0
        foreach ($raw in ($Text -split "\r?\n")) {
            $lineNo++
            $where = "line $lineNo"
            try { $tok = Split-DnsZoneLine -Line $raw } catch { $errors += "${where}: $($_.Exception.Message)"; continue }
            if ($tok.Count -eq 0 -or $tok[0].Text.StartsWith('#')) { continue }
            $words = @($tok | ForEach-Object { $_.Text })

            if ($words[0] -eq '$ORIGIN') {
                if ($words.Count -lt 2) { $errors += "${where}: `$ORIGIN needs a name"; continue }
                $o = $words[1].TrimEnd('.').ToLowerInvariant()
                if ($o -ne $Zone.ToLowerInvariant() -and -not $o.EndsWith(".$($Zone.ToLowerInvariant())")) {
                    $errors += "${where}: `$ORIGIN $o is outside the zone $Zone"; continue
                }
                $origin = $o; continue
            }
            if ($words[0].StartsWith('$')) { continue }   # $TTL and the like
            if (@($tok | Where-Object { -not $_.Quoted -and $_.Text -match '[()]' }).Count -gt 0) {
                $errors += "${where}: multi-line records in parentheses are not supported; put the record on one line"; continue
            }

            # Owner: inherited when the line starts with whitespace.
            $i = 0
            if ($raw -match '^\s') {
                if (-not $lastOwner) { $errors += "${where}: no owner name to inherit"; continue }
                $owner = $lastOwner
            }
            else {
                $owner = $words[0]; $i = 1
            }
            # Optional TTL and class, in either order.
            for ($k = 0; $k -lt 2 -and $i -lt $words.Count; $k++) {
                if ($words[$i] -match '^\d+[smhdwSMHDW]?$' -or $words[$i].ToUpperInvariant() -in @('IN', 'CH', 'HS')) { $i++ }
            }
            if ($i -ge $words.Count) { $errors += "${where}: no record type"; continue }
            $type = $words[$i].ToUpperInvariant(); $i++
            $rdata = @($tok | Select-Object -Skip $i)

            $name = ConvertTo-DnsRelativeName -Raw $owner -Origin $origin -Zone $Zone
            if ($null -eq $name) { $errors += "${where}: $owner is outside the zone $Zone"; continue }
            $lastOwner = if ($owner -eq '@') { "$origin." } elseif ($owner.EndsWith('.')) { $owner } else { "$owner.$origin." }

            if ($type -eq 'SOA' -or ($type -eq 'NS' -and $name -eq '@')) {
                $skipped += "${where}: $type at $name skipped (Cloudflare manages it)"; continue
            }
            if ($type -notin $script:DnsListTypes) {
                $errors += "${where}: type $type is not supported by this workflow (A, AAAA, CNAME, MX, TXT, CAA, SRV)"; continue
            }
            if ($rdata.Count -eq 0) { $errors += "${where}: $type has no value"; continue }

            $priority = $null
            $content = $null
            $shape = $null
            switch ($type) {
                'TXT' {
                    if ($rdata.Count -gt 1 -and @($rdata | Where-Object { -not $_.Quoted }).Count -gt 0) {
                        $shape = 'TXT has unquoted words beside other values; quote the whole value'
                    }
                    else { $content = ($rdata | ForEach-Object { $_.Text }) -join '' }
                }
                'MX' {
                    $p = 0
                    if ($rdata.Count -ne 2 -or -not [int]::TryParse($rdata[0].Text, [ref]$p) -or $p -lt 0 -or $p -gt 65535) {
                        $shape = "MX needs '<priority 0-65535> <host>'"
                    }
                    else { $priority = $p; $content = ConvertTo-DnsTargetHost -Raw $rdata[1].Text -Origin $origin }
                }
                'CAA' {
                    if ($rdata.Count -ne 3) { $shape = "CAA needs '<flags> <tag> <value>'" }
                    else { $content = '{0} {1} {2}' -f $rdata[0].Text, $rdata[1].Text.ToLowerInvariant(), $rdata[2].Text }
                }
                'SRV' {
                    if ($rdata.Count -ne 4) { $shape = "SRV needs '<priority> <weight> <port> <target>'" }
                    else { $content = '{0} {1} {2} {3}' -f $rdata[0].Text, $rdata[1].Text, $rdata[2].Text, (ConvertTo-DnsTargetHost -Raw $rdata[3].Text -Origin $origin) }
                }
                'CNAME' {
                    if ($rdata.Count -ne 1) { $shape = 'CNAME takes exactly one value' }
                    else { $content = ConvertTo-DnsTargetHost -Raw $rdata[0].Text -Origin $origin }
                }
                default {
                    if ($rdata.Count -ne 1) { $shape = "$type takes exactly one value" }
                    else { $content = $rdata[0].Text }
                }
            }
            if ($shape) { $errors += "${where}: $shape"; continue }
            $bad = Test-DnsListValue -Type $type -Content $content
            if ($bad) { $errors += "${where}: $bad"; continue }

            $n++
            $entries += [pscustomobject]@{ Index = $n; Type = $type; Name = $name; Content = $content; Priority = $priority }
        }
    }
    else {
        foreach ($raw in ($Text -split "\r?\n|\|\|")) {
            $line = $raw.Trim()
            if ($line -eq '' -or $line.StartsWith('#')) { continue }
            $n++

            $parts = $line -split '\s+', 3
            if ($parts.Count -lt 3) {
                $errors += "entry $n '$line': expected 'TYPE NAME CONTENT'"
                continue
            }
            $type = $parts[0].ToUpperInvariant()
            $name = $parts[1]
            $content = $parts[2].Trim()
            $priority = $null

            if ($name -ne '@' -and ($name.Length -gt 253 -or $name -notmatch '^[A-Za-z0-9_*]([A-Za-z0-9_.-]*[A-Za-z0-9_])?$')) {
                $errors += "entry $n '$line': name '$name' is not '@' or a valid label"
                continue
            }
            if ($type -eq 'MX') {
                $mx = $content -split '\s+'
                $p = 0
                if ($mx.Count -ne 2 -or -not [int]::TryParse($mx[0], [ref]$p) -or $p -lt 0 -or $p -gt 65535) {
                    $errors += "entry $n '$line': MX needs 'MX NAME PRIORITY HOST' with a priority from 0 to 65535"
                    continue
                }
                $priority = $p
                $content = $mx[1]
            }
            $bad = Test-DnsListValue -Type $type -Content $content
            if ($bad) { $errors += "entry $n '$line': $bad"; continue }

            $entries += [pscustomobject]@{ Index = $n; Type = $type; Name = $name; Content = $content; Priority = $priority }
        }
    }

    foreach ($s in $skipped) { Write-Warning $s }

    if ($n -eq 0 -and $errors.Count -eq 0) { $errors += 'the list holds no records' }
    if ($n -gt $MaxEntries) { $errors += "the list holds $n records; the limit for one run is $MaxEntries" }

    # A name that holds a CNAME holds nothing else, and two CNAMEs for one name
    # cannot both be meant: writing them in turn would silently keep the last.
    foreach ($g in ($entries | Group-Object { $_.Name.ToLowerInvariant() })) {
        $c = @($g.Group | Where-Object { $_.Type -eq 'CNAME' })
        if ($c.Count -gt 1) { $errors += "more than one CNAME for name '$($g.Name)'" }
        elseif ($c.Count -eq 1 -and $g.Count -gt 1) { $errors += "name '$($g.Name)' has a CNAME and other records; a CNAME must stand alone" }
    }

    if ($errors.Count -gt 0) {
        throw ("records list rejected, nothing was changed:`n  - " + ($errors -join "`n  - "))
    }
    return , $entries
}
