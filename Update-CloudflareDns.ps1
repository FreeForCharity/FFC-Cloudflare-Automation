<#
.SYNOPSIS
    Cloudflare DNS Management Tool (PowerShell Edition)

.DESCRIPTION
    A comprehensive utility to manage Cloudflare DNS records via the API.
    Designed to replace update_dns.py for GitHub Actions and local Windows usage.
    Supports Create, Update (Upsert), Delete, and Get operations for A, AAAA, CNAME, MX, and TXT records.

.PARAMETER Zone
    The domain name (zone) to manage (e.g., "example.org").

.PARAMETER Name
    The DNS record name. Use "@" for the root domain.
    Example: "www" or "staging".

.PARAMETER Type
    DNS Record type. Supported: A, AAAA, CNAME, MX, TXT, CAA, SRV.
    CAA and SRV can be SET (added beside existing ones) but not removed here.

.PARAMETER Content
    The content of the record (IP address, Target domain, Text value).
    CAA: 'FLAGS TAG VALUE', e.g. '0 issue letsencrypt.org'.
    SRV: 'PRIORITY WEIGHT PORT TARGET', e.g. '100 1 443 sipdir.online.lync.com';
    the -Name carries the service and protocol, e.g. '_sip._tls'.

.PARAMETER ZoneStatus
    Print the zone's Cloudflare status (pending, active, ...) and stop.

.PARAMETER Priority
    Priority for MX records. Defaults to 10.

.PARAMETER AddValue
    A/AAAA only. Add this address ALONGSIDE any existing records of the same
    type at the name, instead of rewriting every one of them to it. Use it to
    build a multi-address set such as the four apex A records of a hosted site:
    without it, setting the second address overwrites the first. Skips when the
    address is already present. MX and TXT are always multi-value and ignore it.

.PARAMETER Ttl
    Time to Live in seconds. Default is 1 (Auto).

.PARAMETER Proxied
    Switch to enable Cloudflare Proxy (Orange Cloud). Default is DNS Only (Grey Cloud).

.PARAMETER Token
    Cloudflare API Token.
    If omitted, the script will use one of:
    - $env:CLOUDFLARE_API_TOKEN (single-token mode)
    - $env:CLOUDFLARE_API_TOKEN_FFC / $env:CLOUDFLARE_API_TOKEN_CM (dual-token mode; auto-detects which can access the zone)

.PARAMETER DryRun
    Preview changes without applying them.

.PARAMETER Remove
    Delete the specified record(s).

.PARAMETER List
    List records for the zone/name.

.PARAMETER MailProvider
    Overrides the registry for one run: 'Microsoft365', 'Google', or
    'Unchanged'. Used by -EnforceStandard and -Audit. Omit it and the provider
    comes from -MailProviderRegistry, which is the normal path.

    THE DEFAULT IS NO CHANGE. A domain that is neither listed in the registry
    nor named here has its mail records left completely alone — no MX, no SPF,
    no service records are created, changed or deleted for it.

    A managed domain is on EXACTLY ONE provider — the record set is matched and
    applied as a unit, never mixed. With -EnforceStandard the resolved provider's
    MX/SPF (and, for M365, its service CNAMEs and Teams SRVs) are created
    first, then the OTHER provider's mail records are removed, so the zone
    never sits with two live MX sets pointing at different providers.

    SPF is rewritten in place rather than duplicated: a second v=spf1 TXT is a
    permerror, so the foreign include is swapped out of the existing record.

    DKIM is deliberately out of scope. A Google DKIM key is generated in the
    Google Admin console and cannot be derived here, so google._domainkey is
    never created and an existing one is never deleted.

.PARAMETER MailProviderRegistry
    Path to the domain -> provider registry (default: data/mail-providers.json
    next to this script). Anything not listed resolves to the file's 'default',
    which is microsoft365.

    Listing a domain is what opts it in to mail enforcement at all; the
    file's 'default' is 'unchanged', so an unlisted domain is never touched.
    A missing file therefore means "manage nobody's mail". A MALFORMED file
    THROWS rather than falling back, because a silent fallback on a file that
    was meant to list providers is indistinguishable from an empty one.

    Moving a listed domain between providers additionally requires
    -ConfirmMailProviderChange. Editing this file records intent; it does not
    authorise the move on its own.

.EXAMPLE
    # Cut a zone over to Google Workspace mail (preview first)
    .\Update-CloudflareDns.ps1 -Zone example.org -EnforceStandard -MailProvider Google -DryRun

.EXAMPLE
    # Create/Update an A record (Grey Cloud)
    .\Update-CloudflareDns.ps1 -Zone example.org -Name staging -Type A -Content 203.0.113.42

.EXAMPLE
    # Create/Update WWW as Orange Cloud
    .\Update-CloudflareDns.ps1 -Zone example.org -Name www -Type CNAME -Content example.org -Proxied

.EXAMPLE
    # Create MX Record
    .\Update-CloudflareDns.ps1 -Zone example.org -Name @ -Type MX -Content mail.example.org -Priority 0

.EXAMPLE
    # Setup GitHub Pages (Apex)
    .\Update-CloudflareDns.ps1 -Zone example.org -Name @ -Type A -Content 185.199.108.153

.EXAMPLE
    # Delete a record
    .\Update-CloudflareDns.ps1 -Zone example.org -Name staging -Remove
