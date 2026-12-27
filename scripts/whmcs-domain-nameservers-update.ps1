[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Domain,

    [Parameter()]
    [string]$NameServer1,

    [Parameter()]
    [string]$NameServer2,

    [Parameter()]
    [string]$NameServer3,

    [Parameter()]
    [string]$NameServer4,

    [Parameter()]
    [string]$NameServer5,

    [Parameter()]
    [string]$ApiUrl,

    [Parameter()]
    [string]$Identifier,

    [Parameter()]
    [string]$Secret,

    [Parameter()]
    [string]$CredentialsJson,

    [Parameter()]
    [string]$AccessKey,

    [Parameter()]
    [ValidateRange(1, 250)]
    [int]$PageSize = 250,

    [Parameter()]
    [switch]$DryRun,

    # Update only WHMCS's own domain record and do NOT push to the registrar.
    # Before #1953 this was the only behaviour: UpdateClientDomain edits the WHMCS
    # database and never reaches the registrar, so the registry kept the old
    # nameservers while the run reported success (cortesdesignworks.com, 2026-12-06).
    [Parameter()]
    [switch]$WhmcsRecordOnly,

    # Fail (instead of warn) when the public registry (RDAP) does not yet list the
    # new nameservers after the registrar accepted them.
    [Parameter()]
    [switch]$RequireRegistryMatch,

    # Make the set EXACTLY the names given: a slot left out is emptied. Without this a
    # domain moving from four nameservers to two keeps the old third and fourth, so part
    # of its visitors and mail would still be answered by the old provider.
    [Parameter()]
    [switch]$Exact
)

$ErrorActionPreference = 'Stop'

function Resolve-WhmcsCredentials {
    param(
        [string]$IdentifierParam,
        [string]$SecretParam,
        [string]$CredentialsJsonParam
    )

    $id = if ($IdentifierParam) { $IdentifierParam } else { $env:WHMCS_API_IDENTIFIER }
    $sec = if ($SecretParam) { $SecretParam } else { $env:WHMCS_API_SECRET }

    if (-not [string]::IsNullOrWhiteSpace($id) -and -not [string]::IsNullOrWhiteSpace($sec)) {
        return @{ Identifier = $id; Secret = $sec }
    }

    $json = if ($CredentialsJsonParam) { $CredentialsJsonParam } else { $env:WHMCS_API_CREDENTIALS_JSON }
    if ([string]::IsNullOrWhiteSpace($json)) {
        throw 'Missing WHMCS credentials. Provide -Identifier/-Secret, set WHMCS_API_IDENTIFIER/WHMCS_API_SECRET, or set WHMCS_API_CREDENTIALS_JSON.'
    }

    $jsonTrim = $json.Trim()

    if ($jsonTrim.StartsWith('{')) {
        $obj = $jsonTrim | ConvertFrom-Json -ErrorAction Stop
        $jid = $obj.identifier
        $jsec = $obj.secret
        if ([string]::IsNullOrWhiteSpace($jid) -or [string]::IsNullOrWhiteSpace($jsec)) {
            throw 'WHMCS_API_CREDENTIALS_JSON must contain fields "identifier" and "secret".'
        }
        return @{ Identifier = $jid; Secret = $jsec }
    }

    if ($jsonTrim -match '^([^:]+):(.+)$') {
        return @{ Identifier = $Matches[1]; Secret = $Matches[2] }
    }

    throw 'WHMCS_API_CREDENTIALS_JSON must be JSON (identifier/secret) or in the format "identifier:secret".'
}

function Resolve-WhmcsApiUrl {
    param([string]$ApiUrlParam)

    if ($ApiUrlParam) { return $ApiUrlParam }
    if ($env:WHMCS_API_URL) { return $env:WHMCS_API_URL }
    return 'https://freeforcharity.org/hub/includes/api.php'
}

function Resolve-WhmcsAccessKey {
    param([string]$AccessKeyParam)

    if ($AccessKeyParam) { return $AccessKeyParam }
    if ($env:WHMCS_API_ACCESS_KEY) { return $env:WHMCS_API_ACCESS_KEY }

    return $null
}

