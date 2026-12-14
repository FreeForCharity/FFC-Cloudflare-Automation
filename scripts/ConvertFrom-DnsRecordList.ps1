# Parses the `records` input of workflow 105 (several DNS records in one run).
#
# Dot-source this file, then call ConvertFrom-DnsRecordList. It is a separate
# file, not inline in the workflow, so the parser can be tested directly.
#
# FORMAT -- one record per entry, zone-file order:
#
#   TYPE NAME CONTENT              A @ 198.49.23.145
#   MX   NAME PRIORITY HOST        MX @ 5 alt1.aspmx.l.google.com
#   TXT  NAME TEXT (may have spaces)   TXT @ v=spf1 include:_spf.google.com ~all
#
# Entries are separated by a newline or by `||` (the Actions "Run workflow"
# form only takes one line). Blank entries and entries starting with `#` are
# ignored.
#
# The WHOLE list is validated before anything is returned, and any error throws
# with every bad entry listed. That is deliberate: a parse error found halfway
# through a write loop would leave the zone half-changed, so the caller must
# not write anything until the list as a whole is known to be good.

function ConvertFrom-DnsRecordList {
    param(
        [AllowNull()][AllowEmptyString()][string]$Text,
        [int]$MaxEntries = 50
    )

    $entries = @()
    $errors = @()
    $n = 0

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
        $rest = $parts[2].Trim()
        $priority = $null

        if ($type -notin @('A', 'AAAA', 'CNAME', 'MX', 'TXT')) {
            $errors += "entry $n '$line': type '$($parts[0])' is not one of A, AAAA, CNAME, MX, TXT"
            continue
        }
        if ($name -ne '@' -and ($name.Length -gt 253 -or $name -notmatch '^[A-Za-z0-9_*]([A-Za-z0-9_.-]*[A-Za-z0-9_])?$')) {
            $errors += "entry $n '$line': name '$name' is not '@' or a valid label"
            continue
        }

        $content = $rest
        if ($type -eq 'MX') {
            $mx = $rest -split '\s+'
            $p = 0
            if ($mx.Count -ne 2 -or -not [int]::TryParse($mx[0], [ref]$p) -or $p -lt 0 -or $p -gt 65535) {
                $errors += "entry $n '$line': MX needs 'MX NAME PRIORITY HOST' with a priority from 0 to 65535"
                continue
            }
            $priority = $p
            $content = $mx[1]
        }

        # `continue` inside a switch only leaves the switch in PowerShell, so the
        # checks below record a message and the loop skips on it afterwards.
        $ip = $null
        $bad = $null
        switch ($type) {
            'A' {
                if (-not [System.Net.IPAddress]::TryParse($content, [ref]$ip) -or
                    $ip.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork -or
                    $content -notmatch '^\d{1,3}(\.\d{1,3}){3}$') {
                    $bad = "entry $n '$line': '$content' is not an IPv4 address"
                }
            }
            'AAAA' {
                if (-not [System.Net.IPAddress]::TryParse($content, [ref]$ip) -or
                    $ip.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetworkV6) {
                    $bad = "entry $n '$line': '$content' is not an IPv6 address"
                }
            }
            { $_ -in @('CNAME', 'MX') } {
                if ($content -notmatch '^[A-Za-z0-9_]([A-Za-z0-9_.-]*[A-Za-z0-9])?\.?$') {
                    $bad = "entry $n '$line': '$content' is not a host name"
                }
            }
        }
        if ($bad) { $errors += $bad; continue }

        $entries += [pscustomobject]@{
            Index    = $n
            Type     = $type
            Name     = $name
            Content  = $content
            Priority = $priority
        }
    }

    if ($n -eq 0) { $errors += 'the list holds no records' }
    if ($n -gt $MaxEntries) { $errors += "the list holds $n records; the limit for one run is $MaxEntries" }

    # A name holds one CNAME and nothing else; two in one list cannot both be
    # meant, and writing them in turn would silently keep only the last.
    $cnames = @($entries | Where-Object { $_.Type -eq 'CNAME' } | Group-Object { $_.Name.ToLowerInvariant() } |
            Where-Object { $_.Count -gt 1 })
    foreach ($g in $cnames) { $errors += "more than one CNAME for name '$($g.Name)'" }

    if ($errors.Count -gt 0) {
        throw ("records list rejected, nothing was changed:`n  - " + ($errors -join "`n  - "))
    }
    return , $entries
}