#>
[CmdletBinding(DefaultParameterSetName = 'Set')]
param(
    [Parameter(Mandatory = $true, HelpMessage = "The Zone/Domain name (e.g. example.org)")]
    [string]$Zone,

    [Parameter(ParameterSetName = 'Set', Mandatory = $true)]
    [Parameter(ParameterSetName = 'Get')]
    [Parameter(ParameterSetName = 'Remove', Mandatory = $true)]
    [string]$Name,

    [Parameter(ParameterSetName = 'Set', Mandatory = $true)]
    [Parameter(ParameterSetName = 'Get')]
    [Parameter(ParameterSetName = 'Remove')]
    [ValidateSet('A', 'AAAA', 'CNAME', 'MX', 'TXT', 'CAA', 'SRV')]
    [string]$Type,

    [Parameter(ParameterSetName = 'Set', Mandatory = $true)]
    [Parameter(ParameterSetName = 'Remove')]
    [string]$Content,

    [Parameter(ParameterSetName = 'Set')]
    [int]$Priority = 10,

    [Parameter(ParameterSetName = 'Set')]
    [int]$Ttl = 1, # 1 = Auto

    [Parameter(ParameterSetName = 'Set')]
    [switch]$Proxied,

    [Parameter(ParameterSetName = 'Set')]
    [switch]$AddValue,

    [Parameter(ParameterSetName = 'Remove', Mandatory = $true)]
    [switch]$Remove,

    [Parameter(ParameterSetName = 'Get', Mandatory = $true)]
    [switch]$List,

    [Parameter(ParameterSetName = 'Audit', Mandatory = $true)]
    [switch]$Audit,

    [Parameter(ParameterSetName = 'Enforce', Mandatory = $true)]
    [switch]$EnforceStandard,

    [Parameter(ParameterSetName = 'Enforce')]
    [switch]$GitHubPagesOnly,

    [Parameter(ParameterSetName = 'Enforce')]
    [Parameter(ParameterSetName = 'Audit')]
    [switch]$ProxyGitHubPages,

    # Which mail provider the zone's MX/SPF/service records should follow.
    # Defaults to Microsoft365 so existing fleet enforcement is unchanged.
    # On -EnforceStandard this is a CUTOVER: the other provider's mail records
    # are removed once the desired set is in place. On -Audit it selects what to
    # audit AGAINST. When omitted, both paths resolve the domain from
    # -MailProviderRegistry; neither auto-detects from the zone's own MX.
    [Parameter(ParameterSetName = 'Enforce')]
    [Parameter(ParameterSetName = 'Audit')]
    [ValidateSet('Microsoft365', 'Google', 'Unchanged')]
    [string]$MailProvider = 'Unchanged',

    # Domain -> provider registry. Omitted callers get data/mail-providers.json
    # next to this script; -MailProvider still overrides it per run.
    [Parameter(ParameterSetName = 'Enforce')]
    [Parameter(ParameterSetName = 'Audit')]
    [string]$MailProviderRegistry = (Join-Path $PSScriptRoot 'data/mail-providers.json'),

    # Typed confirmation to MOVE a domain's mail between providers. Must equal
    # the zone name. Required whenever the zone's live provider differs from the
    # one it resolves to — no matter where that came from, registry included.
    #
    # The registry states policy; this states "yes, move it, now". Keeping them
    # separate is what stops a routine enforcement run from migrating mail as a
    # side effect of some unrelated fix.
    [Parameter(ParameterSetName = 'Enforce')]
    [string]$ConfirmMailProviderChange,

    [Parameter(ParameterSetName = 'ExportAll', Mandatory = $true)]
    [switch]$ExportAll,

    [Parameter(ParameterSetName = 'Status', Mandatory = $true)]
    [switch]$ZoneStatus,

    [Parameter(ParameterSetName = 'ExportAll')]
    [string]$OutputFile = 'dns_records_full.csv',

    [string]$Token,

    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
$ApiBase = 'https://api.cloudflare.com/client/v4'

# Shared Cloudflare helpers (#778): single source for the GitHub Pages IP sets
# and the www CNAME target. NOTE: this engine intentionally keeps its own
# richer Invoke-CfApi (defined below, which overrides the library's version);
# converging the REST plumbing is deferred to a follow-up to keep this change
# reviewable.
. (Join-Path $PSScriptRoot 'scripts/cloudflare-api-common.ps1')

# Guard the -ProxyGitHubPages footgun (evidence: first live cutover, #774).
if ($ProxyGitHubPages) {
    Write-Warning "-ProxyGitHubPages is set: proxied (orange-cloud) apex records MASK GitHub Pages behind Cloudflare edge IPs and BLOCK Let's Encrypt certificate issuance for the custom domain (observed live during the first cutover — issue #774). The FFC GitHub Pages standard is DNS-only (grey cloud); only proceed if you intend Cloudflare to front this site."
}

# --- Authenticate ---
function Get-AuthToken {
    param([AllowNull()][string]$ZoneName)

    if ($Token) { return $Token.Trim() }

    $candidates = @(
        $env:CLOUDFLARE_API_TOKEN,
        $env:CLOUDFLARE_API_TOKEN_FFC,
        $env:CLOUDFLARE_API_TOKEN_CM
    ) | Where-Object { -not [string]::IsNullOrWhiteSpace($_) } | ForEach-Object { $_.Trim() } | Select-Object -Unique

    if ($candidates.Count -eq 0) {
        throw 'Cloudflare API token not found. Pass -Token or set CLOUDFLARE_API_TOKEN, CLOUDFLARE_API_TOKEN_FFC, or CLOUDFLARE_API_TOKEN_CM.'
    }

    if ($candidates.Count -eq 1 -or [string]::IsNullOrWhiteSpace($ZoneName)) {
        return $candidates[0]
    }

    foreach ($cand in $candidates) {
        if (Test-ZoneAccess -ZoneName $ZoneName -CandidateToken $cand) {
            return $cand
        }
    }

    throw "Cloudflare API token not found for zone '$ZoneName'. Pass -Token or set the correct CLOUDFLARE_API_TOKEN_* environment variable for that zone."
}

function Test-ZoneAccess {
    param(
        [Parameter(Mandatory = $true)][string]$ZoneName,
        [Parameter(Mandatory = $true)][string]$CandidateToken
    )

    try {
        $headers = @{ Authorization = "Bearer $CandidateToken"; 'Content-Type' = 'application/json' }
        $encoded = [uri]::EscapeDataString($ZoneName)
        $uri = "$ApiBase/zones?name=$encoded"
        $resp = Invoke-RestMethod -Method Get -Uri $uri -Headers $headers -ErrorAction Stop -TimeoutSec 30
        return ($resp.success -and $resp.result -and $resp.result.Count -gt 0)
    }
    catch {
        return $false
    }
}

$AuthToken = Get-AuthToken -ZoneName $Zone
if (-not $AuthToken) { Write-Error "No Cloudflare API Token provided."; exit 1 }

$Headers = @{
    'Authorization' = "Bearer $AuthToken"
    'Content-Type'  = 'application/json'
}

# --- Helper Functions ---

function Invoke-CfApi {
    param(
        [string]$Method,
        [string]$Uri,
        [hashtable]$Body = $null,
        [hashtable]$Params = $null
    )

    $requestParams = @{
        Method      = $Method
        Uri         = "$ApiBase$Uri"
        Headers     = $Headers
        ContentType = 'application/json'
        TimeoutSec  = 30
    }

    if ($Body) { $requestParams['Body'] = ($Body | ConvertTo-Json -Depth 10 -Compress) }
    
    # Append Query Params
    if ($Params) {
        $queryString = ($Params.Keys | ForEach-Object { "$_=$($Params[$_])" }) -join '&'
        $requestParams['Uri'] += "?$queryString"
    }

    # In PowerShell 7+, we can use Invoke-WebRequest -SkipHttpErrorCheck to reliably capture
    # HTTP status codes and the raw JSON error body from Cloudflare. This makes diagnostics
    # (like DMARC Management enablement) much clearer.
    $canSkipHttpErrors = $false
    try {
        $canSkipHttpErrors = (Get-Command Invoke-WebRequest -ErrorAction Stop).Parameters.ContainsKey('SkipHttpErrorCheck')
    }
    catch {
        $canSkipHttpErrors = $false
    }

    if ($canSkipHttpErrors) {
        $iwrParams = @{
            Method             = $Method
            Uri                = "$ApiBase$Uri"
            Headers            = $Headers
            ContentType        = 'application/json'
            TimeoutSec         = 30
            SkipHttpErrorCheck = $true
        }
        if ($Body) { $iwrParams['Body'] = ($Body | ConvertTo-Json -Depth 10 -Compress) }

        # Append Query Params
        if ($Params) {
            $queryString = ($Params.Keys | ForEach-Object { "$_=$($Params[$_])" }) -join '&'
            $iwrParams['Uri'] += "?$queryString"
        }

        $resp = Invoke-WebRequest @iwrParams
        $statusCode = [int]$resp.StatusCode
        $raw = $resp.Content

        $parsed = $null
        try {
            if (-not [string]::IsNullOrWhiteSpace($raw)) {
                $parsed = $raw | ConvertFrom-Json -ErrorAction Stop
            }
        }
        catch {
            $parsed = $null
        }

        if ($statusCode -ge 400 -or ($parsed -and ($parsed.PSObject.Properties.Name -contains 'success') -and (-not $parsed.success))) {
            $ex = [System.Exception]::new("HTTP $statusCode from Cloudflare API")
            try {
                $ex.Data['CfStatusCode'] = $statusCode
                $ex.Data['CfErrorBody'] = $raw
            }
            catch {
                # best-effort
            }
            throw $ex
        }

        return $parsed
    }

    # Fallback path for environments without SkipHttpErrorCheck.
    try {
        $response = Invoke-RestMethod @requestParams
        if (-not $response.success) {
            $err = $response.errors | Select-Object -ExpandProperty message -ErrorAction SilentlyContinue
            throw "API Error: $err"
        }
        return $response
    }
    catch {
        Write-Error "Request Failed: $($_.Exception.Message)"
        if ($_.Exception.Response) {
            $body = $null

            # PowerShell 7 often surfaces a System.Net.Http.HttpResponseMessage
            # while Windows PowerShell 5.1 surfaces a WebResponse with a stream.
            if ($_.Exception.Response -is [System.Net.Http.HttpResponseMessage]) {
                try {
                    $body = $_.Exception.Response.Content.ReadAsStringAsync().GetAwaiter().GetResult()
                }
                catch {
                    $body = $null
                }
            }
            else {
                try {
                    $stream = $_.Exception.Response.GetResponseStream()
                    if ($stream) {
                        $reader = [System.IO.StreamReader]::new($stream)
                        $body = $reader.ReadToEnd()
                    }
                }
                catch {
                    $body = $null
                }
            }
            try {
                # Preserve the body for downstream callers (e.g., diagnostics)
                # Note: the response stream can only be read once.
                $_.Exception.Data['CfErrorBody'] = $body
            }
            catch {
                # best-effort
            }

            if (-not [string]::IsNullOrWhiteSpace([string]$body)) {
                Write-Error "API Error Body: $body"
            }
        }
        throw
    }
}

function Get-ZoneId {
    param([string]$ZoneName)
    Write-Verbose "Looking up Zone ID for $ZoneName..."
    $resp = Invoke-CfApi -Method 'GET' -Uri '/zones' -Params @{ name = $ZoneName }
    $zones = $resp.result
    if ($zones.Count -eq 0) { throw "Zone '$ZoneName' not found." }
    return $zones[0].id
}

function Get-AllDnsRecords {
    param(
        [Parameter(Mandatory = $true)]
        [string]$ZoneId
    )

    $page = 1
    $perPage = 100
    $records = @()

    while ($true) {
        $resp = Invoke-CfApi -Method 'GET' -Uri "/zones/$ZoneId/dns_records" -Params @{ per_page = $perPage; page = $page }
        if ($resp.result) { $records += $resp.result }

        $totalPages = $null
        if ($resp.PSObject.Properties.Name -contains 'result_info' -and $resp.result_info -and ($resp.result_info.PSObject.Properties.Name -contains 'total_pages')) {
            $totalPages = [int]$resp.result_info.total_pages
        }

        if ($totalPages -and $page -ge $totalPages) { break }
        if (-not $totalPages -and ($resp.result.Count -lt $perPage)) { break }

        $page++
    }

    # The unary comma is load-bearing. `return $records` on an EMPTY array
    # unrolls to $null at the caller. The enforce and audit paths hand that to
    # Resolve-MailProvider / Get-ProviderMxRecord / Get-ForeignMailRecord, whose
    # [Parameter(Mandatory)][AllowEmptyCollection()] $Records accepts an empty
    # collection and refuses null - so a zone with no records (exactly what 110
    # has just created) killed -EnforceStandard with "Cannot bind argument to
    # parameter 'Records' because it is null" (106 run 37008673446,
    # newheightseducation.org, 2026-10-02). The pipeline consumers (-ExportAll,
    # -List, the CNAME inventory) tolerate $null; @() is simply correct for all.
    return , $records
}

function Normalize-TxtContent {
    # The LOGICAL value of a TXT record, independent of how DNS chopped it up.
    #
    # A character-string maxes out at 255 bytes (RFC 1035 3.3.14), so anything
    # longer is stored as several of them and joined with NO separator. That is
    # why a 2048-bit DKIM key comes back split mid-base64 as
    # "v=DKIM1; ...MIIBIjANBg" "kqhkiG9w0...IDAQAB" and why the join must be
    # empty rather than a space — a space would corrupt the key.
    #
    # Comparisons must run on this value. The raw text Cloudflare returns for a
    # long record never equals the text that was sent, so a raw -eq reports the
    # record as absent forever.
    param([AllowNull()][string]$Value)
    if ($null -eq $Value) { return '' }
    $trimmed = $Value.Trim()
    if ($trimmed.Length -lt 2 -or -not $trimmed.StartsWith('"') -or -not $trimmed.EndsWith('"')) {
        return $trimmed
    }
    $inner = $trimmed.Substring(1, $trimmed.Length - 2)
    # Unescaped quote-space-quote is a segment boundary; a literal quote inside a
    # character-string arrives escaped as \" and is left alone.
    return ($inner -replace '(?<!\\)"\s*"', '')
}

function Is-TxtQuoted {
    param([AllowNull()][string]$Value)
    if ($null -eq $Value) { return $false }
    $trimmed = $Value.Trim()
    return ($trimmed.Length -ge 2 -and $trimmed.StartsWith('"') -and $trimmed.EndsWith('"'))
}

function Quote-TxtContent {
    # Emit a TXT value in the quoted form Cloudflare returns and the UI expects,
    # splitting it into character-strings when it is too long for one. A single
    # over-length string is not a legal TXT record.
    #
    # The limit is 255 BYTES, not characters (RFC 1035 3.3.14). Everything this
    # repo writes -- SPF, DMARC, DKIM, verification tokens -- is ASCII, where the
    # two coincide; but chunking on .Length would silently emit an illegal record
    # the first time a non-ASCII value appeared, so the split measures UTF-8
    # bytes and never lands inside a surrogate pair.
    param([AllowNull()][string]$Value)
    $normalized = Normalize-TxtContent -Value $Value
    if ([System.Text.Encoding]::UTF8.GetByteCount($normalized) -le 255) {
        return '"' + $normalized + '"'
    }

    $chunks = @()
    $current = [System.Text.StringBuilder]::new()
    $currentBytes = 0
    $i = 0
    while ($i -lt $normalized.Length) {
        # Advance a whole code point so a surrogate pair is never split.
        $step = if ([char]::IsHighSurrogate($normalized[$i]) -and ($i + 1) -lt $normalized.Length) { 2 } else { 1 }
        $piece = $normalized.Substring($i, $step)
        $pieceBytes = [System.Text.Encoding]::UTF8.GetByteCount($piece)

        if ($currentBytes -gt 0 -and ($currentBytes + $pieceBytes) -gt 255) {
            $chunks += '"' + $current.ToString() + '"'
            $null = $current.Clear()
            $currentBytes = 0
        }

        $null = $current.Append($piece)
        $currentBytes += $pieceBytes
        $i += $step
    }
    if ($current.Length -gt 0) { $chunks += '"' + $current.ToString() + '"' }

    return ($chunks -join ' ')
}

function Test-DnsContentMatch {
    # Does an existing record already hold the value we are about to write?
    #
    # This is a named function rather than an expression inside the SET path's
    # Where-Object, and that is deliberate: tests/cloudflare-txt-records.Tests.ps1
    # reaches code by extracting FUNCTIONS from the AST, so anything left inline
    # in the SET path is unreachable by every test in this repo. Verified by
    # mutation -- reverting the inline comparison to a raw -eq left the suite at
    # 19 passed / 0 failed, while the same suite reddens for the helpers it does
    # load. The comparison below IS the bug that file exists to pin, so it has
    # to live somewhere a test can call.
    #
    # TXT compares on the LOGICAL value. Cloudflare returns a >255-byte record
    # as several quoted character-strings joined with no separator, so a raw -eq
    # never matches the text that was sent: a 2048-bit DKIM key reads as ABSENT
    # on every re-run and gets appended again. Two TXT records at one selector
    # does not degrade gracefully -- verifiers see an ambiguous key and
    # signatures fail, so the second write breaks mail authentication rather
    # than merely duplicating a record.
    param(
        [Parameter(Mandatory = $true)][string]$Type,
        [Parameter(Mandatory = $true)]$Record,
        [AllowNull()][AllowEmptyString()][string]$DesiredContent,
        $Priority
    )

    $contentMatches = if ($Type -eq 'TXT') {
        (Normalize-TxtContent -Value $Record.content) -eq (Normalize-TxtContent -Value $DesiredContent)
    }
    else { $Record.content -eq $DesiredContent }

    # MX is multi-value on content AND preference: the same host at a different
    # priority is a different record, not a match. Matching on content alone
    # would leave a stale preference in place forever.
    #
    # Priority is only compared when the caller supplied one. The SET path
    # always does. The REMOVE path deliberately does not -- deletion is by
    # name+type+content, and folding in $Priority's default of 10 there would
    # refuse to delete an MX at any other preference.
    if ($Type -eq 'MX' -and $PSBoundParameters.ContainsKey('Priority')) {
        return $contentMatches -and ($Record.priority -eq $Priority)
    }
    return $contentMatches
}

function ConvertTo-DnsRecordData {
    # CAA and SRV are written to Cloudflare as a structured `data` object, not
    # as `content`. This turns the one-line text form into that object, and
    # throws on anything it cannot read rather than sending a guess.
    #   CAA: 'FLAGS TAG VALUE'              -> @{ flags; tag; value }
    #   SRV: 'PRIORITY WEIGHT PORT TARGET'  -> @{ priority; weight; port; target }
    param(
        [Parameter(Mandatory = $true)][string]$Type,
        [AllowNull()][AllowEmptyString()][string]$Content
    )

    $text = ([string]$Content).Trim()
    switch ($Type) {
        'CAA' {
            if ($text -notmatch '^(\d{1,3})\s+([A-Za-z0-9]+)\s+(.+)$') {
                throw "CAA content '$Content' is not 'FLAGS TAG VALUE'"
            }
            $flags = [int]$Matches[1]
            $tag = $Matches[2].ToLowerInvariant()
            $value = $Matches[3].Trim()
            if ($value.Length -ge 2 -and $value.StartsWith('"') -and $value.EndsWith('"')) { $value = $value.Substring(1, $value.Length - 2) }
            if ($flags -gt 255) { throw "CAA flags '$flags' must be 0-255" }
            if ($tag -notin @('issue', 'issuewild', 'iodef')) { throw "CAA tag '$tag' is not issue, issuewild or iodef" }
            return @{ flags = $flags; tag = $tag; value = $value }
        }
        'SRV' {
            $f = $text -split '\s+'
            # Separate variables: [ref] to an array element binds a copy in
            # PowerShell, so TryParse into $nums[0] would leave it 0.
            $sp = 0; $sw = 0; $sport = 0
            if ($f.Count -ne 4 -or
                -not [int]::TryParse($f[0], [ref]$sp) -or
                -not [int]::TryParse($f[1], [ref]$sw) -or
                -not [int]::TryParse($f[2], [ref]$sport) -or
                @(@($sp, $sw, $sport) | Where-Object { $_ -lt 0 -or $_ -gt 65535 }).Count -gt 0) {
                throw "SRV content '$Content' is not 'PRIORITY WEIGHT PORT TARGET' (numbers 0-65535)"
            }
            return @{ priority = $sp; weight = $sw; port = $sport; target = $f[3].TrimEnd('.').ToLowerInvariant() }
        }
        default { throw "ConvertTo-DnsRecordData does not handle type '$Type'" }
    }
}

function Test-DnsRecordDataMatch {
    # Does an existing CAA/SRV record already hold this data? Compares the
    # fields Cloudflare returns under `data`, case- and trailing-dot-insensitive
    # where DNS is.
    param(
        [Parameter(Mandatory = $true)][string]$Type,
        [Parameter(Mandatory = $true)]$Record,
        [Parameter(Mandatory = $true)][hashtable]$Desired
    )
    $d = $Record.data
    if (-not $d) { return $false }
    if ($Type -eq 'CAA') {
        return ([int]$d.flags -eq [int]$Desired.flags) -and
        ([string]$d.tag).ToLowerInvariant() -eq $Desired.tag -and
        [string]$d.value -eq [string]$Desired.value
    }
    return ([int]$d.priority -eq [int]$Desired.priority) -and
    ([int]$d.weight -eq [int]$Desired.weight) -and
    ([int]$d.port -eq [int]$Desired.port) -and
    ([string]$d.target).TrimEnd('.').ToLowerInvariant() -eq $Desired.target
}

function Resolve-DnsSetAction {
    # The SET path's create / update / skip decision for a type that holds
    # several values at one name: MX and TXT always, A and AAAA under -AddValue.
    # Returns @{ Action = 'create' | 'update' | 'skip'; Record = <existing> }.
    #
    # MX: before this, a SET whose host already existed at another preference
    # matched nothing (Test-DnsContentMatch compares the preference) and fell
    # through to CREATE, so "set aspmx.l.google.com to 1" over a record at 10
    # left TWO records for one host. Now that case UPDATES the record in place.
    # The preference is only enforced when the caller chose one ($Priority not
    # $null). A caller that did not -- workflow 105 before it had a priority
    # input -- finds the host already present and skips, rather than either
    # duplicating it or resetting a deliberate preference to the default 10.
    #
    # CAA and SRV compare their structured data and are add-only: several
    # CAA (one per issuer) or SRV (one per target) at a name are normal.
    #
    # A/AAAA under -AddValue reuse Resolve-MultiValueRecordMatch, so the update
    # candidate is only ever a record that already holds this address (wrong
    # proxy flag). Updating any other record would drop one address of the set.
    #
    # A named function so the tests can reach it; see Test-DnsContentMatch.
    param(
        [Parameter(Mandatory = $true)][string]$Type,
        # Untyped and nullable for the reason given on Resolve-MultiValueRecordMatch:
        # a zone with no record at this name hands in $null.
        [AllowNull()][AllowEmptyCollection()]$Existing,
        [AllowNull()][AllowEmptyString()][string]$DesiredContent,
        # $null = the caller did not choose a preference.
        $Priority,
        [bool]$Proxied
    )

    $Existing = @($Existing | Where-Object { $null -ne $_ -and $_.type -eq $Type })

    if ($Type -eq 'MX') {
        $sameHost = @($Existing | Where-Object {
                Test-DnsContentMatch -Type 'MX' -Record $_ -DesiredContent $DesiredContent
            })
        if ($sameHost.Count -eq 0) { return [pscustomobject]@{ Action = 'create'; Record = $null } }
        if ($null -eq $Priority) { return [pscustomobject]@{ Action = 'skip'; Record = $sameHost[0] } }
        $exact = @($sameHost | Where-Object { [int]$_.priority -eq [int]$Priority })
        if ($exact.Count -gt 0) { return [pscustomobject]@{ Action = 'skip'; Record = $exact[0] } }
        return [pscustomobject]@{ Action = 'update'; Record = $sameHost[0] }
    }

    if ($Type -in @('CAA', 'SRV')) {
        $want = ConvertTo-DnsRecordData -Type $Type -Content $DesiredContent
        $exact = @($Existing | Where-Object { Test-DnsRecordDataMatch -Type $Type -Record $_ -Desired $want })
        if ($exact.Count -gt 0) { return [pscustomobject]@{ Action = 'skip'; Record = $exact[0] } }
        return [pscustomobject]@{ Action = 'create'; Record = $null }
    }

    if ($Type -eq 'TXT') {
        $exact = @($Existing | Where-Object {
                Test-DnsContentMatch -Type 'TXT' -Record $_ -DesiredContent $DesiredContent
            })
        if ($exact.Count -gt 0) { return [pscustomobject]@{ Action = 'skip'; Record = $exact[0] } }
        return [pscustomobject]@{ Action = 'create'; Record = $null }
    }

    $m = Resolve-MultiValueRecordMatch -Candidates $Existing -DesiredContent $DesiredContent -DesiredProxied $Proxied
    if ($m.Found) { return [pscustomobject]@{ Action = 'skip'; Record = $m.Found } }
    if ($m.UpdateCandidate) { return [pscustomobject]@{ Action = 'update'; Record = $m.UpdateCandidate } }
    return [pscustomobject]@{ Action = 'create'; Record = $null }
}

function Test-DnsRecordShouldRemove {
    # Should this existing record be deleted for the requested removal?
    #
    # Named, like the other two, so a test can reach it. Left inline in the
    # -Remove loop this decision was invisible: reverting it to a raw -ne left
    # the whole suite green, because tests that call Test-DnsContentMatch
    # directly exercise the comparison without exercising the CALL SITE that
    # was wrong. Found by mutation, not by review.
    #
    # An empty DesiredContent means "delete every record of this type at this
    # name" -- the script's documented behaviour, and why 105 refuses to
    # dispatch a contentless remove rather than passing a blank through.
    param(
        [Parameter(Mandatory = $true)]$Record,
        [AllowNull()][AllowEmptyString()][string]$DesiredContent
    )

    if ([string]::IsNullOrEmpty($DesiredContent)) { return $true }

    # Logical-value comparison, for the same reason the SET path uses one:
    # Cloudflare returns a >255-byte TXT record as several quoted
    # character-strings, so a raw comparison against the value a human can see
    # never matches. This failed CLOSED -- it skipped every record and deleted
    # nothing while reporting a mismatch between two strings that look
    # identical. The dangerous part is the workaround that invites: dropping
    # the content filter to force the delete takes out EVERY record of that
    # type at the name.
    #
    # No -Priority on purpose: deletion is by name+type+content, and
    # $Priority's default of 10 would refuse to delete an MX at any other
    # preference.
    return Test-DnsContentMatch -Type $Record.type -Record $Record -DesiredContent $DesiredContent
}

function Get-DnsRecordPayload {
    # The request body for a create or update on the SET path.
    #
    # Named for the same reason as Test-DnsContentMatch: built inline, the TXT
    # quoting below was reachable by no test in the repo -- reverting it to raw
    # $Content left the suite fully green.
    #
    # TXT goes out through Quote-TxtContent. The enforce path already does this
    # at both its update and create calls, and that is how every SPF and DMARC
    # record in the fleet was written; this path simply never did, so it would
    # push a single over-length character-string for anything past 255 bytes (a
    # 2048-bit DKIM key). That is not a legal record whatever Cloudflare then
    # chooses to do with it.
    param(
        [Parameter(Mandatory = $true)][string]$Type,
        [Parameter(Mandatory = $true)][string]$RecordName,
        [AllowNull()][AllowEmptyString()][string]$Content,
        $Ttl,
        [bool]$Proxied,
        $Priority
    )

    $payload = @{
        type = $Type
        name = $RecordName
        ttl  = $Ttl
    }
    # CAA and SRV go as a structured `data` object; everything else as content.
    if ($Type -in @('CAA', 'SRV')) { $payload['data'] = ConvertTo-DnsRecordData -Type $Type -Content $Content }
    elseif ($Type -eq 'TXT') { $payload['content'] = Quote-TxtContent -Value $Content }
    else { $payload['content'] = $Content }

    # Only record types that support it carry 'proxied'; sending it for MX,
    # TXT, CAA or SRV is rejected by the API.
    if ($Type -notin @('MX', 'TXT', 'CAA', 'SRV')) { $payload['proxied'] = $Proxied }

    if ($Type -eq 'MX') { $payload['priority'] = $Priority }

    return $payload
}

function Enable-DmarcManagement {
    param(
        [Parameter(Mandatory = $true)][string]$ZoneId,
        [Parameter(Mandatory = $true)][string]$ZoneName
    )

    # Cloudflare DMARC Management enablement appears to be a Dashboard-only action for this account.
    # We previously attempted to discover/enable via several likely API endpoints, but the Cloudflare
    # API consistently returned "Could not route" responses (even after enabling in the UI).
    #
    # To avoid noisy logs and unnecessary API calls during standard enforcement runs, we skip all
    # DMARC Management API probing unless explicitly enabled for debugging.
    $debugDmarcMgmt = ($env:FFC_CF_DMARCMGMT_DEBUG -eq '1')
    if (-not $debugDmarcMgmt) {
        Write-Warning "[OPTIONAL] Cloudflare DMARC Management cannot be enabled via API by this automation. Enable it manually in the dashboard: Email > DMARC Management. (Set FFC_CF_DMARCMGMT_DEBUG=1 to run the old API probe/attempts.)"
        return $false
    }

    function Get-DmarcManagementStatus {
        param(
            [Parameter(Mandatory = $true)][string]$ZoneId,
            [Parameter(Mandatory = $true)][string]$ZoneName
        )

        $getCandidates = @(
            @{ Uri = "/zones/$ZoneId/dmarc_management" },
            @{ Uri = "/zones/$ZoneId/email/dmarc_management" }
        )

        foreach ($c in $getCandidates) {
            try {
                $resp = Invoke-CfApi -Method 'GET' -Uri $c.Uri

                # Try to infer an 'enabled' flag from common shapes.
                $enabled = $null
                try {
                    if ($resp -and ($resp.PSObject.Properties.Name -contains 'result') -and $resp.result) {
                        if ($resp.result.PSObject.Properties.Name -contains 'enabled') { $enabled = [bool]$resp.result.enabled }
                        elseif ($resp.result.PSObject.Properties.Name -contains 'is_enabled') { $enabled = [bool]$resp.result.is_enabled }
                        elseif ($resp.result.PSObject.Properties.Name -contains 'status') { $enabled = ($resp.result.status -match '^(?i)enabled|active$') }
                    }
                }
                catch {
                    $enabled = $null
                }

                if ($null -ne $enabled) {
                    Write-Host "[INFO] DMARC Management status via GET $($c.Uri): enabled=$enabled" -ForegroundColor Cyan
                    return [pscustomobject]@{ Uri = $c.Uri; Enabled = $enabled }
                }

                Write-Host "[INFO] DMARC Management status via GET $($c.Uri): reachable (unable to infer enabled flag)" -ForegroundColor Cyan
                return [pscustomobject]@{ Uri = $c.Uri; Enabled = $null }
            }
            catch {
                # Try next
                continue
            }
        }

        Write-Host "[INFO] DMARC Management status GET not routable (no DMARC Management API surface detected)" -ForegroundColor Yellow
        return $null
    }

    $status = Get-DmarcManagementStatus -ZoneId $ZoneId -ZoneName $ZoneName
    if ($status -and $status.Enabled -eq $true) {
        Write-Host "[OK] DMARC Management already enabled for $ZoneName (via $($status.Uri))" -ForegroundColor Green
        return $true
    }

    # Cloudflare DMARC Management enablement is primarily documented as a Dashboard action.
    # Cloudflare exposes token permissions for "Dmarc Management Edit", but the public API
    # surface for enablement is not clearly documented. We attempt a small set of likely
    # endpoints used by the Dashboard. If all fail, we warn (do not fail enforcement).
    $candidates = @(
        @{ Method = 'POST'; Uri = "/zones/$ZoneId/dmarc_management/enable"; Body = @{} },
        @{ Method = 'POST'; Uri = "/zones/$ZoneId/dmarc_management"; Body = @{ enabled = $true } },
        @{ Method = 'PUT'; Uri = "/zones/$ZoneId/dmarc_management"; Body = @{ enabled = $true } },
        @{ Method = 'PATCH'; Uri = "/zones/$ZoneId/dmarc_management"; Body = @{ enabled = $true } },
        @{ Method = 'POST'; Uri = "/zones/$ZoneId/email/dmarc_management/enable"; Body = @{} },
        @{ Method = 'POST'; Uri = "/zones/$ZoneId/email/dmarc_management"; Body = @{ enabled = $true } },
        @{ Method = 'PUT'; Uri = "/zones/$ZoneId/email/dmarc_management"; Body = @{ enabled = $true } },
        @{ Method = 'PATCH'; Uri = "/zones/$ZoneId/email/dmarc_management"; Body = @{ enabled = $true } }
    )

    $attemptSummaries = @()

    function Get-CfHttpErrorDetails {
        param([Parameter(Mandatory = $true)]$Exception)

        $statusCode = $null
        $errorBody = $null

        try {
            if ($Exception.Data) {
                try {
                    $preservedStatus = $Exception.Data['CfStatusCode']
                    if ($null -ne $preservedStatus) {
                        $statusCode = [int]$preservedStatus
                    }
                }
                catch {
                    # best-effort
                }

                $preserved = $Exception.Data['CfErrorBody']
                if (-not [string]::IsNullOrWhiteSpace([string]$preserved)) {
                    $errorBody = [string]$preserved
                }
            }
        }
        catch {
            $errorBody = $null
        }

        try {
            if ($Exception.Response) {
                try {
                    if ($Exception.Response -is [System.Net.Http.HttpResponseMessage]) {
                        $statusCode = [int]$Exception.Response.StatusCode
                    }
                    else {
                        $statusCode = [int]$Exception.Response.StatusCode
                    }
                }
                catch {
                    $statusCode = $null
                }
                if ([string]::IsNullOrWhiteSpace($errorBody)) {
                    try {
                        if ($Exception.Response -is [System.Net.Http.HttpResponseMessage]) {
                            $errorBody = $Exception.Response.Content.ReadAsStringAsync().GetAwaiter().GetResult()
                        }
                        else {
                            $stream = $Exception.Response.GetResponseStream()
                            if ($stream) {
                                $reader = [System.IO.StreamReader]::new($stream)
                                $errorBody = $reader.ReadToEnd()
                            }
                        }
                    }
                    catch {
                        $errorBody = $null
                    }
                }
            }
        }
        catch {
            $statusCode = $null
            # keep any preserved $errorBody
        }

        return [pscustomobject]@{
            StatusCode = $statusCode
            ErrorBody  = $errorBody
        }
    }

    function Get-CfApiErrorMessage {
        param([AllowNull()][string]$ErrorBody)

        if ([string]::IsNullOrWhiteSpace($ErrorBody)) { return $null }

        # Cloudflare error responses are typically JSON with an `errors` array.
        # Keep output short (single line) so it is readable in Actions logs.
        try {
            $json = $ErrorBody | ConvertFrom-Json -ErrorAction Stop
            if ($json -and $json.errors -and $json.errors.Count -gt 0) {
                $msg = $json.errors[0].message
                if ($msg) { return ($msg -replace "\r|\n", ' ').Trim() }
            }
            if ($json -and $json.messages -and $json.messages.Count -gt 0) {
                $m = $json.messages[0]
                if ($m) { return (($m | Out-String) -replace "\r|\n", ' ').Trim() }
            }
        }
        catch {
            # Not JSON; fall through
        }

        # Non-JSON: return a trimmed snippet
        $snippet = ($ErrorBody -replace "\r|\n", ' ').Trim()
        if ($snippet.Length -gt 180) { return $snippet.Substring(0, 180) + 'â€¦' }
        return $snippet
    }

    foreach ($candidate in $candidates) {
        try {
            $null = Invoke-CfApi -Method $candidate.Method -Uri $candidate.Uri -Body $candidate.Body
            Write-Host "[OK] DMARC Management enabled (or already enabled) for $ZoneName" -ForegroundColor Green
            return $true
        }
        catch {
            $details = Get-CfHttpErrorDetails -Exception $_.Exception
            $msg = $_.Exception.Message
            $cfMsg = Get-CfApiErrorMessage -ErrorBody $details.ErrorBody

            if ($details.StatusCode) {
                $line = "$($candidate.Method) $($candidate.Uri) -> HTTP $($details.StatusCode): $msg"
            }
            else {
                $line = "$($candidate.Method) $($candidate.Uri) -> $msg"
            }

            if (-not [string]::IsNullOrWhiteSpace($cfMsg)) {
                $line += " | cf: $cfMsg"
            }

            $attemptSummaries += $line

            # Try next endpoint
            continue
        }
    }

    if ($attemptSummaries.Count -gt 0) {
        Write-Warning "[OPTIONAL] Could not enable Cloudflare DMARC Management for $ZoneName via API. Enable in dashboard: Email > DMARC Management. (Token must include 'Dmarc Management Edit' permission.)"
        Write-Host "DMARC Management enable attempts (first 6):" -ForegroundColor Yellow
        $attemptSummaries | Select-Object -First 6 | ForEach-Object { Write-Host " - $_" -ForegroundColor Yellow }
    }
    else {
        Write-Warning "[OPTIONAL] Could not enable Cloudflare DMARC Management for $ZoneName via API. Enable in dashboard: Email > DMARC Management. (Token must include 'Dmarc Management Edit' permission.)"
    }
    return $false
}

function Get-DmarcRuaMailtos {
    param([AllowNull()][string]$DmarcContent)
    $normalized = Normalize-TxtContent -Value $DmarcContent
    if (-not $normalized) { return @() }

    $tags = $normalized -split ';' | ForEach-Object { $_.Trim() } | Where-Object { $_ }
    $ruaTag = $tags | Where-Object { $_ -match '^(?i)rua\s*=' } | Select-Object -First 1
    if (-not $ruaTag) { return @() }

    $ruaValue = ($ruaTag -split '=', 2)[1].Trim()
    if (-not $ruaValue) { return @() }

    return ($ruaValue -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ -like 'mailto:*' })
}