function Invoke-WhmcsApi {
    param(
        [Parameter(Mandatory = $true)]
        [string]$ApiUrl,

        [Parameter(Mandatory = $true)]
        [hashtable]$Body
    )

    # SECURITY (#1758): the WHMCS credential is attached to this request - the
    # identifier/secret as POST body fields and, where WHMCS is reached through the
    # APIM gateway, the subscription key as a header - so only allow it to be sent to
    # known WHMCS hosts. The URL comes from a script parameter fed by
    # $env:WHMCS_API_URL, and some workflows map that straight from a
    # workflow_dispatch input, so it must never redirect the credential to an
    # arbitrary host; the scheme is pinned too, so it is never sent in cleartext.
    # Same block scripts/whmcs-api-common.ps1 and whmcs-products-export.ps1 carry.
    $allowedHosts = @('apim-ffc-gateway-prod.azure-api.net', 'freeforcharity.org')
    $parsedUri = $null
    if (-not [Uri]::TryCreate($ApiUrl, [UriKind]::Absolute, [ref]$parsedUri) -or $parsedUri.Scheme -ne 'https' -or $allowedHosts -notcontains $parsedUri.Host) {
        throw "Refusing to send WHMCS credentials to '$ApiUrl': host is not in the allowlist ($($allowedHosts -join ', '))."
    }

    $headers = @{
        'Accept'     = 'application/json'
        'User-Agent' = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    }
    # When WHMCS is reached via APIM (apim-ffc-gateway-prod), its 'whmcs' API requires this key.
    if (-not [string]::IsNullOrWhiteSpace($env:WHMCS_APIM_SUBSCRIPTION_KEY)) {
        $headers['Ocp-Apim-Subscription-Key'] = $env:WHMCS_APIM_SUBSCRIPTION_KEY
    }

    $resp = Invoke-RestMethod -Method Post -Uri $ApiUrl -Headers $headers -Body $Body -ContentType 'application/x-www-form-urlencoded' -ErrorAction Stop

    if ($resp -is [string]) {
        $raw = $resp
        try {
            $resp = $raw | ConvertFrom-Json -ErrorAction Stop
        }
        catch {
            $snippet = if ($raw.Length -gt 400) { $raw.Substring(0, 400) + '...' } else { $raw }
            throw "WHMCS API returned a non-JSON response: $snippet"
        }
    }

    if (-not $resp) {
        throw 'WHMCS API returned an empty response.'
    }

    if ($resp.result -ne 'success') {
        $msg = $null
        if ($resp.message) { $msg = $resp.message }
        elseif ($resp.errormessage) { $msg = $resp.errormessage }
        elseif ($resp.error) { $msg = $resp.error }
        if ([string]::IsNullOrWhiteSpace($msg)) {
            # SECURITY (#1756): report the response's FIELD NAMES, never its body. This
            # message is thrown and reaches a PUBLIC Actions log, and a WHMCS response
            # carries client names, domains, contacts and billing figures. Field names
            # are schema; field values are data. Mirrors the inline form #1755 applied
            # to scripts/whmcs-domain-export.ps1 for the same reason (#1753).
            $keys = @()
            try { $keys = @($resp.PSObject.Properties | Select-Object -ExpandProperty Name) } catch {}
            $keysText = if ($keys.Count -gt 0) { ($keys | Sort-Object) -join ', ' } else { '(no properties)' }
            $msg = "Unknown WHMCS API error. Response keys: $keysText"
        }
        throw "WHMCS API error: $msg"
    }

    return $resp
}

function Normalize-DomainName {
    param([Parameter(Mandatory = $true)][string]$Value)

    $d = $Value.Trim().ToLowerInvariant()
    if ($d.StartsWith('http://') -or $d.StartsWith('https://')) {
        try {
            $u = [uri]$d
            $d = $u.Host
        }
        catch {
            # If it's not a parseable URL, leave it.
        }
    }

    # Remove any leading wildcard/subdomain formatting the user might pass.
    $d = $d.Trim('.')
    return $d
}

