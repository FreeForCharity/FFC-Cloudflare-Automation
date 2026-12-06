<#
.SYNOPSIS
    Shared FraudLabs Pro helpers (key resolution + request execution + false-positive decision).

.DESCRIPTION
    Dot-source from a script: . (Join-Path $PSScriptRoot 'fraudlabspro-api-common.ps1')

    FraudLabs Pro (fraudlabspro.com) is the fraud-screening module configured in WHMCS. Its
    read-only REST API at https://api.fraudlabspro.com returns the stored screening verdict for an
    order. Workflow 228 uses it to tell a genuine fraud order from a false positive on a $0 charity
    onboarding order (see issue #813). Mirrors the conventions of candid-api-common.ps1:
      - key from an explicit parameter or the FRAUDLABSPRO_API_KEY env var (exported by the
        fraudlabspro-keys-from-kv composite action)
      - host allowlist so the key can never be redirected to an arbitrary host
      - retry with exponential backoff on transient conditions (429/5xx/timeouts), classified
        and logged through the shared Get-ApiTransientLabel so the retry reason that reaches a
        public Actions log is a fixed label and never the exception text (#1766)

    The decision logic (Get-FraudReviewRecommendation) is a pure function with a unit test at
    tests/workflow-logic/test_228_fraud_review.py — it never touches the network.
#>

. (Join-Path $PSScriptRoot 'api-transient-label.ps1')

function Resolve-FraudLabsProApiKey {
    <#
    .SYNOPSIS
        Returns the FraudLabs Pro API key from the -KeyParam or the FRAUDLABSPRO_API_KEY env var.
    #>
    param(
        [string]$KeyParam
    )

    if (-not [string]::IsNullOrWhiteSpace($KeyParam)) { return $KeyParam }

    $key = [Environment]::GetEnvironmentVariable('FRAUDLABSPRO_API_KEY')
    if (-not [string]::IsNullOrWhiteSpace($key)) { return $key }

    throw "Missing FraudLabs Pro API key. Provide -ApiKey or set FRAUDLABSPRO_API_KEY (in Actions, use the fraudlabspro-keys-from-kv composite action)."
}

function Invoke-FraudLabsProApi {
    <#
    .SYNOPSIS
        GETs the stored screening result for one order from the FraudLabs Pro API (read-only).

    .DESCRIPTION
        Calls GET https://api.fraudlabspro.com/v2/order/result?key=<key>&id=<OrderId>&format=json and
        returns the parsed JSON. The key travels in the query string (FraudLabs Pro's scheme), so it
        is attached only to the allowlisted host and never written to a log — the redacted URL is
        logged instead.
    #>
    param(
        [Parameter(Mandatory = $true)]
        [string]$OrderId,

        [Parameter(Mandatory = $true)]
        [string]$ApiKey,

        [string]$BaseUri = 'https://api.fraudlabspro.com/v2/order/result'
    )

    # SECURITY: the FraudLabs Pro key is attached to this request, so only allow it to be sent to
    # the official FraudLabs Pro API host. A script/workflow input must never redirect the key to an
    # arbitrary host.
    $allowedHosts = @('api.fraudlabspro.com')
    $parsedBase = $null
    if (-not [Uri]::TryCreate($BaseUri, [UriKind]::Absolute, [ref]$parsedBase) -or $parsedBase.Scheme -ne 'https' -or $allowedHosts -notcontains $parsedBase.Host) {
        throw "Refusing to send the FraudLabs Pro API key to '$BaseUri': host is not in the allowlist ($($allowedHosts -join ', '))."
    }

    $query = 'key={0}&id={1}&format=json' -f [Uri]::EscapeDataString($ApiKey), [Uri]::EscapeDataString($OrderId)
    $uri = "$BaseUri`?$query"
    $redacted = "$BaseUri`?key=***&id=$([Uri]::EscapeDataString($OrderId))&format=json"

    $headers = @{ 'Accept' = 'application/json' }

    # Retry transient conditions (rate limiting, gateway errors, timeouts) with exponential backoff;
    # genuine auth/permission errors (401/403) and not-found (404) fail fast.
    #
    # SECURITY (#1766): both the decision and the two sinks below go through
    # Get-ApiTransientLabel. The signature here used to end in \b(429|502|503|504)\b,
    # which fires on a bare status number anywhere in prose - 'Order 502 declined by
    # rule set' was retried five times - and each attempt printed
    # $_.Exception.Message to a world-readable Actions log. This helper screens
    # orders and IP addresses (#1445), so its exception text is the most sensitive of
    # the three retry loops in this directory.
    $maxAttempts = 5
    $parsedMax = 0
    if ([int]::TryParse($env:FRAUDLABSPRO_API_MAX_ATTEMPTS, [ref]$parsedMax) -and $parsedMax -ge 1) {
        $maxAttempts = $parsedMax
    }
    $attempt = 0
    while ($true) {
        $attempt++
        try {
            Write-Verbose "GET $redacted (attempt $attempt/$maxAttempts)"
            return Invoke-RestMethod -Method Get -Uri $uri -Headers $headers -ErrorAction Stop
        }
        catch {
            $status = $null
            if ($_.Exception.PSObject.Properties['Response'] -and $_.Exception.Response) {
                try { $status = [int]$_.Exception.Response.StatusCode } catch { $status = $null }
            }
            # $status stays in both messages: it is an integer off the response
            # object, not text from it. The label replaces the message.
            $transientLabel = Get-ApiTransientLabel -Text "$($_.Exception.Message)" -Status $status
            if (-not $transientLabel -or $attempt -ge $maxAttempts) {
                # This throw BUILDS a message rather than re-throwing, so that the
                # redacted URL is what names the request. Interpolating the exception
                # text into it defeated the point twice over: it is the disclosure
                # #1766 is about, and the redaction only covers the URL this function
                # composed, never a URL the exception quoted back.
                $reason = if ($transientLabel) { $transientLabel } else { 'permanent error' }
                throw "FraudLabs Pro request to $redacted failed (status: $status): $reason"
            }
            $delay = [math]::Min(60, [math]::Pow(2, $attempt))
            Write-Warning "FraudLabs Pro transient failure (attempt $attempt/$maxAttempts, status: $status): $transientLabel. Retrying in ${delay}s..."
            Start-Sleep -Seconds $delay
        }
    }
}

function Get-FraudReviewRecommendation {
    <#
    .SYNOPSIS
        Pure decision function: given a WHMCS order's status + FraudLabs Pro verdict, recommend an
        action. No network, no side effects — unit-tested in tests/workflow-logic/test_228_fraud_review.py.

    .DESCRIPTION
        FFC onboards known, vetted 501(c)(3)/pre-501(c)(3) charities, so a high FraudLabs score on a
        $0 onboarding order is almost always a false positive (free-email + residential IP + new
        domain), not real fraud. This function encodes that policy conservatively — it only ever
        RECOMMENDS; the actual clear is a separate, gated action via workflow 211.

        Returns a PSCustomObject with:
          Recommendation : one of 'clear-recommended', 'hold-for-human', 'review-manually', 'no-action'
          Reason         : a short human-readable justification

    .PARAMETER WhmcsStatus
        The WHMCS order status (e.g. 'Fraud', 'Pending', 'Active').

    .PARAMETER FraudLabsStatus
        The FraudLabs Pro verdict: 'APPROVE', 'REJECT', 'REVIEW', or '' when no verdict is stored.

    .PARAMETER Amount
        The order amount. $0 marks the free onboarding order that dominates FFC's queue.

    .PARAMETER AmountKnown
        Whether -Amount was actually parsed from the order (vs. defaulted). When the amount is
        missing or unparseable this is $false, and an APPROVE never yields 'clear-recommended' — the
        policy stays conservative and asks for a human when the data is incomplete.
    #>
    param(
        [Parameter(Mandatory = $true)]
        [string]$WhmcsStatus,

        [string]$FraudLabsStatus,

        [decimal]$Amount = 0,

        [bool]$AmountKnown = $true
    )

    $whmcs = ([string]$WhmcsStatus).Trim()
    $fraudlabs = ([string]$FraudLabsStatus).Trim().ToUpperInvariant()

    # Only orders WHMCS is actually holding in Fraud status are in scope for a clear recommendation.
    if ($whmcs -ne 'Fraud') {
        return [pscustomobject]@{
            Recommendation = 'no-action'
            Reason         = "WHMCS status is '$whmcs', not 'Fraud' — nothing to clear."
        }
    }

    switch ($fraudlabs) {
        'REJECT' {
            return [pscustomobject]@{
                Recommendation = 'hold-for-human'
                Reason         = 'FraudLabs Pro verdict is REJECT — do not auto-clear; a human must review.'
            }
        }
        'APPROVE' {
            if ($AmountKnown -and $Amount -eq [decimal]0) {
                return [pscustomobject]@{
                    Recommendation = 'clear-recommended'
                    Reason         = 'FraudLabs Pro APPROVE on a $0 onboarding order — likely false positive; recommend clearing via workflow 211.'
                }
            }
            $amountDesc = if ($AmountKnown) { 'order amount is ' + $Amount + ' (not a $0 onboarding order)' } else { 'order amount is missing or unparseable' }
            return [pscustomobject]@{
                Recommendation = 'review-manually'
                Reason         = "FraudLabs Pro APPROVE but $amountDesc — human review before clearing."
            }
        }
        'REVIEW' {
            return [pscustomobject]@{
                Recommendation = 'review-manually'
                Reason         = 'FraudLabs Pro verdict is REVIEW — human review before clearing.'
            }
        }
        default {
            return [pscustomobject]@{
                Recommendation = 'review-manually'
                Reason         = 'No FraudLabs Pro verdict available for this order — human review before clearing.'
            }
        }
    }
}

# FraudLabs' fixed IP usage-type vocabulary (a value may join several with '/').
$script:FraudLabsUsageTerms = @(
    'Commercial'
    'Organization'
    'Government'
    'Military'
    'University/College/School'
    'Library'
    'Content Delivery Network'
    'Fixed Line ISP'
    'Mobile ISP'
    'Data Center/Web Hosting/Transit'
    'Search Engine Spider'
    'Residential'
    'Reserved'
)

function Get-FraudLabsSignal {
    <#
    .SYNOPSIS
        Pure function: pulls the reasons FraudLabs Pro flagged an order out of a v2/order/result
        response, so a review shows WHY an order is held and not only the verdict (Clarke,
        2026-12-05). No network, no side effects.

    .DESCRIPTION
        Reads only coarse, non-identifying signals - never the IP address, the email address, the
        ISP name, a location finer than the country, or any billing detail - because the review CSV
        and step summary land in a public repository's Actions output:

          Rules         : fraudlabspro_rules (the rules that fired), joined with '; '. FraudLabs only
                          returns this on the Mini plan and up; blank when absent.
          IpCountry     : ip_geolocation.country_code
          IpUsageType   : ip_geolocation.usage_type (e.g. 'Mobile ISP', 'Content Delivery Network')
          IpProxy       : ip_geolocation.is_proxy            -> 'yes' / 'no' / ''
          IpProxyType   : ip_geolocation.proxy_type when present (the dashboard shows it, e.g. RES
                          residential, CPN consumer privacy network; the API docs do not list it,
                          so it is read only if the response carries it)
          IpBlacklisted : ip_geolocation.is_in_blacklist     -> 'yes' / 'no' / ''
          CountryMatch  : billing_address.is_ip_country_match -> 'yes' / 'no' / ''
          FreeEmail     : email_address.is_free               -> 'yes' / 'no' / ''
          EmailBlacklisted : email_address.is_in_blacklist    -> 'yes' / 'no' / ''
          Summary       : one short line naming every signal that counts against the order

        Each field is read from its v2 (nested) name first, then its v1 (flat) name.
        Every missing field reads as blank, so a schema change degrades to an empty column rather
        than an error.
    #>
    param($Response)

    function Get-Nested {
        param($Object, [string]$Group, [string]$Name)
        if ($null -eq $Object) { return $null }
        $g = $Object
        if ($Group) {
            if (-not $Object.PSObject.Properties[$Group]) { return $null }
            $g = $Object.$Group
            if ($null -eq $g) { return $null }
        }
        if (-not $g.PSObject.Properties[$Name]) { return $null }
        return $g.$Name
    }

    # The v2 docs nest these fields; a stored result from a v1 screening (the WHMCS module
    # submits through v1) comes back flat under v1 names - the same names WHMCS shows on the
    # order page (ip_country, is_proxy_ip_address, ...). Try v2 first, then v1.
    function Get-Field {
        param($Object, [string]$Group, [string]$Name, [string]$FlatName)
        $v = Get-Nested $Object $Group $Name
        if ($null -eq $v -or "$v" -eq '') { $v = Get-Nested $Object '' $FlatName }
        return $v
    }

    function ConvertTo-Flag {
        param($Value)
        if ($null -eq $Value) { return '' }
        $s = ([string]$Value).Trim().ToLowerInvariant()
        if ($s -in @('true', 'y', 'yes', '1')) { return 'yes' }
        if ($s -in @('false', 'n', 'no', '0')) { return 'no' }
        return ''
    }

    # Keep a value safe for one Markdown table cell and one CSV field.
    function ConvertTo-Cell {
        param($Value, [int]$Max = 60)
        $s = (([string]$Value) -replace '[\r\n\t|`<>]', ' ' -replace '\s+', ' ').Trim()
        if ($s.Length -gt $Max) { $s = $s.Substring(0, $Max) }
        return $s
    }

    $rules = [System.Collections.Generic.List[string]]::new()
    $rawRules = Get-Nested $Response '' 'fraudlabspro_rules'
    foreach ($r in @($rawRules)) {
        if ($null -eq $r) { continue }
        $text = if ($r -is [string]) {
            $r
        }
        else {
            # Tolerate an object per rule, but read only a name-like property: joining every
            # string property would also pick up a matched value such as an IP or an email.
            $named = @('rule_name', 'name', 'rule', 'description') |
                Where-Object { $r.PSObject.Properties[$_] -and $r.$_ -is [string] -and $r.$_ } |
                Select-Object -First 1
            if ($named) { $r.$named } else { '' }
        }
        # FraudLabs sends an empty string when no rule fired (or the plan omits rules).
        if ([string]::IsNullOrWhiteSpace([string]$text)) { continue }
        # A rule text that carries an identifier (an email, or an IPv4/IPv6 address) is dropped
        # whole: the output is public, and a partial redaction is easy to get wrong.
        if ($text -match '@' -or $text -match '\b\d{1,3}(\.\d{1,3}){3}\b' -or $text -match '[0-9A-Fa-f]{0,4}:[0-9A-Fa-f]{0,4}:' -or $text -match '\d{4,}') {
            $text = '(rule text withheld: contains an identifier)'
        }
        elseif ($text -match '^(.*?(?:\b(?:NOT\s+)?(?:EQUALS|CONTAINS|STARTS\s+WITH|ENDS\s+WITH|MATCHES|LIKE|BETWEEN|IS|IN|GREATER\s+THAN|LESS\s+THAN|MORE\s+THAN)\b(?:\s+TO)?|\s*(?:!=|>=|<=|=|<|>)))\s*(.*)$') {
            # A rule names the value it compares against. Keep the operand only when it is one
            # of the non-identifying values FraudLabs rules use (a proxy class, a flag, a
            # country code, a score, a usage type); otherwise it may be a name, phone or street.
            $lhs = $Matches[1].Trim()
            $operand = $Matches[2].Trim()
            $safeWord = $operand -match '^(?i:anonymous proxy|proxy|vpn|tor|yes|no|true|false|free email|high risk country)$'
            $safeCode = ($operand -cmatch '^[A-Z]{2}$') -or ($operand -match '^\d{1,3}$')
            $safeOperand = $safeWord -or $safeCode -or ($operand -in $script:FraudLabsUsageTerms)
            if (-not $safeOperand) { $text = "$lhs (value withheld)" }
        }
        else {
            # No recognised '<field> <operator> <value>' shape: withhold rather than guess.
            $text = '(rule text withheld: unrecognised shape)'
        }
        $cell = ConvertTo-Cell $text
        if ($cell -and -not $rules.Contains($cell)) { $rules.Add($cell) }
        if ($rules.Count -ge 10) { break }
    }

    $country = ConvertTo-Cell (Get-Field $Response 'ip_geolocation' 'country_code' 'ip_country') 3
    # FraudLabs uses 'NA' / '-' for "not available"; an unknown location must not read as foreign.
    if ($country -notmatch '^[A-Za-z]{2}$' -or $country -eq 'NA') { $country = '' }
    $usage = ConvertTo-Cell (Get-Field $Response 'ip_geolocation' 'usage_type' 'ip_usage_type') 80
    # Usage type is a fixed FraudLabs vocabulary, possibly several joined by '/'. Anything else
    # is dropped rather than echoed, the same way country and proxy type are checked.
    $usageTerms = $script:FraudLabsUsageTerms
    $leftover = $usage
    foreach ($term in ($usageTerms | Sort-Object Length -Descending)) { $leftover = $leftover.Replace($term, '') }
    if ($usage -in @('NA', 'N/A', '-') -or ($leftover -replace '[/\s]', '')) { $usage = '' }
    $proxyType = ConvertTo-Cell (Get-Field $Response 'ip_geolocation' 'proxy_type' 'proxy_type') 8
    if ($proxyType -notmatch '^[A-Za-z]{2,8}$') { $proxyType = '' }

    $signal = [pscustomobject]@{
        Rules            = ($rules -join '; ')
        IpCountry        = $country.ToUpperInvariant()
        IpUsageType      = $usage
        IpProxy          = ConvertTo-Flag (Get-Field $Response 'ip_geolocation' 'is_proxy' 'is_proxy_ip_address')
        IpProxyType      = $proxyType.ToUpperInvariant()
        IpBlacklisted    = ConvertTo-Flag (Get-Field $Response 'ip_geolocation' 'is_in_blacklist' 'is_ip_blacklist')
        CountryMatch     = ConvertTo-Flag (Get-Field $Response 'billing_address' 'is_ip_country_match' 'is_country_match')
        FreeEmail        = ConvertTo-Flag (Get-Field $Response 'email_address' 'is_free' 'is_free_email')
        EmailBlacklisted = ConvertTo-Flag (Get-Field $Response 'email_address' 'is_in_blacklist' 'is_email_blacklist')
        Summary          = ''
    }

    $parts = [System.Collections.Generic.List[string]]::new()
    # The rule that fired is the actual reason the order is held; the rest explain it.
    if ($signal.Rules) { $parts.Add("rules: $($signal.Rules)") }
    if ($signal.IpProxy -eq 'yes') {
        $what = @($signal.IpProxyType, $signal.IpUsageType | Where-Object { $_ }) -join ', '
        $parts.Add($(if ($what) { "proxy IP ($what)" } else { 'proxy IP' }))
    }
    if ($signal.IpCountry -and $signal.IpCountry -ne 'US') {
        $parts.Add("IP outside the US ($($signal.IpCountry))")
    }
    if ($signal.CountryMatch -eq 'no') { $parts.Add('IP country differs from address') }
    if ($signal.IpBlacklisted -eq 'yes') { $parts.Add('IP blacklisted') }
    if ($signal.EmailBlacklisted -eq 'yes') { $parts.Add('email blacklisted') }
    if ($signal.FreeEmail -eq 'yes') { $parts.Add('free email') }
    $signal.Summary = $parts -join '; '
    return $signal
}

function ConvertFrom-StoredFraudOutput {
    <#
    .SYNOPSIS
        Pure function: parses the screening result WHMCS stored on an order (GetOrders
        'fraudoutput') into an object Get-FraudLabsSignal can read. No network, no side effects.

    .DESCRIPTION
        The FraudLabs order/result API returns every detail group empty on FFC's plan (measured
        2026-12-05), but WHMCS keeps the full result the module received at order time - the same
        data its order page shows under "Fraud Check Results". That stored text is JSON, sometimes
        HTML-encoded, or 'key: value' / 'key = value' / 'key => value' lines. Returns
        [pscustomobject] or $null; never throws. Callers must pass the result only to
        Get-FraudLabsSignal, which keeps the coarse signals and drops identifiers.
    #>
    param($Raw)
    if ($null -eq $Raw) { return $null }
    $text = ([System.Net.WebUtility]::HtmlDecode([string]$Raw)).Trim()
    if (-not $text) { return $null }
    if ($text.StartsWith('{')) {
        try {
            $obj = $text | ConvertFrom-Json -ErrorAction Stop
            if ($obj -is [System.Management.Automation.PSCustomObject]) { return $obj }
        }
        catch {}
        return $null
    }
    $props = [ordered]@{}
    foreach ($line in ($text -split '(\r?\n|<br\s*/?>)')) {
        if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*(=>|:|=)\s*(.*?)\s*$') {
            if (-not $props.Contains($Matches[1])) { $props[$Matches[1]] = $Matches[3] }
        }
    }
    if ($props.Count -eq 0) { return $null }
    return [pscustomobject]$props
}

function Get-StoredFraudOutputShape {
    <#
    .SYNOPSIS
        Pure function: a value-free description of a stored fraudoutput ('empty', 'json', 'lines',
        or 'unparsed len N'), so a log can say what WHMCS returned without printing any of it.
    #>
    param($Raw)
    if ($null -eq $Raw -or -not ([string]$Raw).Trim()) { return 'empty' }
    $obj = ConvertFrom-StoredFraudOutput $Raw
    if ($null -eq $obj) { return "unparsed len $(([string]$Raw).Length)" }
    $kind = if (([System.Net.WebUtility]::HtmlDecode([string]$Raw)).Trim().StartsWith('{')) { 'json' } else { 'lines' }
    return "$kind with $(@($obj.PSObject.Properties).Count) field(s)"
}

function Get-StoredFraudSignalFromRow {
    <#
    .SYNOPSIS
        Pure function: the fallback signal for one review row, read from the fraud_* columns the
        orders export wrote from WHMCS's stored screening result. Returns $null when the API
        signal already carries anything or the row has no stored columns, so the API wins.
    #>
    param($Row, $ApiSignal)
    # The API wins only when it names a reason; a bare 'no' or 'US' is not one.
    if ($null -ne $ApiSignal) {
        foreach ($f in @('Summary', 'Rules')) {
            if ($ApiSignal.PSObject.Properties[$f] -and $ApiSignal.$f) { return $null }
        }
    }
    if ($null -eq $Row) { return $null }
    $map = [ordered]@{
        Summary     = 'fraud_flagged_because'
        Rules       = 'fraud_rules'
        IpCountry   = 'fraud_ip_country'
        IpUsageType = 'fraud_ip_usage_type'
        IpProxy     = 'fraud_ip_proxy'
        IpProxyType = 'fraud_ip_proxy_type'
        FreeEmail   = 'fraud_free_email'
    }
    $out = [ordered]@{}
    $any = $false
    foreach ($k in $map.Keys) {
        $v = if ($Row.PSObject.Properties[$map[$k]]) { [string]$Row.($map[$k]) } else { '' }
        if ($v) { $any = $true }
        $out[$k] = $v
    }
    if (-not $any) { return $null }
    return [pscustomobject]$out
}