function Set-DmarcRuaMailtos {
    param(
        [Parameter(Mandatory = $true)][string]$DmarcContent,
        [Parameter(Mandatory = $true)][string[]]$RuaMailtos
    )

    $normalized = Normalize-TxtContent -Value $DmarcContent
    $tags = @()
    if ($normalized) {
        $tags = $normalized -split ';' | ForEach-Object { $_.Trim() } | Where-Object { $_ }
    }

    # Remove existing rua tag(s)
    $tags = $tags | Where-Object { $_ -notmatch '^(?i)rua\s*=' }

    # Ensure v and p are present and normalized
    if (-not ($tags | Where-Object { $_ -match '^(?i)v\s*=\s*DMARC1$' })) {
        # Remove any existing v tag then re-add
        $tags = $tags | Where-Object { $_ -notmatch '^(?i)v\s*=' }
        $tags = @('v=DMARC1') + $tags
    }
    if (-not ($tags | Where-Object { $_ -match '^(?i)p\s*=' })) {
        $tags += 'p=none'
    }

    $uniqueRua = @($RuaMailtos | Where-Object { $_ } | Select-Object -Unique)
    if ($uniqueRua.Count -gt 0) {
        $tags += ('rua=' + ($uniqueRua -join ','))
    }

    return ($tags -join '; ')
}