function Find-WhmcsDomain {
    param(
        [Parameter(Mandatory = $true)][string]$ApiUrl,
        [Parameter(Mandatory = $true)][hashtable]$AuthBody,
        [Parameter(Mandatory = $true)][string]$DomainName,
        [Parameter(Mandatory = $true)][int]$PageSize
    )

    # WHMCS can hold several records of one domain, such as a cancelled order beside the live one.
    # Only a record with a registrar can change the registry (qtbb.org, 2026-12-26: "Registrar
    # Function Not Supported"), so read them all and take the live one that has it.
    $found = @()
    $start = 0
    while ($true) {
        $body = @{}
        foreach ($k in $AuthBody.Keys) { $body[$k] = $AuthBody[$k] }

        $body.action = 'GetClientsDomains'
        $body.responsetype = 'json'
        $body.limitstart = $start
        $body.limitnum = $PageSize

        $r = Invoke-WhmcsApi -ApiUrl $ApiUrl -Body $body

        $domains = @()
        if ($r.domains) {
            if ($r.domains.domain) { $domains = @($r.domains.domain) }
            elseif ($r.domains -is [System.Array]) { $domains = @($r.domains) }
        }
        else {
            # Fall back to the flat format used by some WHMCS installs.
            $rx = '^domains\[domain\]\[(\d+)\]\[([^\]]+)\]$'
            $byIndex = @{}

            foreach ($prop in $r.PSObject.Properties) {
                $m = [regex]::Match($prop.Name, $rx)
                if (-not $m.Success) { continue }

                $idx = [int]$m.Groups[1].Value
                $field = $m.Groups[2].Value

                if (-not $byIndex.ContainsKey($idx)) { $byIndex[$idx] = @{} }
                $byIndex[$idx][$field] = $prop.Value
            }

            foreach ($idx in ($byIndex.Keys | Sort-Object)) {
                $domains += [PSCustomObject]$byIndex[$idx]
            }
        }

        foreach ($d in $domains) {
            $name = $null
            try { $name = [string]$d.domainname } catch {}
            if ([string]::IsNullOrWhiteSpace($name)) {
                try { $name = [string]$d.domain } catch {}
            }
            if ([string]::IsNullOrWhiteSpace($name)) { continue }

            if ((Normalize-DomainName -Value $name) -eq $DomainName) { $found += $d }
        }

        $returned = $domains.Count
        if ($returned -le 0) { break }

        $start += $returned
        $total = 0
        if ($r.totalresults) { [void][int]::TryParse($r.totalresults.ToString(), [ref]$total) }
        if ($total -gt 0 -and $start -ge $total) { break }
    }

    return $found | Sort-Object -Stable -Property @(
        @{ Expression = { -not [string]$_.registrar } },
        @{ Expression = { [string]$_.status -ne 'Active' } }
    ) | Select-Object -First 1
}

function ConvertTo-NameServerList {
    # Normalises ns1..ns5 from any object (WHMCS record or DomainGetNameservers
    # response) into a 5-slot lowercase array, '' for an empty slot.
    param([Parameter()][object]$Source)

    return @(1..5 | ForEach-Object {
            $p = "ns$_"
            $v = ''
            if ($null -ne $Source -and $Source.PSObject.Properties[$p]) { $v = [string]$Source.$p }
            $v.Trim().TrimEnd('.').ToLowerInvariant()
        })
}

function Get-NameServerDiffCount {
    param(
        [Parameter(Mandatory = $true)][AllowEmptyString()][string[]]$Wanted,
        [Parameter(Mandatory = $true)][AllowEmptyString()][string[]]$Current,
        [Parameter()][switch]$Exact
    )

    $n = 0
    for ($i = 0; $i -lt 5; $i++) {
        $w = if ($Wanted[$i]) { $Wanted[$i] } else { '' }
        if (($w -or $Exact) -and $w -ne $Current[$i]) { $n++ }
    }
    return $n
}

function Get-RegistrarNameServers {
    # DomainGetNameservers asks the domain's REGISTRAR module (eNom etc.) what the
    # registrar itself holds - the only WHMCS call that reflects the registry side.
    param(
        [Parameter(Mandatory = $true)][string]$ApiUrl,
        [Parameter(Mandatory = $true)][hashtable]$AuthBody,
        [Parameter(Mandatory = $true)][string]$DomainId
    )

    $body = @{}
    foreach ($k in $AuthBody.Keys) { $body[$k] = $AuthBody[$k] }
    $body.action = 'DomainGetNameservers'
    $body.responsetype = 'json'
    $body.domainid = $DomainId
    $r = Invoke-WhmcsApi -ApiUrl $ApiUrl -Body $body
    return , (ConvertTo-NameServerList -Source $r)
}

function Get-RdapNameServers {
    # Public registry view. Nameservers are public DNS data, so printing them is safe.
    # Returns $null when RDAP cannot be read (never fatal on its own).
    param([Parameter(Mandatory = $true)][string]$DomainName)

    $tld = ($DomainName -split '\.')[-1]
    $url = switch ($tld) {
        'com' { "https://rdap.verisign.com/com/v1/domain/$DomainName" }
        'net' { "https://rdap.verisign.com/net/v1/domain/$DomainName" }
        default { "https://rdap.org/domain/$DomainName" }
    }
    try {
        $r = Invoke-RestMethod -Method Get -Uri $url -Headers @{ Accept = 'application/rdap+json' } -TimeoutSec 20 -ErrorAction Stop
        return , @($r.nameservers | ForEach-Object { ([string]$_.ldhName).TrimEnd('.').ToLowerInvariant() } | Where-Object { $_ })
    }
    catch {
        return $null
    }
}