# Single source of truth for "what does this mail provider's DNS look like".
# Both -EnforceStandard and -Audit read from here so the two cannot drift:
# before this existed, the M365 record set was written out twice (once as the
# enforced standard, once as the audited expectation).
function Get-MailProviderProfile {
    param(
        [Parameter(Mandatory = $true)][ValidateSet('Microsoft365', 'Google')][string]$Provider,
        [Parameter(Mandatory = $true)][string]$ZoneName
    )

    if ($Provider -eq 'Google') {
        # Google's current documented setup for a new domain is a single MX at
        # priority 1. The legacy ASPMX.L.GOOGLE.COM + ALT1-4 set is still valid
        # at Google's end, so MxMatch has to recognise it too.
        #
        # The leading dot is load-bearing. '*google.com' would also match
        # 'notgoogle.com' and 'mygoogle.com' — enough to misidentify a zone's
        # provider and, worse, to target a third party's MX for deletion during
        # a Microsoft cutover. '*.google.com' matches only true subdomains,
        # which is every MX host Google actually publishes.
        return [pscustomobject]@{
            DisplayName = 'Google Workspace'
            MxRecords   = @(
                @{ Content = 'smtp.google.com'; Priority = 1 }
            )
            MxMatch     = '*.google.com'
            SpfInclude  = 'include:_spf.google.com'
            SpfContent  = 'v=spf1 include:_spf.google.com ~all'
            Cnames      = @()
            Srvs        = @()
        }
    }

    return [pscustomobject]@{
        DisplayName = 'Microsoft 365'
        MxRecords   = @(
            @{ Content = (($ZoneName -replace '\.', '-') + '.mail.protection.outlook.com'); Priority = 0 }
        )
        MxMatch     = '*.mail.protection.outlook.com'
        SpfInclude  = 'include:spf.protection.outlook.com'
        SpfContent  = 'v=spf1 include:spf.protection.outlook.com -all'
        Cnames      = @(
            @{ Name = 'autodiscover'; Content = 'autodiscover.outlook.com' },
            @{ Name = 'enterpriseenrollment'; Content = 'enterpriseenrollment-s.manage.microsoft.com' },
            @{ Name = 'enterpriseregistration'; Content = 'enterpriseregistration.windows.net' },
            @{ Name = 'lyncdiscover'; Content = 'webdir.online.lync.com' },
            @{ Name = 'sip'; Content = 'sipdir.online.lync.com' }
        )
        Srvs        = @(
            @{ Name = '_sip._tls'; Data = @{ service = '_sip'; proto = '_tls'; name = $ZoneName; priority = 100; weight = 1; port = 443; target = 'sipdir.online.lync.com' } },
            @{ Name = '_sipfederationtls._tcp'; Data = @{ service = '_sipfederationtls'; proto = '_tcp'; name = $ZoneName; priority = 100; weight = 1; port = 5061; target = 'sipfed.online.lync.com' } }
        )
    }
}

# A provider's MX records AT THE APEX.
#
# Inbound mail for the zone is decided by the apex MX and nothing else, so every
# provider question — which provider is this zone on, is the right MX present,
# is a foreign one present, should this be deleted — has to be asked about the
# apex only. Matching on content alone lets a subdomain answer for the zone: a
# 'mail.example.org MX smtp.google.com' would make the zone look like Google,
# satisfy the audit's presence check, and (worst) be selected for deletion by a
# Microsoft cutover that had no business touching that subdomain.
#
# One function so the apex scope cannot be remembered in four places and
# forgotten in a fifth.
function Get-ProviderMxRecord {
    param(
        [Parameter(Mandatory = $true)][AllowEmptyCollection()][object[]]$Records,
        [Parameter(Mandatory = $true)][object]$MailProfile,
        [Parameter(Mandatory = $true)][string]$ZoneName
    )

    return @($Records | Where-Object {
            $_.type -eq 'MX' -and $_.name -eq $ZoneName -and $_.content -like $MailProfile.MxMatch
        })
}

# The provider a zone is CURRENTLY on, read from its live apex MX records.
# Used for the drift warning and as an audit fallback.
function Resolve-MailProvider {
    param(
        [Parameter(Mandatory = $true)][AllowEmptyCollection()][object[]]$Records,
        [Parameter(Mandatory = $true)][string]$ZoneName,
        [Parameter(Mandatory = $true)][string]$Fallback
    )

    $apexMx = @($Records | Where-Object { $_.type -eq 'MX' -and $_.name -eq $ZoneName })
    if ($apexMx.Count -eq 0) { return $Fallback }

    foreach ($provider in @('Microsoft365', 'Google')) {
        $profileForProvider = Get-MailProviderProfile -Provider $provider -ZoneName $ZoneName
        if (Get-ProviderMxRecord -Records $apexMx -MailProfile $profileForProvider -ZoneName $ZoneName) { return $provider }
    }

    return $Fallback
}

# Accept the spellings a human might put in the registry or on the command line
# and return the canonical name, or $null so the caller can reject it. Silently
# defaulting an unrecognised value would pick a mail provider for a charity.
function ConvertTo-MailProviderName {
    param([AllowNull()][AllowEmptyString()][string]$Value)

    switch (([string]$Value).Trim().ToLowerInvariant()) {
        'google' { return 'Google' }
        'googleworkspace' { return 'Google' }
        'google-workspace' { return 'Google' }
        'gsuite' { return 'Google' }
        'microsoft365' { return 'Microsoft365' }
        'microsoft-365' { return 'Microsoft365' }
        'microsoft' { return 'Microsoft365' }
        'm365' { return 'Microsoft365' }
        'o365' { return 'Microsoft365' }
        'unchanged' { return 'Unchanged' }
        'none' { return 'Unchanged' }
        'leave' { return 'Unchanged' }
        default { return $null }
    }
}

# The tracked domain -> provider registry (data/mail-providers.json).
#
# This exists because "default Microsoft, Google if picked" has to survive a run.
# Without a record of which domains are on Google, any fleet enforcement would
# read a Google zone as non-standard and cut it back to Microsoft. The registry
# is the intent; the zone is the current state; enforcement makes the second
# match the first.
#
# A missing file is fine and means "everything is Microsoft 365". A malformed
# one is NOT fine and throws: silently falling back to the default would cut
# every Google domain over to Microsoft on the next run.
function Get-MailProviderRegistry {
    param([Parameter(Mandatory = $true)][AllowEmptyString()][string]$Path)

    # Default is NO CHANGE: an unlisted domain has its mail left alone. A
    # Microsoft default would impose Microsoft mail on every unlisted zone —
    # which the 2026-08-04 survey showed would target 35 live Google domains
    # and 46 pointing at other providers entirely.
    $registry = [pscustomobject]@{ Default = 'Unchanged'; Domains = @{} }

    if ([string]::IsNullOrWhiteSpace($Path) -or -not (Test-Path -LiteralPath $Path)) {
        return $registry
    }

    $json = (Get-Content -LiteralPath $Path -Raw) | ConvertFrom-Json

    $names = @($json.PSObject.Properties.Name)
    if ($names -contains 'default') {
        $resolvedDefault = ConvertTo-MailProviderName -Value $json.default
        if (-not $resolvedDefault) { throw "Unknown default mail provider '$($json.default)' in $Path" }
        $registry.Default = $resolvedDefault
    }

    if ($names -contains 'domains' -and $json.domains) {
        foreach ($entry in $json.domains.PSObject.Properties) {
            $resolved = ConvertTo-MailProviderName -Value $entry.Value
            if (-not $resolved) { throw "Unknown mail provider '$($entry.Value)' for domain '$($entry.Name)' in $Path" }
            $registry.Domains[$entry.Name.Trim().ToLowerInvariant()] = $resolved
        }
    }

    return $registry
}

# Which provider a zone should be on: an explicit choice wins, else the
# registry, else the registry's default.
function Resolve-MailProviderForZone {
    param(
        [Parameter(Mandatory = $true)][string]$ZoneName,
        [Parameter(Mandatory = $true)][object]$Registry,
        [AllowNull()][AllowEmptyString()][string]$Explicit
    )

    if (-not [string]::IsNullOrWhiteSpace($Explicit)) {
        $resolved = ConvertTo-MailProviderName -Value $Explicit
        if (-not $resolved) { throw "Unknown mail provider '$Explicit'" }
        return $resolved
    }

    $key = $ZoneName.Trim().ToLowerInvariant()
    if ($Registry.Domains.ContainsKey($key)) { return $Registry.Domains[$key] }
    return $Registry.Default
}

# Whether a typed confirmation authorises moving THIS zone's mail.
#
# Deliberately exact and case-insensitive on the zone name rather than a
# boolean: a blanket -Force would be carried along by muscle memory across
# domains, whereas typing the domain cannot be reused by accident.
function Test-MailProviderChangeConfirmed {
    param(
        [Parameter(Mandatory = $true)][string]$ZoneName,
        [AllowNull()][AllowEmptyString()][string]$Confirmation
    )

    if ([string]::IsNullOrWhiteSpace($Confirmation)) { return $false }
    return ($Confirmation.Trim().ToLowerInvariant() -eq $ZoneName.Trim().ToLowerInvariant())
}

# The records belonging to a provider we are migrating AWAY from — i.e. the
# delete list for a cutover. Pure and separate from the deletion itself so the
# selection can be tested; an over-broad matcher here removes a charity's live
# mail records, which is the most expensive mistake this script can make.
#
# Every comparison is exact except the MX host, which must stay a wildcard
# because a provider publishes several (Google's legacy ALT* set, M365's
# per-tenant host). Matching a service CNAME on a substring of its target would
# let an unrelated record that merely CONTAINS 'autodiscover.outlook.com' be
# swept up, so those use -eq, consistent with the audit path.
function Get-ForeignMailRecord {
    param(
        [Parameter(Mandatory = $true)][AllowEmptyCollection()][object[]]$Records,
        [Parameter(Mandatory = $true)][object]$ForeignProfile,
        [Parameter(Mandatory = $true)][string]$ZoneName
    )

    $found = @()
    $found += @(Get-ProviderMxRecord -Records $Records -MailProfile $ForeignProfile -ZoneName $ZoneName)

    foreach ($cname in $ForeignProfile.Cnames) {
        $fqdn = "$($cname.Name).$ZoneName"
        $found += @($Records | Where-Object {
                $_.type -eq 'CNAME' -and $_.name -eq $fqdn -and $_.content -eq $cname.Content
            })
    }

    foreach ($srv in $ForeignProfile.Srvs) {
        $fqdn = "$($srv.Name).$ZoneName"
        $found += @($Records | Where-Object {
                $_.type -eq 'SRV' -and $_.name -eq $fqdn -and $_.data -and $_.data.target -eq $srv.Data.target
            })
    }

    return $found
}

# Swap the mail-provider include in an existing SPF record.
#
# Two SPF TXT records on one name is a permerror (RFC 7208 s.4.5), so a
# provider cutover MUST rewrite the record it finds rather than add a second
# one. Only the provider includes are touched: any other mechanism the charity
# has added (a newsletter sender, a CRM) is preserved in its original order.
function Get-SpfWithInclude {
    param(
        [Parameter(Mandatory = $true)][string]$SpfContent,
        [Parameter(Mandatory = $true)][string]$DesiredInclude,
        [Parameter(Mandatory = $true)][AllowEmptyCollection()][string[]]$RemoveIncludes
    )

    $normalized = Normalize-TxtContent -Value $SpfContent
    $terms = @($normalized -split '\s+' | Where-Object { $_ })

    $kept = @()
    foreach ($term in $terms) {
        if ($RemoveIncludes -contains $term) { continue }
        $kept += $term
    }

    if ($kept -notcontains $DesiredInclude) {
        # Insert before the trailing all-qualifier if there is one, so the
        # record keeps its "...include:x ~all" shape instead of ending up with
        # a mechanism after the catch-all (which would never be evaluated).
        $allIndex = -1
        for ($i = 0; $i -lt $kept.Count; $i++) {
            if ($kept[$i] -match '^[-~?+]?all$') { $allIndex = $i; break }
        }
        if ($allIndex -ge 0) {
            $head = if ($allIndex -gt 0) { $kept[0..($allIndex - 1)] } else { @() }
            $tail = $kept[$allIndex..($kept.Count - 1)]
            $kept = @($head) + @($DesiredInclude) + @($tail)
        }
        else {
            $kept += $DesiredInclude
        }
    }

    return ($kept -join ' ')
}

function Resolve-ApexSpfAction {
    # What should happen to a zone's apex SPF record: nothing, rewrite it, or
    # create one.
    #
    # A named function because the enforce loop that used to hold this logic is
    # inline script, which no test in this repo can reach -- the suites load
    # code by extracting FUNCTIONS from the AST. #1064 shipped three fixes into
    # exactly that blind spot and each one could be reverted with the suite
    # still green. This is the same shape, so it gets the same treatment.
    #
    # THE BUG THIS REPLACES: the old logic asked only "does the record carry OUR
    # include?" and treated yes as done. A zone carrying BOTH providers'
    # includes answers yes, so the branch that strips the foreign one -- which
    # only ran when ours was ABSENT -- could never fire. slopestohope.org was
    # left in precisely that state by its Google cutover, and it is the normal
    # state for any domain whose SPF was hand-edited before enforcement.
    #
    # Deciding by comparing against the fully-resolved desired record collapses
    # both conditions ("has ours" and "has no foreign") into one test, so
    # neither can be checked without the other.
    #
    # A stale foreign include is not cosmetic: it authorises a tenant that no
    # longer sends for the domain, and it consumes one of the 10 DNS lookups
    # RFC 7208 4.6.4 permits before the record hard-fails as a permerror.
    param(
        # The live apex SPF record, or $null when the zone has none.
        $ExistingSpf,
        [Parameter(Mandatory = $true)][string]$DesiredInclude,
        [Parameter(Mandatory = $true)][AllowEmptyCollection()][string[]]$RemoveIncludes,
        # Whether this run is authorised to rewrite the record in place.
        [bool]$Cutover
    )

    if (-not $ExistingSpf) {
        # No SPF at all. The caller creates the provider's standard record.
        return [pscustomobject]@{ Action = 'create'; Content = $null }
    }

    $current = Normalize-TxtContent -Value $ExistingSpf.content
    $desired = Get-SpfWithInclude -SpfContent $ExistingSpf.content -DesiredInclude $DesiredInclude -RemoveIncludes $RemoveIncludes

    if ($current -eq $desired) {
        return [pscustomobject]@{ Action = 'none'; Content = $current }
    }

    if (-not $Cutover) {
        # Without a cutover mandate we have no authority to rewrite someone
        # else's SPF. Report it present rather than adding a second v=spf1.
        return [pscustomobject]@{ Action = 'none'; Content = $current }
    }

    return [pscustomobject]@{ Action = 'update'; Content = $desired }
}

function Resolve-MultiValueRecordMatch {
    # For a multi-value type (A/AAAA at the apex), decide whether a desired
    # value is already present, or which existing record should be UPDATED to
    # reach it.
    #
    # #1053. The enforce path required content AND the proxy flag to match, and
    # set no update candidate when only the flag differed -- so it fell through
    # to CREATE a record with a name+type+content that already existed.
    # Cloudflare rejects that as a duplicate, the catch calls Write-Error, and
    # $ErrorActionPreference = 'Stop' makes it terminating, so the standards
    # loop ABORTS partway.
    #
    # That ordering is what makes it dangerous rather than noisy: mail records
    # are applied before the Pages records, and the provider cutover's deletes
    # run after the whole loop. Aborting at the A record leaves BOTH providers'
    # MX in place and an SPF authorising only the new one -- worse than either
    # endpoint.
    #
    # The update candidate is deliberately restricted to a record whose content
    # ALREADY equals the desired value. Updating an arbitrary A record would
    # "swap" values and silently drop one of the four IPs GitHub Pages needs --
    # which is what the original create-only comment was guarding against, and
    # that guard is preserved here.
    #
    # A named function because the enforce loop is inline script that no test in
    # this repo can reach; see the note on Resolve-ApexSpfAction.
    param(
        # Deliberately untyped and nullable. The caller builds this from an
        # unwrapped pipeline (`$allRecords | Where-Object ...`), which yields
        # $null when the zone has NO record of this type at this name -- a brand
        # new zone, or any zone whose GitHub Pages records do not exist yet.
        # A [Parameter(Mandatory)][object[]] here rejects that outright with
        # "Cannot bind argument to parameter 'Candidates' because it is null",
        # aborting enforcement on exactly the provisioning path. Normalizing
        # inside is what makes $null, a bare scalar and an array behave alike.
        [AllowNull()][AllowEmptyCollection()]$Candidates,
        [Parameter(Mandatory = $true)][string]$DesiredContent,
        # $null means "any proxy state is acceptable".
        $DesiredProxied
    )

    $Candidates = @($Candidates | Where-Object { $null -ne $_ })

    $found = @($Candidates | Where-Object {
            $_.content -eq $DesiredContent -and
            ($null -eq $DesiredProxied -or [bool]$_.proxied -eq [bool]$DesiredProxied)
        })

    if ($found.Count -gt 0) {
        return [pscustomobject]@{ Found = $found[0]; UpdateCandidate = $null }
    }

    # Same content, wrong proxy flag: UPDATE that record rather than creating a
    # duplicate of it.
    $sameContent = @($Candidates | Where-Object { $_.content -eq $DesiredContent })
    if ($sameContent.Count -gt 0) {
        return [pscustomobject]@{ Found = $null; UpdateCandidate = $sameContent[0] }
    }

    # Genuinely absent. The caller creates it.
    return [pscustomobject]@{ Found = $null; UpdateCandidate = $null }
}


# --- Main Logic ---