try {
    $domainName = Normalize-DomainName -Value $Domain
    if ([string]::IsNullOrWhiteSpace($domainName)) {
        throw 'Domain is required.'
    }

    $api = Resolve-WhmcsApiUrl -ApiUrlParam $ApiUrl
    $creds = Resolve-WhmcsCredentials -IdentifierParam $Identifier -SecretParam $Secret -CredentialsJsonParam $CredentialsJson
    $accessKey = Resolve-WhmcsAccessKey -AccessKeyParam $AccessKey

    $auth = @{
        identifier = $creds.Identifier
        secret     = $creds.Secret
    }
    if (-not [string]::IsNullOrWhiteSpace($accessKey)) {
        $auth.accesskey = $accessKey
    }

    $existing = Find-WhmcsDomain -ApiUrl $api -AuthBody $auth -DomainName $domainName -PageSize $PageSize
    if (-not $existing) {
        throw "Domain '$domainName' not found in WHMCS (GetClientsDomains)."
    }

    $domainId = $null
    try { $domainId = [string]$existing.id } catch {}
    if ([string]::IsNullOrWhiteSpace($domainId)) {
        try { $domainId = [string]$existing.domainid } catch {}
    }
    if ([string]::IsNullOrWhiteSpace($domainId)) {
        # SECURITY (#1756): field names, not the record. A WHMCS domain record carries
        # the client's domain, registrar, nameservers and expiry, and this message is
        # thrown into a PUBLIC Actions log. Note this serialization was UNCAPPED - it
        # had no 800-character bound, so #1756's grep for 'Substring(0, 800)' did not
        # enumerate it; the behavioural test in
        # scripts/tests/whmcs-selfcontained-response-disclosure.Tests.ps1 is what found it.
        $keys = @()
        try { $keys = @($existing.PSObject.Properties | Select-Object -ExpandProperty Name) } catch {}
        $keysText = if ($keys.Count -gt 0) { ($keys | Sort-Object) -join ', ' } else { '(no properties)' }
        throw "WHMCS domain record did not include an id/domainid field. Record keys: $keysText"
    }

    $ns1 = if ($NameServer1) { $NameServer1.Trim().ToLowerInvariant() } else { $env:WHMCS_NAMESERVER_1 }
    $ns2 = if ($NameServer2) { $NameServer2.Trim().ToLowerInvariant() } else { $env:WHMCS_NAMESERVER_2 }
    $ns3 = if ($NameServer3) { $NameServer3.Trim().ToLowerInvariant() } elseif ($Exact) { '' } else { $env:WHMCS_NAMESERVER_3 }
    $ns4 = if ($NameServer4) { $NameServer4.Trim().ToLowerInvariant() } elseif ($Exact) { '' } else { $env:WHMCS_NAMESERVER_4 }
    $ns5 = if ($NameServer5) { $NameServer5.Trim().ToLowerInvariant() } elseif ($Exact) { '' } else { $env:WHMCS_NAMESERVER_5 }

    if ([string]::IsNullOrWhiteSpace($ns1) -or [string]::IsNullOrWhiteSpace($ns2)) {
        throw 'NameServer1 and NameServer2 are required. Provide -NameServer1/-NameServer2 or set WHMCS_NAMESERVER_1/WHMCS_NAMESERVER_2.'
    }

    # Report what is there NOW, not just what we intend to write. The record was
    # already fetched above and its current nameservers were being discarded, so
    # neither the dry-run nor the live run showed what the change replaced -
    # which is the one thing you need to undo a wrong repoint.
    $wanted = @($ns1, $ns2, $ns3, $ns4, $ns5) | ForEach-Object { if ($_) { ([string]$_).Trim().TrimEnd('.').ToLowerInvariant() } else { '' } }
    $current = ConvertTo-NameServerList -Source $existing
    $blank = if ($Exact) { '(empty)' } else { '(unchanged)' }
    Write-Host 'WHMCS record:'
    for ($i = 0; $i -lt 5; $i++) {
        $w = $wanted[$i]
        if ($w -or $current[$i]) {
            Write-Host "- ns$($i + 1): $(if ($current[$i]) { $current[$i] } else { '(unset)' }) -> $(if ($w) { $w } else { $blank })"
        }
    }
    $dbChanges = Get-NameServerDiffCount -Wanted $wanted -Current $current -Exact:$Exact

    # The registrar is a separate system. WHMCS's record can already say the right
    # thing while the registrar (and so the registry) still holds the old set, which
    # is exactly what a WHMCS-record-only run leaves behind. Ask the registrar.
    $regChanges = 0
    $regCurrent = $null
    if (-not $WhmcsRecordOnly) {
        $regCurrent = Get-RegistrarNameServers -ApiUrl $api -AuthBody $auth -DomainId $domainId
        Write-Host 'Registrar (DomainGetNameservers):'
        for ($i = 0; $i -lt 5; $i++) {
            $w = $wanted[$i]
            if ($w -or $regCurrent[$i]) {
                Write-Host "- ns$($i + 1): $(if ($regCurrent[$i]) { $regCurrent[$i] } else { '(unset)' }) -> $(if ($w) { $w } else { $blank })"
            }
        }
        $regChanges = Get-NameServerDiffCount -Wanted $wanted -Current $regCurrent -Exact:$Exact
    }

    # No-op guard: a repoint that changes nothing should say so rather than
    # spending a write and reporting success as though something moved.
    if ($dbChanges -eq 0 -and $regChanges -eq 0) {
        $where = if ($WhmcsRecordOnly) { 'WHMCS record' } else { 'WHMCS record and registrar' }
        Write-Host "Nameservers for '$domainName' (domainId=$domainId) already match in the $where; nothing to do." -ForegroundColor Green
        exit 0
    }

    if ($DryRun) {
        Write-Host "[DRY-RUN] Would update '$domainName' (domainId=$domainId): $dbChanges WHMCS-record change(s), $regChanges registrar change(s)." -ForegroundColor Yellow
        exit 0
    }

    if ($dbChanges -gt 0) {
        $bodyUpdate = @{}
        foreach ($k in $auth.Keys) { $bodyUpdate[$k] = $auth[$k] }
        $bodyUpdate.action = 'UpdateClientDomain'
        $bodyUpdate.responsetype = 'json'
        $bodyUpdate.domainid = $domainId
        $bodyUpdate.ns1 = $ns1
        $bodyUpdate.ns2 = $ns2
        if ($ns3 -or $Exact) { $bodyUpdate.ns3 = [string]$ns3 }
        if ($ns4 -or $Exact) { $bodyUpdate.ns4 = [string]$ns4 }
        if ($ns5 -or $Exact) { $bodyUpdate.ns5 = [string]$ns5 }

        [void](Invoke-WhmcsApi -ApiUrl $api -Body $bodyUpdate)
        Write-Host "Updated the WHMCS record for '$domainName' (domainId=$domainId)." -ForegroundColor Green
    }

    if ($WhmcsRecordOnly) {
        Write-Host "::warning::-WhmcsRecordOnly: the registrar was NOT asked to change anything; the public registry still serves whatever the registrar holds."
        Write-Host "- ns1: $ns1"
        Write-Host "- ns2: $ns2"
        exit 0
    }

    if ($regChanges -gt 0) {
        # DomainUpdateNameservers is the call that makes the registrar module push
        # the set to the registry. UpdateClientDomain alone never does.
        $bodyReg = @{}
        foreach ($k in $auth.Keys) { $bodyReg[$k] = $auth[$k] }
        $bodyReg.action = 'DomainUpdateNameservers'
        $bodyReg.responsetype = 'json'
        $bodyReg.domainid = $domainId
        $bodyReg.ns1 = $ns1
        $bodyReg.ns2 = $ns2
        if ($ns3 -or $Exact) { $bodyReg.ns3 = [string]$ns3 }
        if ($ns4 -or $Exact) { $bodyReg.ns4 = [string]$ns4 }
        if ($ns5 -or $Exact) { $bodyReg.ns5 = [string]$ns5 }

        [void](Invoke-WhmcsApi -ApiUrl $api -Body $bodyReg)
        Write-Host "Registrar accepted DomainUpdateNameservers for '$domainName' (domainId=$domainId)." -ForegroundColor Green
    }

    # Read back from the registrar. A write is only proven by re-reading the state
    # it should have changed.
    $after = Get-RegistrarNameServers -ApiUrl $api -AuthBody $auth -DomainId $domainId
    $left = Get-NameServerDiffCount -Wanted $wanted -Current $after -Exact:$Exact
    if ($left -gt 0) {
        throw "Registrar readback does not match after DomainUpdateNameservers for '$domainName': registrar holds [$((@($after) | Where-Object { $_ }) -join ', ')], wanted [$((@($wanted) | Where-Object { $_ }) -join ', ')]."
    }
    Write-Host "Registrar readback matches: $((@($after) | Where-Object { $_ }) -join ', ')" -ForegroundColor Green

    # Registry (RDAP). The registrar usually forwards within seconds, but a lag is
    # possible, so a mismatch warns unless -RequireRegistryMatch is set.
    $rdap = Get-RdapNameServers -DomainName $domainName
    $wantedSet = @($wanted | Where-Object { $_ } | Sort-Object)
    if ($null -eq $rdap) {
        Write-Host "::warning::Could not read RDAP for '$domainName'; registry state unverified."
    }
    else {
        $rdapSet = @($rdap | Sort-Object)
        if (($rdapSet -join ',') -eq ($wantedSet -join ',')) {
            Write-Host "Registry (RDAP) lists: $($rdapSet -join ', ')" -ForegroundColor Green
        }
        else {
            $msg = "Registry (RDAP) still lists [$($rdapSet -join ', ')] for '$domainName', wanted [$($wantedSet -join ', ')]. The registrar accepted the change; the registry may lag."
            if ($RequireRegistryMatch) { throw $msg }
            Write-Host "::warning::$msg"
        }
    }

    Write-Host "- ns1: $ns1"
    Write-Host "- ns2: $ns2"
    exit 0
}
catch {
    Write-Error $_
    exit 1
}