try {
    # 1. Resolve Zone ID
    $ZoneId = Get-ZoneId -ZoneName $Zone
    Write-Verbose "Found Zone ID: $ZoneId"

    # --- EXPORT ALL Operation (read-only full record dump) ---
    # Surfaces the complete, paginated record set (the same Get-AllDnsRecords
    # the Audit path fetches) to stdout AND a CSV artifact. Unlike -List, this
    # is not name-filtered, so it returns every record in the zone.
    if ($ExportAll) {
        $allRecords = Get-AllDnsRecords -ZoneId $ZoneId
        $projected = $allRecords |
            Select-Object id, type, name, content, proxied, ttl, priority |
            Sort-Object type, name
        Write-Host "Full DNS record export for zone '$Zone' ($($projected.Count) records):" -ForegroundColor Cyan
        $projected | Format-Table -AutoSize
        $projected | Export-Csv -Path $OutputFile -NoTypeInformation -Encoding utf8
        Write-Host "Exported $($projected.Count) records to $OutputFile" -ForegroundColor Green
        return
    }

    # --- ZONE STATUS (read-only) ---
    # Written to the output stream, so a caller can branch on it -- workflow
    # 105's records list refuses an ACTIVE zone unless told otherwise.
    if ($ZoneStatus) {
        $zoneInfo = (Invoke-CfApi -Method 'GET' -Uri "/zones/$ZoneId").result
        Write-Output ([string]$zoneInfo.status)
        return
    }

    # 2. Resolve Full Record Name
    if ($Name -eq '@') {
        $RecordName = $Zone
    }
    else {
        # If user passed full fqdn (e.g. staging.example.org) use it, otherwise append zone
        if ($Name.EndsWith($Zone)) { $RecordName = $Name }
        else { $RecordName = "$Name.$Zone" }
    }

    # 3. Search for existing records
    $queryParams = @{
        name = $RecordName
    }
    if ($Type) { $queryParams['type'] = $Type }

    $existing = (Invoke-CfApi -Method 'GET' -Uri "/zones/$ZoneId/dns_records" -Params $queryParams).result

    # --- LIST Operation ---
    if ($List) {
        if ($existing.Count -eq 0) { Write-Warning "No records found for $RecordName" }
        else {
            $existing | Select-Object id, type, name, content, proxied, ttl | Format-Table -AutoSize
        }
        return
    }

    # --- AUDIT Operation ---
    if ($Audit) {
        Write-Host "Running Compliance Audit for Zone: $Zone" -ForegroundColor Cyan
        
        # Helper to find
        $allRecords = Get-AllDnsRecords -ZoneId $ZoneId

        # 0. CNAME Inventory (helps identify other required CNAMEs beyond WWW)
        $cnameRecords = $allRecords | Where-Object { $_.type -eq 'CNAME' } | Sort-Object name
        if (-not $cnameRecords -or $cnameRecords.Count -eq 0) {
            Write-Host "[INFO] No CNAME records found in zone." -ForegroundColor DarkGray
        }
        else {
            Write-Host "CNAME inventory:" -ForegroundColor DarkCyan
            foreach ($rec in $cnameRecords) {
                Write-Host (" - {0} -> {1} (proxied={2}, ttl={3})" -f $rec.name, $rec.content, $rec.proxied, $rec.ttl)
            }
        }

        # Audit against the provider the domain is SUPPOSED to be on — explicit
        # choice, else the registry. Auditing against whatever the zone happens
        # to have would make every zone self-consistent by definition and the
        # check worthless; the point is to surface the gap between intent and
        # reality, including "this should be Google and it is not".
        $explicitProvider = if ($PSBoundParameters.ContainsKey('MailProvider')) { $MailProvider } else { '' }
        $registry = Get-MailProviderRegistry -Path $MailProviderRegistry
        $auditProvider = Resolve-MailProviderForZone -ZoneName $Zone -Registry $registry -Explicit $explicitProvider
        $auditMail = ($auditProvider -ne 'Unchanged')

        if ($auditMail) {
            $mailProfile = Get-MailProviderProfile -Provider $auditProvider -ZoneName $Zone
            Write-Host "Auditing mail against provider: $($mailProfile.DisplayName)" -ForegroundColor Cyan
        }
        else {
            # Report what it has, assert nothing. An unmanaged domain is not
            # non-compliant for having whatever mail its owner set up.
            $observed = Resolve-MailProvider -Records $allRecords -ZoneName $Zone -Fallback 'Unchanged'
            $observedLabel = if ($observed -eq 'Unchanged') { 'no recognised provider' } else { (Get-MailProviderProfile -Provider $observed -ZoneName $Zone).DisplayName }
            Write-Host "Mail: NOT MANAGED for $Zone (not in the registry) - observed: $observedLabel. No mail assertions made." -ForegroundColor DarkGray
        }

        # 0b. Required CNAMEs (provider service records + GitHub Pages)
        $githubPagesProxied = [bool]$ProxyGitHubPages
        $requiredCnames = @()
        if ($auditMail) {
            foreach ($cname in $mailProfile.Cnames) {
                $requiredCnames += @{ Name = "$($cname.Name).$Zone"; Content = $cname.Content; Proxied = $false }
            }
        }
        $requiredCnames += @{ Name = "www.$Zone"; Content = (Get-GhPagesWwwTarget); Proxied = $githubPagesProxied }

        foreach ($req in $requiredCnames) {
            $candidates = $allRecords | Where-Object { $_.type -eq 'CNAME' -and $_.name -eq $req.Name }
            $match = $candidates | Where-Object { $_.content -eq $req.Content -and $_.proxied -eq $req.Proxied }

            if ($match) {
                Write-Host "[OK] Required CNAME present: $($req.Name)" -ForegroundColor Green
            }
            elseif ($candidates) {
                $example = $candidates | Select-Object -First 1
                Write-Warning "[DIFFERS] Required CNAME $($req.Name): found '$($example.content)' (proxied=$($example.proxied)), expected '$($req.Content)' (proxied=$($req.Proxied))"
            }
            else {
                Write-Warning "[MISSING] Required CNAME $($req.Name) -> $($req.Content) (proxied=$($req.Proxied))"
            }
        }

        # 0c. Required SRV records (provider service records; Google has none)
        $requiredSrvs = @()
        if ($auditMail) {
            foreach ($srv in $mailProfile.Srvs) {
                $requiredSrvs += @{ Name = "$($srv.Name).$Zone"; Priority = $srv.Data.priority; Weight = $srv.Data.weight; Port = $srv.Data.port; Target = $srv.Data.target }
            }
        }

        foreach ($req in $requiredSrvs) {
            $candidates = $allRecords | Where-Object { $_.type -eq 'SRV' -and $_.name -eq $req.Name }
            $match = $candidates | Where-Object {
                $_.data -and
                [int]$_.data.priority -eq [int]$req.Priority -and
                [int]$_.data.weight -eq [int]$req.Weight -and
                [int]$_.data.port -eq [int]$req.Port -and
                $_.data.target -eq $req.Target
            }

            if ($match) {
                Write-Host "[OK] Required SRV present: $($req.Name)" -ForegroundColor Green
            }
            elseif ($candidates) {
                $example = $candidates | Select-Object -First 1
                Write-Warning "[DIFFERS] Required SRV $($req.Name): found '$($example.data.priority) $($example.data.weight) $($example.data.port) $($example.data.target)', expected '$($req.Priority) $($req.Weight) $($req.Port) $($req.Target)'"
            }
            else {
                Write-Warning "[MISSING] Required SRV $($req.Name) -> $($req.Priority) $($req.Weight) $($req.Port) $($req.Target)"
            }
        }
        
        # 1. Mail provider MX (managed domains only)
        if ($auditMail) {
            $mx = Get-ProviderMxRecord -Records $allRecords -MailProfile $mailProfile -ZoneName $Zone
            if ($mx) { Write-Host "[OK] $($mailProfile.DisplayName) MX Record found ($($mx.content))" -ForegroundColor Green }
            else { Write-Warning "[MISSING] $($mailProfile.DisplayName) MX Record ($($mailProfile.MxMatch))" }

            # 1b. A second provider's MX alongside the expected one splits inbound
            # delivery, so surface it as a finding rather than leaving it silent.
            $otherProvider = if ($auditProvider -eq 'Google') { 'Microsoft365' } else { 'Google' }
            $otherProfile = Get-MailProviderProfile -Provider $otherProvider -ZoneName $Zone
            $strayMx = Get-ProviderMxRecord -Records $allRecords -MailProfile $otherProfile -ZoneName $Zone
            if ($strayMx) {
                Write-Warning "[CONFLICT] $($otherProfile.DisplayName) MX also present ($($strayMx.content)) - inbound mail is split between two providers"
            }
        }

        # 2. SPF
        # Note: Cloudflare's API/UI frequently normalizes TXT quoting. Treat normalized content as authoritative
        # to avoid false diffs and unnecessary rewrites.
        if ($auditMail) {
            $spf = $allRecords | Where-Object { $_.type -eq 'TXT' -and $_.name -eq $Zone -and (Normalize-TxtContent -Value $_.content) -like "*$($mailProfile.SpfInclude)*" }
            if ($spf) {
                Write-Host "[OK] $($mailProfile.DisplayName) SPF Record found" -ForegroundColor Green
            }
            else { Write-Warning "[MISSING] $($mailProfile.DisplayName) SPF Record ($($mailProfile.SpfInclude))" }
        }

        # 3. DMARC
        $dmarc = $allRecords | Where-Object { $_.type -eq 'TXT' -and $_.name -like "_dmarc.$Zone" }
        $dmarcValid = $dmarc | Where-Object { (Normalize-TxtContent -Value $_.content) -like 'v=DMARC1*' }
        if ($dmarcValid) {
            $normalizedDmarc = Normalize-TxtContent -Value ($dmarcValid | Select-Object -First 1).content
            $ruaMailtos = Get-DmarcRuaMailtos -DmarcContent $normalizedDmarc

            $hasInternalRua = $ruaMailtos -contains 'mailto:dmarc-rua@freeforcharity.org'
            $hasCloudflareRua = [bool]($ruaMailtos | Where-Object { $_ -like 'mailto:*@dmarc-reports.cloudflare.net' } | Select-Object -First 1)

            if ($hasInternalRua) {
                if ($hasCloudflareRua) {
                    Write-Host "[OK] DMARC Record found (internal+Cloudflare rua)" -ForegroundColor Green
                }
                else {
                    Write-Host "[OK] DMARC Record found (internal rua only)" -ForegroundColor Green
                    Write-Warning "[OPTIONAL] DMARC Record has no Cloudflare rua; enable Cloudflare DMARC Management to add it"
                }
            }
            else {
                if (-not $hasInternalRua) { Write-Warning "[DIFFERS] DMARC Record missing internal rua (mailto:dmarc-rua@freeforcharity.org)" }
                if (-not $hasCloudflareRua) { Write-Warning "[OPTIONAL] DMARC Record has no Cloudflare rua; enable Cloudflare DMARC Management to add it" }
            }
        }
        else { Write-Warning "[MISSING] DMARC Record (_dmarc.$Zone)" }

        # 4. GitHub Pages (A + AAAA Records) — canonical sets from the shared lib (#778)
        $ghV4Ips = @(Get-GhPagesIps)
        $ghV6Ips = @(Get-GhPagesIpv6s)

        $aRecords = $allRecords | Where-Object { $_.type -eq 'A' -and $_.name -eq $Zone }
        $missingV4 = $ghV4Ips | Where-Object { $_ -notin $aRecords.content }
        if ($missingV4.Count -eq 0 -and $aRecords.Count -ge 4) {
            Write-Host "[OK] GitHub Pages A Records found" -ForegroundColor Green
        }
        else {
            Write-Warning "[MISSING/PARTIAL] GitHub Pages A Records. Missing: $($missingV4 -join ', ')"
        }

        $aaaaRecords = $allRecords | Where-Object { $_.type -eq 'AAAA' -and $_.name -eq $Zone }
        $missingV6 = $ghV6Ips | Where-Object { $_ -notin $aaaaRecords.content }
        if ($missingV6.Count -eq 0 -and $aaaaRecords.Count -ge 4) {
            Write-Host "[OK] GitHub Pages AAAA Records found" -ForegroundColor Green
        }
        else {
            Write-Warning "[MISSING/PARTIAL] GitHub Pages AAAA Records. Missing: $($missingV6 -join ', ')"
        }

        # 5. WWW CNAME
        $www = $allRecords | Where-Object { $_.type -eq 'CNAME' -and $_.name -eq "www.$Zone" }
        if ($www) { Write-Host "[OK] WWW CNAME found ($($www.content))" -ForegroundColor Green }
        else { Write-Warning "[MISSING] WWW CNAME record" }

        return
    }

    # --- ENFORCE STANDARD Operation ---
    if ($EnforceStandard) {
        Write-Host "Enforcing FFC Standard Configuration for Zone: $Zone" -ForegroundColor Cyan

        # IMPORTANT: Enforce needs a full record inventory. Without this, it will treat everything as missing.
        $allRecords = Get-AllDnsRecords -ZoneId $ZoneId

        if ($GitHubPagesOnly) {
            Write-Host "GitHubPagesOnly enabled: will only update apex A/AAAA + www CNAME. MX/TXT/SRV/etc will not be modified." -ForegroundColor Yellow

            # Canonical GitHub Pages targets from the shared lib (#778)
            $desiredA = @(Get-GhPagesIps)
            $desiredAAAA = @(Get-GhPagesIpv6s)
            $wwwTarget = Get-GhPagesWwwTarget
            $apexFqdn = $Zone
            $wwwFqdn = "www.$Zone"
            $pagesProxied = [bool]$ProxyGitHubPages
            $pagesTtl = 1

            function Remove-RecordById {
                param(
                    [Parameter(Mandatory = $true)][string]$RecordId,
                    [Parameter(Mandatory = $true)][string]$Type,
                    [Parameter(Mandatory = $true)][string]$Name,
                    [Parameter(Mandatory = $true)][string]$Content
                )
                if ($DryRun) {
                    Write-Host "[DRY-RUN] Would DELETE record: $Type $Name -> $Content (ID: $RecordId)" -ForegroundColor Yellow
                    return
                }
                Write-Host "Deleting record: $Type $Name -> $Content..." -NoNewline
                $null = Invoke-CfApi -Method 'DELETE' -Uri "/zones/$ZoneId/dns_records/$RecordId"
                Write-Host " DONE" -ForegroundColor Green
            }

            function Ensure-MultiValueRecordSet {
                param(
                    [Parameter(Mandatory = $true)][ValidateSet('A', 'AAAA')][string]$Type,
                    [Parameter(Mandatory = $true)][string]$Fqdn,
                    [Parameter(Mandatory = $true)][string[]]$DesiredContents,
                    [Parameter(Mandatory = $true)][bool]$DesiredProxied,
                    [Parameter(Mandatory = $true)][int]$DesiredTtl
                )

                $existingSet = @($allRecords | Where-Object { $_.type -eq $Type -and $_.name -eq $Fqdn })

                # 1) Remove any records that are not part of the desired set
                foreach ($rec in $existingSet) {
                    if ($DesiredContents -notcontains $rec.content) {
                        Remove-RecordById -RecordId $rec.id -Type $rec.type -Name $rec.name -Content $rec.content
                    }
                }

                # Refresh view if we did deletes (Cloudflare API state changed)
                if (-not $DryRun) {
                    $allRecords = Get-AllDnsRecords -ZoneId $ZoneId
                    $existingSet = @($allRecords | Where-Object { $_.type -eq $Type -and $_.name -eq $Fqdn })
                }

                # 2) Ensure each desired content exists, and matches proxied/ttl
                foreach ($content in $DesiredContents) {
                    $match = $existingSet | Where-Object { $_.content -eq $content } | Select-Object -First 1
                    if (-not $match) {
                        $payload = @{ type = $Type; name = $Fqdn; content = $content; ttl = $DesiredTtl; proxied = $DesiredProxied }
                        if ($DryRun) {
                            Write-Host "[DRY-RUN] Would CREATE new record: $Type $Fqdn -> $content (Proxied: $DesiredProxied)" -ForegroundColor Yellow
                        }
                        else {
                            Write-Host "Creating new record: $Type $Fqdn -> $content..." -NoNewline
                            $null = Invoke-CfApi -Method 'POST' -Uri "/zones/$ZoneId/dns_records" -Body $payload
                            Write-Host " DONE" -ForegroundColor Green
                        }
                        continue
                    }

                    $needsUpdate = $false
                    if ([bool]$match.proxied -ne $DesiredProxied) { $needsUpdate = $true }
                    if ([int]$match.ttl -ne [int]$DesiredTtl) { $needsUpdate = $true }

                    if ($needsUpdate) {
                        $payload = @{ type = $Type; name = $Fqdn; content = $content; ttl = $DesiredTtl; proxied = $DesiredProxied }
                        if ($DryRun) {
                            Write-Host "[DRY-RUN] Would UPDATE record $($match.id): $Type $Fqdn -> $content (Proxied: $DesiredProxied)" -ForegroundColor Yellow
                        }
                        else {
                            Write-Host "Updating record $($match.id)..." -NoNewline
                            $null = Invoke-CfApi -Method 'PUT' -Uri "/zones/$ZoneId/dns_records/$($match.id)" -Body $payload
                            Write-Host " DONE" -ForegroundColor Green
                        }
                    }
                    else {
                        Write-Host "  [Skip] $Type $Fqdn -> $content already matches." -ForegroundColor DarkGray
                    }
                }
            }

            function Ensure-WwwCname {
                param(
                    [Parameter(Mandatory = $true)][string]$Fqdn,
                    [Parameter(Mandatory = $true)][string]$Target,
                    [Parameter(Mandatory = $true)][bool]$DesiredProxied,
                    [Parameter(Mandatory = $true)][int]$DesiredTtl
                )

                # Remove any A/AAAA records at www (avoid conflicts)
                $wwwConflicts = @($allRecords | Where-Object { $_.name -eq $Fqdn -and $_.type -in @('A', 'AAAA') })
                foreach ($rec in $wwwConflicts) {
                    Remove-RecordById -RecordId $rec.id -Type $rec.type -Name $rec.name -Content $rec.content
                }

                if (-not $DryRun) {
                    $allRecords = Get-AllDnsRecords -ZoneId $ZoneId
                }

                $existingCnames = @($allRecords | Where-Object { $_.name -eq $Fqdn -and $_.type -eq 'CNAME' })

                if ($existingCnames.Count -eq 0) {
                    $payload = @{ type = 'CNAME'; name = $Fqdn; content = $Target; ttl = $DesiredTtl; proxied = $DesiredProxied }
                    if ($DryRun) {
                        Write-Host "[DRY-RUN] Would CREATE new record: CNAME $Fqdn -> $Target (Proxied: $DesiredProxied)" -ForegroundColor Yellow
                    }
                    else {
                        Write-Host "Creating new record: CNAME $Fqdn -> $Target..." -NoNewline
                        $null = Invoke-CfApi -Method 'POST' -Uri "/zones/$ZoneId/dns_records" -Body $payload
                        Write-Host " DONE" -ForegroundColor Green
                    }
                    return
                }

                foreach ($rec in $existingCnames) {
                    $needsUpdate = $false
                    if ($rec.content -ne $Target) { $needsUpdate = $true }
                    if ([bool]$rec.proxied -ne $DesiredProxied) { $needsUpdate = $true }
                    if ([int]$rec.ttl -ne [int]$DesiredTtl) { $needsUpdate = $true }

                    if (-not $needsUpdate) {
                        Write-Host "  [Skip] CNAME $Fqdn matches desired state." -ForegroundColor DarkGray
                        continue
                    }

                    $payload = @{ type = 'CNAME'; name = $Fqdn; content = $Target; ttl = $DesiredTtl; proxied = $DesiredProxied }
                    if ($DryRun) {
                        Write-Host "[DRY-RUN] Would UPDATE record $($rec.id): CNAME $Fqdn -> $Target (Proxied: $DesiredProxied)" -ForegroundColor Yellow
                    }
                    else {
                        Write-Host "Updating record $($rec.id)..." -NoNewline
                        $null = Invoke-CfApi -Method 'PUT' -Uri "/zones/$ZoneId/dns_records/$($rec.id)" -Body $payload
                        Write-Host " DONE" -ForegroundColor Green
                    }
                }
            }

            Ensure-MultiValueRecordSet -Type 'A' -Fqdn $apexFqdn -DesiredContents $desiredA -DesiredProxied $pagesProxied -DesiredTtl $pagesTtl
            Ensure-MultiValueRecordSet -Type 'AAAA' -Fqdn $apexFqdn -DesiredContents $desiredAAAA -DesiredProxied $pagesProxied -DesiredTtl $pagesTtl
            Ensure-WwwCname -Fqdn $wwwFqdn -Target $wwwTarget -DesiredProxied $pagesProxied -DesiredTtl $pagesTtl

            return
        }

        # DMARC Management API probing is intentionally disabled by default (too noisy and not routable).
        # Set FFC_CF_DMARCMGMT_DEBUG=1 to run the probe/attempts.
        if ($env:FFC_CF_DMARCMGMT_DEBUG -eq '1') {
            if ($DryRun) {
                Write-Host "[DRY-RUN] Would attempt DMARC Management API probe/enable for $Zone" -ForegroundColor Yellow
            }
            else {
                $null = Enable-DmarcManagement -ZoneId $ZoneId -ZoneName $Zone
            }
        }

        # A domain is on EXACTLY ONE provider. Resolve which, then enforce that
        # provider's whole set and retire the other's — the two halves are not
        # independently selectable, which is the point: a zone carrying both
        # providers' MX has its inbound mail split between them.
        $explicitProvider = if ($PSBoundParameters.ContainsKey('MailProvider')) { $MailProvider } else { '' }
        $registry = Get-MailProviderRegistry -Path $MailProviderRegistry
        $resolvedProvider = Resolve-MailProviderForZone -ZoneName $Zone -Registry $registry -Explicit $explicitProvider

        # NOT LISTED = NOT MANAGED. No MX, no SPF, no service records are
        # created, changed or deleted for a domain nobody opted in. This is the
        # default on purpose: of the 391 domains surveyed on 2026-08-04, only 56
        # are FFC-managed mailboxes, and imposing a provider on the rest would
        # have broken live mail for 35 Google zones and 46 on other hosts.
        $manageMail = ($resolvedProvider -ne 'Unchanged')
        $providerSource = if ($explicitProvider) { '-MailProvider' } elseif ($registry.Domains.ContainsKey($Zone.Trim().ToLowerInvariant())) { 'registry' } else { 'registry default' }

        if ($manageMail) {
            $mailProfile = Get-MailProviderProfile -Provider $resolvedProvider -ZoneName $Zone
            $foreignProvider = if ($resolvedProvider -eq 'Google') { 'Microsoft365' } else { 'Google' }
            $foreignProfile = Get-MailProviderProfile -Provider $foreignProvider -ZoneName $Zone
            Write-Host "Mail provider: $($mailProfile.DisplayName) (from $providerSource)" -ForegroundColor Cyan
        }
        else {
            Write-Host "Mail: NOT MANAGED for $Zone (no registry entry, no -MailProvider). Mail records will not be touched." -ForegroundColor DarkGray
        }

        # MOVING mail between providers ALWAYS requires typed confirmation —
        # registry entry or not. The registry states policy; the confirmation
        # states "yes, move it, now". Keeping those separate is what stops a
        # routine enforcement run from migrating a charity's mail as a side
        # effect of some unrelated fix, and it makes editing the registry safe
        # on its own.
        #
        # Checked here, before a single record is written, so a refusal leaves
        # the zone exactly as it was rather than half-migrated.
        if ($manageMail) {
            $livedProvider = Resolve-MailProvider -Records $allRecords -ZoneName $Zone -Fallback $resolvedProvider
            if ($livedProvider -ne $resolvedProvider) {
                $livedProfile = Get-MailProviderProfile -Provider $livedProvider -ZoneName $Zone
                Write-Warning "[MAIL MOVE] $Zone currently has $($livedProfile.DisplayName) mail records; it resolves to $($mailProfile.DisplayName) (from $providerSource)."

                if (Test-MailProviderChangeConfirmed -ZoneName $Zone -Confirmation $ConfirmMailProviderChange) {
                    Write-Host "[MAIL MOVE] Confirmed for $Zone - proceeding with the move." -ForegroundColor Yellow
                }
                else {
                    $message = @(
                        "Refusing to move mail for '$Zone' from $($livedProfile.DisplayName) to $($mailProfile.DisplayName) without confirmation.",
                        "This changes where the domain's inbound mail is delivered.",
                        "If that is intended, re-run with -ConfirmMailProviderChange '$Zone'",
                        "(workflow 106: set confirm_mail_change to '$Zone').",
                        "If it is NOT intended, correct data/mail-providers.json instead."
                    ) -join ' '

                    # A dry run writes nothing, so let it show the diff — that is
                    # how an operator sees what the move would do before agreeing
                    # to it. Only a live run is refused.
                    if ($DryRun) {
                        Write-Warning "[MAIL MOVE] $message"
                        Write-Warning "[MAIL MOVE] Previewing anyway because this is a dry run; a live run would stop here."
                    }
                    else {
                        throw $message
                    }
                }
            }
        }

        $wwwTarget = Get-GhPagesWwwTarget

        # GitHub Pages should be DNS-only by default to allow GitHub to validate and issue SSL.
        # Use -ProxyGitHubPages to preserve the ability to orange-cloud these records if needed.
        $githubPagesProxied = [bool]$ProxyGitHubPages
        
        # Define Standard Records
        #
        # The mail half comes from the provider profile; DMARC and the GitHub
        # Pages records below are provider-agnostic and apply either way.
        # DMARC is provider-agnostic and applies to every zone; the mail
        # records below are added only for a domain that opted in.
        $standards = @(
            @{ Type = 'TXT'; Name = '_dmarc'; Content = 'v=DMARC1; p=none'; EnsureInternalRua = $true; PreserveCloudflareRua = $true; InternalRua = 'mailto:dmarc-rua@freeforcharity.org' }
        )

        if ($manageMail) {
            # SPF: rewrite the provider include in place. MatchContains finds an
            # already-correct record; SpfCutover tells the TXT branch to edit an
            # existing v=spf1 rather than add a second one (two = permerror).
            $standards += @{ Type = 'TXT'; Name = '@'; Content = $mailProfile.SpfContent; MatchContains = $mailProfile.SpfInclude; SpfCutover = $true; SpfRemoveIncludes = @($foreignProfile.SpfInclude) }

            # MX first, then any provider service records (M365 has CNAMEs and
            # Teams SRVs; Google has none). Created BEFORE the foreign provider's
            # records are removed, so the zone is never left without an MX.
            foreach ($mx in $mailProfile.MxRecords) {
                $standards += @{ Type = 'MX'; Name = '@'; Content = $mx.Content; Priority = $mx.Priority; MatchContent = $mailProfile.MxMatch }
            }
            foreach ($cname in $mailProfile.Cnames) {
                $standards += @{ Type = 'CNAME'; Name = $cname.Name; Content = $cname.Content; Proxied = $false }
            }
            foreach ($srv in $mailProfile.Srvs) {
                $standards += @{ Type = 'SRV'; Name = $srv.Name; Data = $srv.Data }
            }
        }

        # GitHub Pages apex A/AAAA + www CNAME — generated from the shared lib
        # (#778) so the Pages IP set has exactly one source. Appended in the
        # same order the literals used to be (A x4, AAAA x4, www) so the
        # enforcement output is unchanged.
        foreach ($ghIp in @(Get-GhPagesIps)) {
            $standards += @{ Type = 'A'; Name = '@'; Content = $ghIp; Proxied = $githubPagesProxied }
        }
        foreach ($ghIp6 in @(Get-GhPagesIpv6s)) {
            $standards += @{ Type = 'AAAA'; Name = '@'; Content = $ghIp6; Proxied = $githubPagesProxied }
        }
        $standards += @{ Type = 'CNAME'; Name = 'www'; Content = $wwwTarget; Proxied = $githubPagesProxied }

        foreach ($std in $standards) {
            $recName = if ($std.Name -eq '@') { $Zone } else { "$($std.Name).$Zone" }
            
            # Re-use the existing logic by calling the script recursively or refactoring.
            # For simplicity and safety within this function, we will call the logic we just verified.
            # We construct the arguments to simulate a "Single Record Ensure" call.
            
            Write-Host "Checking standard record: $($std.Type) $($std.Name)..." -NoNewline
            
            # We can't easily recurse inside the same script execution context without dot-sourcing, 
            # so we will use the logic we built for internal function usage? 
            # Actually, `Update-CloudflareDns.ps1` is a script, so we can call it.
            # But calling it 8 times might be slow on auth. 
            # BETTER: We implement the "Check & Create" logic right here, reusing the helper variables.

            # 1. Check existence (and identify update candidates)
            $stdContent = $std.Content
            $desiredData = $null
            if ($std.Type -eq 'SRV' -and $std.ContainsKey('Data')) { $desiredData = $std.Data }
            $desiredProxied = $null
            if ($std.Type -in @('A', 'AAAA', 'CNAME')) {
                $desiredProxied = $true
                if ($std.ContainsKey('Proxied')) { $desiredProxied = [bool]$std.Proxied }
            }
            $candidates = $allRecords | Where-Object { $_.type -eq $std.Type -and $_.name -eq $recName }

            $foundRecord = $null
            $updateCandidate = $null

            switch ($std.Type) {
                'MX' {
                    # Cloudflare stores MX target in `content` and priority separately.
                    # Treat as present if any apex MX points at the desired provider's
                    # mail hosts with the desired priority. MatchContent is a wildcard
                    # so a provider with several valid targets (Google's legacy ALT*
                    # set, M365's per-tenant host) still matches.
                    $mxMatch = if ($std.ContainsKey('MatchContent') -and $std.MatchContent) { $std.MatchContent } else { $stdContent }
                    $foundRecord = $candidates | Where-Object {
                        $_.content -like $mxMatch -and
                        ($null -eq $std.Priority -or $_.priority -eq $std.Priority)
                    }
                }
                'TXT' {
                    if ($std.ContainsKey('MatchContains') -and $std.MatchContains) {
                        # SPF. The apex SPF is edited IN PLACE, never duplicated:
                        # two v=spf1 records at one name is a permerror (RFC 7208
                        # 4.5) that breaks authentication for EVERY sender, not
                        # just this provider's.
                        #
                        # The desired record is computed once, from the live one,
                        # and compared against it. That single comparison decides
                        # everything -- which matters because the old shape asked
                        # only "does it carry OUR include?" and treated a yes as
                        # done. A zone carrying BOTH providers' includes answered
                        # yes, so the foreign one could never be removed: the
                        # branch that strips it only ran when ours was absent.
                        # That is the state slopestohope.org was left in after
                        # its Google cutover, and it is the normal state for any
                        # domain whose SPF was hand-edited before enforcement.
                        #
                        # A stale foreign include is not cosmetic. It authorises a
                        # tenant that no longer sends for the domain, and it burns
                        # one of the 10 DNS lookups RFC 7208 4.6.4 allows before
                        # the record hard-fails as a permerror.
                        # The decision lives in Resolve-ApexSpfAction so it is
                        # reachable by the tests -- see the note on that function.
                        $removeIncludes = @()
                        if ($std.ContainsKey('SpfRemoveIncludes') -and $std.SpfRemoveIncludes) { $removeIncludes = @($std.SpfRemoveIncludes) }
                        $spfCutover = [bool]($std.ContainsKey('SpfCutover') -and $std.SpfCutover)

                        $existingSpf = $candidates | Where-Object { (Normalize-TxtContent -Value $_.content) -like 'v=spf1*' } | Select-Object -First 1
                        $spfAction = Resolve-ApexSpfAction -ExistingSpf $existingSpf -DesiredInclude $std.MatchContains -RemoveIncludes $removeIncludes -Cutover $spfCutover

                        switch ($spfAction.Action) {
                            'none' {
                                $foundRecord = $existingSpf
                                $stdContent = $existingSpf.content
                            }
                            'update' {
                                $updateCandidate = $existingSpf
                                $stdContent = Quote-TxtContent -Value $spfAction.Content
                            }
                            # 'create' leaves both unset, so the caller falls
                            # through to creating the provider's standard record.
                        }
                    }
                    elseif ($std.Name -eq '_dmarc') {
                        $foundRecord = $candidates | Where-Object { (Normalize-TxtContent -Value $_.content) -like 'v=DMARC1*' }
                        $ensureInternalRua = $false
                        $preserveCloudflareRua = $false
                        $internalRua = 'mailto:dmarc-rua@freeforcharity.org'
                        if ($std.ContainsKey('EnsureInternalRua')) { $ensureInternalRua = [bool]$std.EnsureInternalRua }
                        if ($std.ContainsKey('PreserveCloudflareRua')) { $preserveCloudflareRua = [bool]$std.PreserveCloudflareRua }
                        if ($std.ContainsKey('InternalRua') -and $std.InternalRua) { $internalRua = [string]$std.InternalRua }

                        if ($foundRecord) {
                            $dmarcCandidate = $foundRecord | Select-Object -First 1
                            $normalized = Normalize-TxtContent -Value $dmarcCandidate.content
                            $existingRua = Get-DmarcRuaMailtos -DmarcContent $normalized

                            $hasInternalRua = $existingRua -contains $internalRua
                            $hasCloudflareRua = $false
                            if ($preserveCloudflareRua) {
                                $hasCloudflareRua = [bool]($existingRua | Where-Object { $_ -like 'mailto:*@dmarc-reports.cloudflare.net' } | Select-Object -First 1)
                            }
                            # Only update when needed: missing required internal rua.
                            if ($ensureInternalRua -and -not $hasInternalRua) {
                                $updateCandidate = $dmarcCandidate
                                $desiredRua = @($existingRua)
                                $desiredRua += $internalRua
                                $desiredNormalized = Set-DmarcRuaMailtos -DmarcContent $normalized -RuaMailtos $desiredRua
                                $stdContent = $desiredNormalized
                                $foundRecord = $null
                            }
                            else {
                                # Already compliant; do not rewrite just to normalize formatting/order.
                                $stdContent = $dmarcCandidate.content
                            }
                        }
                        elseif ($candidates) {
                            # Prefer updating an existing _dmarc TXT rather than creating duplicates.
                            $updateCandidate = $candidates | Select-Object -First 1
                            $desiredNormalized = Set-DmarcRuaMailtos -DmarcContent $stdContent -RuaMailtos @($internalRua)
                            $stdContent = $desiredNormalized
                        }
                        else {
                            $desiredNormalized = Set-DmarcRuaMailtos -DmarcContent $stdContent -RuaMailtos @($internalRua)
                            $stdContent = $desiredNormalized
                        }
                    }
                    else {
                        $foundRecord = $candidates | Where-Object { $_.content -eq $stdContent }
                    }
                }
                'A' {
                    # A/AAAA are multi-value in our standard (GitHub Pages needs
                    # four of each at the apex). A genuinely missing value is
                    # CREATED rather than swapped into an arbitrary existing
                    # record; only a proxy-flag difference on the SAME content
                    # becomes an update. See Resolve-MultiValueRecordMatch (#1053).
                    $m = Resolve-MultiValueRecordMatch -Candidates @($candidates) -DesiredContent $stdContent -DesiredProxied $desiredProxied
                    $foundRecord = $m.Found
                    if ($m.UpdateCandidate) { $updateCandidate = $m.UpdateCandidate }
                }
                'AAAA' {
                    $m = Resolve-MultiValueRecordMatch -Candidates @($candidates) -DesiredContent $stdContent -DesiredProxied $desiredProxied
                    $foundRecord = $m.Found
                    if ($m.UpdateCandidate) { $updateCandidate = $m.UpdateCandidate }
                }
                'CNAME' {
                    $foundRecord = $candidates | Where-Object { $_.content -eq $stdContent -and ($null -eq $desiredProxied -or $_.proxied -eq $desiredProxied) }
                    if (-not $foundRecord -and $candidates) {
                        # Prefer updating existing CNAME rather than creating a second one.
                        $updateCandidate = ($candidates | Where-Object { $_.content -eq $stdContent } | Select-Object -First 1)
                        if (-not $updateCandidate) { $updateCandidate = $candidates | Select-Object -First 1 }
                    }
                }
                'SRV' {
                    if (-not $desiredData) { break }
                    $foundRecord = $candidates | Where-Object {
                        $_.data -and
                        ($null -eq $_.data.service -or $_.data.service -eq $desiredData.service) -and
                        ($null -eq $_.data.proto -or $_.data.proto -eq $desiredData.proto) -and
                        ($null -eq $_.data.name -or $_.data.name -eq $desiredData.name) -and
                        [int]$_.data.priority -eq [int]$desiredData.priority -and
                        [int]$_.data.weight -eq [int]$desiredData.weight -and
                        [int]$_.data.port -eq [int]$desiredData.port -and
                        $_.data.target -eq $desiredData.target
                    }
                    if (-not $foundRecord -and $candidates) {
                        $updateCandidate = $candidates | Select-Object -First 1
                    }
                }
                default {
                    $foundRecord = $candidates | Where-Object { $_.content -eq $stdContent }
                }
            }

            # Cloudflare UI warns when TXT content isn't wrapped in quotes.
            # Normalize-TxtContent already strips quotes for comparisons, so we can safely update
            # existing TXT records into the quoted form without changing the normalized value.
            if ($std.Type -eq 'TXT' -and $foundRecord) {
                $existingTxt = $foundRecord | Select-Object -First 1
                if ($existingTxt -and -not (Is-TxtQuoted -Value $existingTxt.content)) {
                    $updateCandidate = $existingTxt
                    $stdContent = Quote-TxtContent -Value $existingTxt.content
                    $foundRecord = $null
                }
            }

            if ($foundRecord) {
                Write-Host " [OK]" -ForegroundColor Green
            }
            else {
                if ($updateCandidate) {
                    Write-Host " [DIFFERS] -> Updating..." -ForegroundColor Yellow

                    $updatePayload = @{
                        type = $std.Type
                        name = $recName
                        ttl  = 1
                    }
                    if ($std.Type -eq 'SRV') {
                        $updatePayload['data'] = $desiredData
                    }
                    else {
                        if ($std.Type -eq 'TXT') {
                            $updatePayload['content'] = Quote-TxtContent -Value $stdContent
                        }
                        else {
                            $updatePayload['content'] = $stdContent
                        }
                    }
                    if ($std.Type -eq 'MX') { $updatePayload['priority'] = $std.Priority }
                    if ($std.Type -in @('A', 'AAAA', 'CNAME') -and $null -ne $desiredProxied) { $updatePayload['proxied'] = $desiredProxied }

                    if (-not $DryRun) {
                        try {
                            $null = Invoke-CfApi -Method 'PUT' -Uri "/zones/$ZoneId/dns_records/$($updateCandidate.id)" -Body $updatePayload
                            Write-Host "UPDATED" -ForegroundColor Green
                        }
                        catch {
                            Write-Error "Failed to update $($std.Type) $recName (ID: $($updateCandidate.id))"
                        }
                    }
                    else {
                        if ($std.Type -eq 'SRV') {
                            $d = $desiredData
                            $details = "service=$($d.service) proto=$($d.proto) name=$($d.name) priority=$($d.priority) weight=$($d.weight) port=$($d.port) target=$($d.target)"
                            Write-Host "[DRY-RUN] Would UPDATE record $($updateCandidate.id): $($std.Type) $recName -> $details" -ForegroundColor Yellow
                        }
                        else {
                            $details = $stdContent
                            if ($std.Type -in @('A', 'AAAA', 'CNAME') -and $null -ne $desiredProxied) {
                                $details = "$details (Proxied: $desiredProxied)"
                            }
                            Write-Host "[DRY-RUN] Would UPDATE record $($updateCandidate.id): $($std.Type) $recName -> $details" -ForegroundColor Yellow
                        }
                    }
                    continue
                }

                Write-Host " [MISSING] -> Creating..." -ForegroundColor Yellow
                
                # Payload
                $newPayload = @{
                    type = $std.Type
                    ttl  = 1 # Auto
                }
                if ($std.Type -eq 'SRV') {
                    $newPayload['data'] = $desiredData
                }
                else {
                    if ($std.Type -eq 'TXT') {
                        $newPayload['content'] = Quote-TxtContent -Value $stdContent
                    }
                    else {
                        $newPayload['content'] = $stdContent
                    }
                }
                if ($std.Type -eq 'MX') { $newPayload['priority'] = $std.Priority }
                # Proxied? Standard FFC: Pages A/CNAME = Proxied? Usually Yes for SSL. 
                # M365 = No.
                if ($std.Type -in @('A', 'AAAA', 'CNAME') -and $null -ne $desiredProxied) { $newPayload['proxied'] = $desiredProxied }
                
                # Name must be FQDN for the API
                $newPayload['name'] = $recName

                if (-not $DryRun) {
                    try {
                        $null = Invoke-CfApi -Method 'POST' -Uri "/zones/$ZoneId/dns_records" -Body $newPayload
                        Write-Host "CREATED" -ForegroundColor Green
                    }
                    catch {
                        Write-Error "Failed to create $($std.Type) $recName"
                    }
                }
                else {
                    if ($std.Type -eq 'SRV') {
                        $d = $desiredData
                        $details = "service=$($d.service) proto=$($d.proto) name=$($d.name) priority=$($d.priority) weight=$($d.weight) port=$($d.port) target=$($d.target)"
                        Write-Host "[DRY-RUN] Would CREATE new record: $($std.Type) $recName -> $details" -ForegroundColor Yellow
                    }
                    else {
                        $details = $stdContent
                        if ($std.Type -in @('A', 'AAAA', 'CNAME') -and $null -ne $desiredProxied) {
                            $details = "$details (Proxied: $desiredProxied)"
                        }
                        Write-Host "[DRY-RUN] Would CREATE new record: $($std.Type) $recName -> $details" -ForegroundColor Yellow
                    }
                }
            }
        }

        # --- Mail provider cutover: retire the OTHER provider's records ---
        #
        # Always runs: a domain is on exactly one provider, so the other's
        # records are by definition wrong and splitting inbound mail.
        #
        # What keeps this safe for 101/102/103 — which pass no -MailProvider —
        # is the registry, not restraint. They resolve each domain to its
        # RECORDED provider, so a zone deliberately put on Google stays on
        # Google. That is why the registry had to exist before this pass could
        # be unconditional: without it, "enforce the standard" would have meant
        # "cut every unlisted Google domain back to Microsoft".
        #
        # Runs last, on purpose. The desired provider's MX is already in place by
        # the time anything is deleted, so the zone never sits with no MX at all —
        # which would be worse than a brief overlap, because senders fall back to
        # the apex A record (Cloudflare proxy IPs here) and mail is lost outright.
        #
        # Only MX / service CNAMEs / SRVs are considered. SPF is NOT deleted here:
        # it is a single shared record that the standards loop above rewrites in
        # place, and DKIM (google._domainkey, selector*._domainkey) is left alone
        # because those keys are minted in the provider's admin console.
        if (-not $manageMail) {
            Write-Host "--- Mail Cutover: skipped ($Zone is not managed) ---" -ForegroundColor DarkGray
            return
        }

        Write-Host "--- Mail Cutover: retiring $($foreignProfile.DisplayName) records ---" -ForegroundColor Cyan

        $foreignRecords = @(Get-ForeignMailRecord -Records $allRecords -ForeignProfile $foreignProfile -ZoneName $Zone)

        if ($foreignRecords.Count -eq 0) {
            Write-Host "  [OK] No $($foreignProfile.DisplayName) mail records present." -ForegroundColor Green
        }
        else {
            foreach ($rec in $foreignRecords) {
                $what = "$($rec.type) $($rec.name) -> $($rec.content)"
                if ($DryRun) {
                    Write-Host "[DRY-RUN] Would DELETE $($foreignProfile.DisplayName) record: $what (ID: $($rec.id))" -ForegroundColor Yellow
                }
                else {
                    Write-Host "Deleting $($foreignProfile.DisplayName) record: $what..." -NoNewline
                    try {
                        $null = Invoke-CfApi -Method 'DELETE' -Uri "/zones/$ZoneId/dns_records/$($rec.id)"
                        Write-Host " DELETED" -ForegroundColor Green
                    }
                    catch {
                        Write-Error "Failed to delete $what"
                    }
                }
            }
        }

        return
    }

    # --- REMOVE Operation ---
    if ($Remove) {
        # Removal compares `content`, which CAA and SRV do not match reliably
        # (they are written as `data`). Refuse rather than delete the wrong one.
        if ($Type -in @('CAA', 'SRV')) { throw "Removing $Type records is not supported by this script; delete it in the Cloudflare dashboard." }
        if ($existing.Count -eq 0) {
            Write-Warning "No records found to delete for $RecordName ($Type)"
            return
        }
        foreach ($rec in $existing) {
            # Safety: if Content is specified, only delete matching records.
            # The decision lives in Test-DnsRecordShouldRemove so it is
            # reachable by the tests -- see the note on that function.
            if (-not (Test-DnsRecordShouldRemove -Record $rec -DesiredContent $Content)) {
                Write-Verbose "Skipping record $($rec.id) (Content mismatch: '$($rec.content)' != '$Content')"
                continue
            }

            if ($DryRun) {
                Write-Host "[DRY-RUN] Would DELETE record: $($rec.type) $RecordName -> $($rec.content) (ID: $($rec.id))" -ForegroundColor Yellow
            }
            else {
                Write-Host "Deleting record: $($rec.type) $RecordName -> $($rec.content)..." -NoNewline
                $null = Invoke-CfApi -Method 'DELETE' -Uri "/zones/$ZoneId/dns_records/$($rec.id)"
                Write-Host " DONE" -ForegroundColor Green
            }
        }
        return
    }

    # --- SET (Create/Update) Operation ---
    
    # Prepare payload — see Get-DnsRecordPayload for the TXT quoting rule.
    $payload = Get-DnsRecordPayload -Type $Type -RecordName $RecordName -Content $Content `
        -Ttl $Ttl -Proxied $Proxied.IsPresent -Priority $Priority

    # Check for matches (Same Type)
    $existingSameType = $existing | Where-Object { $_.type -eq $Type }

    # --- LOGIC BRANCH: Multi-Value Types (MX, TXT; A/AAAA under -AddValue) ---
    # These types allow multiple records with the same name.
    # Logic: Ensure ONE record exists with this content. Do not overwrite others.
    # The decision lives in Resolve-DnsSetAction so it is reachable by the tests.
    if ($Type -in @('MX', 'TXT', 'CAA', 'SRV') -or ($AddValue -and $Type -in @('A', 'AAAA'))) {
        $desiredPriority = if ($Type -eq 'MX' -and $PSBoundParameters.ContainsKey('Priority')) { $Priority } else { $null }
        $plan = Resolve-DnsSetAction -Type $Type -Existing $existingSameType -DesiredContent $Content `
            -Priority $desiredPriority -Proxied $Proxied.IsPresent
        $label = if ($Type -eq 'MX') { "$Type $RecordName -> $Content (priority $Priority)" } else { "$Type $RecordName -> $Content" }

        switch ($plan.Action) {
            'skip' {
                Write-Verbose "Exact match found (ID: $($plan.Record.id))."
                Write-Host "  [Skip] $Type $RecordName $Content matches desired state." -ForegroundColor DarkGray
            }
            'update' {
                if ($DryRun) {
                    Write-Host "[DRY-RUN] Would UPDATE record $($plan.Record.id) to: $label" -ForegroundColor Yellow
                }
                else {
                    Write-Host "Updating record $($plan.Record.id) to: $label..." -NoNewline
                    $null = Invoke-CfApi -Method 'PUT' -Uri "/zones/$ZoneId/dns_records/$($plan.Record.id)" -Body $payload
                    Write-Host " DONE" -ForegroundColor Green
                }
            }
            default {
                if ($DryRun) {
                    Write-Host "[DRY-RUN] Would CREATE new record: $label" -ForegroundColor Yellow
                }
                else {
                    Write-Host "Creating new record: $label..." -NoNewline
                    $null = Invoke-CfApi -Method 'POST' -Uri "/zones/$ZoneId/dns_records" -Body $payload
                    Write-Host " DONE" -ForegroundColor Green
                }
            }
        }
        return
    }

    # --- LOGIC BRANCH: Single-Value / Managed Types (A, AAAA, CNAME) ---
    # These often imply a single state for a subdomain (e.g. www points to X).
    # Logic: Update ALL matching records to the new state.
    
    if ($existingSameType.Count -eq 0) {
        # CREATE
        if ($DryRun) {
            Write-Host "[DRY-RUN] Would CREATE new record: $Type $RecordName -> $Content (Proxied: $Proxied)" -ForegroundColor Yellow
        }
        else {
            Write-Host "Creating new record: $Type $RecordName -> $Content..." -NoNewline
            $null = Invoke-CfApi -Method 'POST' -Uri "/zones/$ZoneId/dns_records" -Body $payload
            Write-Host " DONE" -ForegroundColor Green
        }
    }
    else {
        # UPDATE
        foreach ($rec in $existingSameType) {
            $needsUpdate = $false
            
            if ($rec.content -ne $Content) { $needsUpdate = $true }
            
            # Check proxy status
            if ([bool]$rec.proxied -ne $Proxied) { $needsUpdate = $true } 

            if (-not $needsUpdate) {
                Write-Verbose "Record $($rec.id) is up to date."
                Write-Host "  [Skip] $Type $RecordName matches desired state." -ForegroundColor DarkGray
                continue
            }

            if ($DryRun) {
                Write-Host "[DRY-RUN] Would UPDATE record $($rec.id): $Content (Proxied: $Proxied)" -ForegroundColor Yellow
            }
            else {
                Write-Host "Updating record $($rec.id)..." -NoNewline
                $null = Invoke-CfApi -Method 'PUT' -Uri "/zones/$ZoneId/dns_records/$($rec.id)" -Body $payload
                Write-Host " DONE" -ForegroundColor Green
            }
        }
    }

}
catch {
    Write-Error $_
    exit 1
}

