<#
.SYNOPSIS
    Rank PENDING charity onboarding applications by completeness/quality and
    (optionally) accept specific orders via the WHMCS API.

.DESCRIPTION
    Deterministic, re-runnable, API-only triage runner. There is NO web UI.

    Two independent groups are ranked separately:
      - pre-501(c)(3)  = WHMCS product pid 16
      - full 501(c)(3) = WHMCS product pid 33

    Data path (mirrors 225-whmcs-domain-order-url-verify.ps1):
      1. GetOrders status=Pending (paged) -> the set of orders awaiting a
         decision, keyed by orderid.
      2. GetClientsProducts pid=<16|33> (paged) -> the onboarding services with
         their captured custom-field VALUES; each service carries the orderid
         that links it back to a pending order. (Application answers live in
         product custom fields, NOT client-level fields; see repo CLAUDE.md
         "Where application answers live".)
      2b. GetClientsDetails clientid=<id> (memoized per client) -> the
         authoritative charity display name (companyname, falling back to the
         applicant's firstname+lastname). The custom fields rarely carry a usable
         org name, so without this every row read "(unknown org)".
      3. Score each application 0-100 against a documented rubric (see
         Get-ApplicationScore) and emit a ranked table per group.
      3b. VERIFY LEGITIMACY (unless -SkipEinVerify): parse the onboarding
         'legal status' answer and flag category mismatches (a full 501(c)(3)
         that filed the pre-501c3 track, or vice-versa); live-check each EIN
         against ProPublica Nonprofit Explorer (free, key-less) to confirm an
         IRS-determined 501(c)(3) subsection; and probe the GuideStar/Candid
         link. Miscategorized applications are SEGREGATED into their own table
         and can never be a group's top pick.

    RANKING KEY: the operator's definition of "best" is FFC's mission-weighted
    READINESS score (Get-FfcReadinessScore), NOT raw completeness. It mirrors the
    WHMCS-derivable subset of the authoritative ffcadmin readiness model
    (FreeForCharity/FFC-IN-ffcadmin.org src/lib/readiness/config.ts): mission-type
    headline (basic-needs +50 / veterans +30 / general 0), charity stage from the
    legal-status field (501c3 +20 / pre-501c3 +5 / other 0), a Candid-profile
    credit (+10 when a live/verified Candid profile AND an IRS-verified 501(c)(3)
    both exist), and (pid 33) board completeness. Each group is ordered by
    ffcReadinessScore first, then EIN verification + the 0-100 completeness score
    as tiebreakers. The readiness categories that live ONLY in the ffcadmin intake
    form (affiliation, revenue/990 tier, Form 1023, operations, etc.) are NOT
    derivable from WHMCS data and are excluded (never fabricated).

    MODES (-Mode):
      report  (DEFAULT)  Read-only. Never mutates. Emits a ranked markdown table
                         per group (readiness + mission columns) to
                         GITHUB_STEP_SUMMARY (when set) + stdout, writes a JSON
                         artifact, and prints the top-1 of each group.
      approve            Requires -OrderIds (comma list). Refuses without it. For
                         each listed id it prints a pre-accept summary, re-checks
                         the order is Pending and an onboarding order (pid 16/33),
                         then calls WHMCS AcceptOrder orderid=<id> sendemail=true
                         autosetup=true. $0 "No Payment Required" orders, so no
                         payment is collected. ONLY the explicitly listed ids are
                         accepted -- no accept-all, no accept-top-N.
      reconcile-report   Read-only. Plans a duplicate + miscategorized cleanup:
                         per client, a KEEP vs CANCEL table with reasons and which
                         email each cancel candidate would receive. No mutations.
      reconcile          Requires -OrderIds (the explicit CANCEL list). Refuses
                         without it. For each listed id: re-checks it is a Pending
                         onboarding order; EMAIL-FIRST composes + sends the re-file
                         / duplicate-cleanup email (template 123, {$prior_answers}
                         filled from that application's own answers) via WHMCS
                         SendEmail; only on a successful send does it CancelOrder
                         (soft Cancelled record, never DeleteOrder). ONLY the
                         explicitly listed ids are cancelled -- no cancel-all.

    SAFETY: report + reconcile-report are read-only; approve/reconcile act ONLY on
    explicitly-listed orderids; reconcile never cancels an order whose re-file
    email failed to send; secrets/credentials are never printed. Pure
    scoring/ranking/reconcile functions live above the dot-source guard and are
    unit-tested with mocked data (tests/whmcs-application-triage.Tests.ps1).
#>
[CmdletBinding()]
param(
    [Parameter()]
    [ValidateSet('report', 'approve', 'reconcile-report', 'reconcile')]
    [string]$Mode = 'report',

    # Explicit comma-separated WHMCS order ids. In approve mode = the accept list;
    # in reconcile mode = the CANCEL list. Required (and only honoured) in the
    # mutating modes (approve / reconcile). Empty in report / reconcile-report.
    [Parameter()]
    [string]$OrderIds = '',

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

    # The two onboarding product ids: 16 = pre-501(c)(3), 33 = full 501(c)(3).
    [Parameter()]
    [int]$PreProductId = 16,

    [Parameter()]
    [int]$FullProductId = 33,

    [Parameter()]
    [string]$OutputFile = 'artifacts/whmcs/whmcs_application_triage.json',

    # Base URL of the ProPublica Nonprofit Explorer organizations endpoint
    # (overridable so tests/self-hosts can point at a stub). The runner appends
    # '/<digits-ein>.json'.
    [Parameter()]
    [string]$EinApiBaseUrl = 'https://projects.propublica.org/nonprofits/api/v2/organizations',

    # Skip ALL live EIN/GuideStar verification (zero outbound calls). Tests and
    # air-gapped runs set this; the workflow leaves verification ON.
    [Parameter()]
    [switch]$SkipEinVerify,

    # approve-only: send the WHMCS acceptance email to the charity (default on --
    # the whole point is that the charity gets the corrected acceptance email).
    [Parameter()]
    [bool]$SendEmail = $true,

    # approve-only: run product auto-setup on acceptance (matches the repo's
    # order flows).
    [Parameter()]
    [bool]$AutoSetup = $true,

    [Parameter()]
    [ValidateRange(1, 250)]
    [int]$PageSize = 250,

    # approve-only: orders Clarke adjudicated himself (older application form).
    # Listed orders with completeness gaps are accepted as 'accepted-adjudicated'
    # and must get the onboarding_accepted_gaps ticket in the same pass.
    [Parameter()]
    [string]$AdjudicatedOrdersPath = 'config/charity-lane-adjudicated-orders.json'
)

$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot 'whmcs-api-common.ps1')

# --------------------------------------------------------------------------
# WHMCS JSON list normalization (same hardened pattern as 225 / 219).
# --------------------------------------------------------------------------

function Get-WhmcsListNode {
    param($Node, [Parameter(Mandatory = $true)][string]$ChildName)
    if ($null -eq $Node -or $Node -is [string]) { return @() }
    if ($Node -is [System.Array]) { return @($Node | Where-Object { $null -ne $_ }) }
    if ($Node.PSObject.Properties[$ChildName]) { return @($Node.$ChildName | Where-Object { $null -ne $_ }) }
    return @()
}

function Get-OrdersFromResponse {
    param([Parameter(Mandatory = $true)]$Response)
    return Get-WhmcsListNode -Node $Response.orders -ChildName 'order'
}

function Get-ProductsFromResponse {
    param([Parameter(Mandatory = $true)]$Response)
    return Get-WhmcsListNode -Node $Response.products -ChildName 'product'
}

function Get-CustomFieldNodes {
    # Returns @( @{ id; name; value } ) from a service node's customfields.
    param($Node)
    if (-not $Node) { return @() }
    $cf = $null
    if ($Node.PSObject.Properties['customfields']) { $cf = $Node.customfields }
    $entries = Get-WhmcsListNode -Node $cf -ChildName 'customfield'
    $out = @()
    foreach ($e in $entries) {
        if (-not $e) { continue }
        $id = if ($e.PSObject.Properties['id']) { [string]$e.id } else { $null }
        $name = if ($e.PSObject.Properties['name'] -and $e.name) { [string]$e.name }
        elseif ($e.PSObject.Properties['translated_name'] -and $e.translated_name) { [string]$e.translated_name }
        else { $null }
        $value = if ($e.PSObject.Properties['value']) { [string]$e.value } else { $null }
        if ([string]::IsNullOrWhiteSpace($name) -and [string]::IsNullOrWhiteSpace($id)) { continue }
        $out += [pscustomobject]@{ id = $id; name = $name; value = $value }
    }
    return $out
}

# --------------------------------------------------------------------------
# Field-value helpers (pure).
# --------------------------------------------------------------------------

function Get-HrefOrRaw {
    # WHMCS stores URL fields HTML-wrapped (<a href="URL">..</a>); unwrap the
    # href when present, else return the raw trimmed value.
    [OutputType([string])]
    param([string]$Value)
    if ([string]::IsNullOrWhiteSpace($Value)) { return '' }
    $m = [regex]::Match($Value, 'href=["'']([^"'']+)["'']', 'IgnoreCase')
    if ($m.Success) { return $m.Groups[1].Value.Trim() }
    return $Value.Trim()
}

function Get-FieldValue {
    # First populated custom-field value whose NAME matches $Pattern (regex).
    [OutputType([string])]
    param(
        [Parameter()]$Fields,
        [Parameter(Mandatory = $true)][string]$Pattern
    )
    foreach ($f in @($Fields)) {
        if (-not $f) { continue }
        $name = [string]$f.name
        if ($name -match $Pattern) {
            $v = [string]$f.value
            if (-not [string]::IsNullOrWhiteSpace($v)) { return $v.Trim() }
        }
    }
    return ''
}

function Get-FieldValues {
    # ALL populated values whose NAME matches $Pattern (regex).
    [OutputType([string[]])]
    param(
        [Parameter()]$Fields,
        [Parameter(Mandatory = $true)][string]$Pattern
    )
    $out = [System.Collections.Generic.List[string]]::new()
    foreach ($f in @($Fields)) {
        if (-not $f) { continue }
        if ([string]$f.name -match $Pattern) {
            $v = [string]$f.value
            if (-not [string]::IsNullOrWhiteSpace($v)) { $out.Add($v.Trim()) }
        }
    }
    return $out.ToArray()
}

function Test-TruthyTick {
    # A WHMCS tickbox / yes-no field is "ticked" when its value is an
    # affirmative token. Empty / "no" / "off" / "0" are not.
    [OutputType([bool])]
    param([string]$Value)
    if ([string]::IsNullOrWhiteSpace($Value)) { return $false }
    $v = $Value.Trim().ToLowerInvariant()
    return @('1', 'yes', 'y', 'on', 'true', 'checked', 'agree', 'agreed', 'i agree', 'accept', 'accepted') -contains $v
}

function Test-ValidEin {
    # US EIN: NN-NNNNNNN (a hyphen is conventional but tolerated absent).
    [OutputType([bool])]
    param([string]$Value)
    if ([string]::IsNullOrWhiteSpace($Value)) { return $false }
    return [bool]([regex]::IsMatch($Value, '\b\d{2}-?\d{7}\b'))
}

function Test-GuidestarUrl {
    # Well-formed Candid/GuideStar profile URL (host candid.org / guidestar.org).
    [OutputType([bool])]
    param([string]$Value)
    $candidate = Get-HrefOrRaw -Value $Value
    if ([string]::IsNullOrWhiteSpace($candidate)) { return $false }
    $u = $null
    if (-not [Uri]::TryCreate($candidate, [UriKind]::Absolute, [ref]$u)) { return $false }
    if (@('http', 'https') -notcontains $u.Scheme) { return $false }
    return [bool]([regex]::IsMatch($u.Host, '(^|\.)(candid\.org|guidestar\.org)$', 'IgnoreCase'))
}

function Test-FacebookPageUrl {
    # A PUBLIC facebook.com page URL (any facebook.com host except the Meta
    # Business Suite / Ads Manager back office). An admin, editor or dashboard
    # link is not a page anyone can open, so it is not a page URL here either:
    # business.facebook.com/..., /<page>/manage/, /professional_dashboard/,
    # /settings/, /edit/ (public-links rule, 2026-11-13; orders 875/876).
    [OutputType([bool])]
    param([string]$Value)
    $candidate = Get-HrefOrRaw -Value $Value
    if ([string]::IsNullOrWhiteSpace($candidate)) { return $false }
    $u = $null
    if (-not [Uri]::TryCreate($candidate, [UriKind]::Absolute, [ref]$u)) { return $false }
    if (@('http', 'https') -notcontains $u.Scheme) { return $false }
    if (-not [regex]::IsMatch($u.Host, '(^|\.)facebook\.com$', 'IgnoreCase')) { return $false }
    if ([regex]::IsMatch($u.Host, '(^|\.)(business|adsmanager)\.facebook\.com$', 'IgnoreCase')) { return $false }
    if ([regex]::IsMatch($u.AbsolutePath, '/(wp-)?admin(/|$)|/(professional_)?dashboard(/|$)|/edit(/|$)|/manage(/|$)|/settings(/|$)', 'IgnoreCase')) { return $false }
    # A bare facebook.com root with no page path is not a page.
    return ($u.AbsolutePath.Trim('/').Length -gt 0)
}

function Test-LinkedInOrgUrl {
    # A LinkedIn ORGANIZATION page: linkedin.com/company/... (a personal
    # /in/... profile is NOT an org page and is rejected).
    [OutputType([bool])]
    param([string]$Value)
    $candidate = Get-HrefOrRaw -Value $Value
    if ([string]::IsNullOrWhiteSpace($candidate)) { return $false }
    $u = $null
    if (-not [Uri]::TryCreate($candidate, [UriKind]::Absolute, [ref]$u)) { return $false }
    if (@('http', 'https') -notcontains $u.Scheme) { return $false }
    if (-not [regex]::IsMatch($u.Host, '(^|\.)linkedin\.com$', 'IgnoreCase')) { return $false }
    return [bool]([regex]::IsMatch($u.AbsolutePath, '^/(company|school|showcase)/', 'IgnoreCase'))
}

function Test-PlaceholderLinkedIn {
    # The founder's own profile (https://www.linkedin.com/in/clarkemoyer/) is a
    # PLACEHOLDER copied into board slots, not a real member. Any /in/ personal
    # profile in a board slot is treated as a placeholder / not-a-real-member.
    [OutputType([bool])]
    param([string]$Value)
    $candidate = Get-HrefOrRaw -Value $Value
    if ([string]::IsNullOrWhiteSpace($candidate)) { return $false }
    if ([regex]::IsMatch($candidate, 'linkedin\.com/in/clarkemoyer', 'IgnoreCase')) { return $true }
    if ([regex]::IsMatch($candidate, 'linkedin\.com/in/(your-?profile|placeholder|example|username|name-here)', 'IgnoreCase')) { return $true }
    return $false
}

function Test-UsTimezone {
    # A US time-zone answer (Eastern/Central/Mountain/Pacific/Alaska/Hawaii or a
    # US/... / America/... IANA zone, or a UTC-5..-10 offset).
    [OutputType([bool])]
    param([string]$Value)
    if ([string]::IsNullOrWhiteSpace($Value)) { return $false }
    $v = $Value.Trim()
    if ([regex]::IsMatch($v, 'eastern|central|mountain|pacific|alaska|hawaii|\bEST\b|\bEDT\b|\bCST\b|\bCDT\b|\bMST\b|\bMDT\b|\bPST\b|\bPDT\b', 'IgnoreCase')) { return $true }
    if ([regex]::IsMatch($v, '^(US|America)/', 'IgnoreCase')) { return $true }
    if ([regex]::IsMatch($v, 'UTC\s*-\s*(5|6|7|8|9|10)\b', 'IgnoreCase')) { return $true }
    return $false
}

function Test-PlaceholderValue {
    # Obvious placeholder / non-answers that should not count as "filled".
    [OutputType([bool])]
    param([string]$Value)
    if ([string]::IsNullOrWhiteSpace($Value)) { return $true }
    $v = $Value.Trim().ToLowerInvariant()
    if ($v.Length -le 1) { return $true }
    return @('n/a', 'na', 'none', 'tbd', 'todo', 'test', 'xxx', 'placeholder', '.', '-', '--', 'null', 'unknown') -contains $v
}

function Test-PersonNameCompany {
    # Detects a person's name sitting in the organization/charity name field.
    # Returns @{ IsPerson = <bool>; IsAllCaps = <bool> }. A real org name usually
    # carries an org keyword (Foundation, Inc, Society, Ministries, ...) or 4+
    # words; a 2-3 word Title-Case / ALLCAPS string with none of those reads as
    # a personal name.
    param([string]$Name)
    $res = [pscustomobject]@{ IsPerson = $false; IsAllCaps = $false }
    if ([string]::IsNullOrWhiteSpace($Name)) { return $res }
    $t = $Name.Trim()
    $orgKw = 'foundation|fund|inc\b|incorporated|llc|corp|company|society|ministr|church|association|assoc\b|institute|coalition|alliance|council|network|project|initiative|center|centre|charity|charities|nonprofit|non-profit|org\b|organization|organisation|group|services|community|club|league|team|academy|school|trust|guild|shelter|rescue|relief|outreach|mission|house|home|works|collective|partnership|federation'
    if ([regex]::IsMatch($t, $orgKw, 'IgnoreCase')) { return $res }
    $words = @($t -split '\s+' | Where-Object { $_ })
    if ($words.Count -lt 2 -or $words.Count -gt 3) { return $res }
    # ALLCAPS person-like (e.g. "JOHN SMITH").
    if ($t -cmatch '^[A-Z][A-Z.''\-]+(\s+[A-Z][A-Z.''\-]+){1,2}$') {
        $res.IsPerson = $true
        $res.IsAllCaps = $true
        return $res
    }
    # Title-Case person-like (e.g. "Jane A Doe").
    if ($t -cmatch '^[A-Z][a-z]+(\s+([A-Z]\.?|[A-Z][a-z]+)){1,2}$') {
        $res.IsPerson = $true
    }
    return $res
}

function Get-MissionQuality {
    # 0..1 substance score for a free-text mission statement. Rewards length +
    # word count; a short/blank/placeholder mission scores near 0.
    [OutputType([double])]
    param([string]$Value)
    if ([string]::IsNullOrWhiteSpace($Value)) { return 0.0 }
    if (Test-PlaceholderValue -Value $Value) { return 0.0 }
    $clean = ($Value -replace '\s+', ' ').Trim()
    $len = $clean.Length
    $wordCount = @($clean -split '\s+' | Where-Object { $_ }).Count
    # Full credit at ~200 chars AND >= 25 words; scales linearly below.
    $byLen = [math]::Min(1.0, $len / 200.0)
    $byWords = [math]::Min(1.0, $wordCount / 25.0)
    return [math]::Round([math]::Min($byLen, $byWords), 3)
}

# --------------------------------------------------------------------------
# Field-name matching vocabulary (regex against the custom-field NAME). Robust
# to exact label wording -- mirrors the name-regex approach used by workflow
# 219 and the ffcadmin whmcs-applications.mjs enumerator.
# --------------------------------------------------------------------------

$script:FieldPatterns = @{
    OrgName     = 'organi[sz]ation.*name|charity.*name|legal.*name|nonprofit.*name|name of (your )?(the )?(organi[sz]ation|charity|nonprofit)'
    # EIN field NAME match. Deliberately case-SENSITIVE for the bare 'EIN' acronym
    # (so 'EINNumber', 'Org EIN', 'Tax ID / EIN' all match) while the word-boundary
    # 'ein' alternative and the spelled-out phrases stay case-insensitive. The pre-
    # 501c3 product (pid 16) labels this 'What is your organization's EIN number?';
    # the full-501c3 product (pid 33) labels it differently, so resolution is by
    # NAME (see Resolve-EinFieldValue), never by a hard-coded field id. Matched with
    # [regex]::IsMatch (NOT PowerShell -match) so the case-sensitive 'EIN' branch is
    # honoured and everyday words containing 'ein' (e.g. 'Being...') do not match.
    Ein         = '(?i:\bein\b|employer\s*identification|tax[\s-]*id)|EIN'
    Guidestar   = 'guidestar|candid'
    Facebook    = 'facebook'
    LinkedIn    = 'linkedin'
    UsAttest    = 'attest|united states|based in the us|u\.s\.\s*(based|attestation)|501\(c\)'
    Tos         = 'terms of service|terms & conditions|terms and conditions|\btos\b|\bt&c\b|agree to the terms'
    Mission     = 'mission|about (your|the) (organi[sz]ation|charity)|purpose|what (does|do) (your|the)'
    Hosting     = 'hosting|current (web)?site|existing (web)?site|website url|do you (have|need)'
    Timezone    = 'time\s*zone'
    President   = 'president'
    Secretary   = 'secretary'
    Treasurer   = 'treasurer'
    Primary     = 'primary contact|main contact'
    Technical   = 'technical contact|tech contact'
    Phone       = 'phone|mobile|cell|tel\b'
    Email       = 'e-?mail'
    # 'What is the legal status of your organization?' -- drives the
    # miscategorization check (legal status vs the product track filed on).
    LegalStatus = 'legal status'
}

function Get-BoardRosterScore {
    # pid-33 board completeness. President / Secretary / Treasurer each need a
    # real LinkedIn (org or personal, but NOT a placeholder), a phone, and an
    # email -> 3 roles x 3 slots = 9 sub-slots. Returns @{ Fraction; Placeholder }
    # where Placeholder is $true if any board LinkedIn is the founder placeholder.
    param([Parameter()]$Fields)
    $roles = @('President', 'Secretary', 'Treasurer')
    $filled = 0
    $total = 9
    $placeholder = $false
    foreach ($role in $roles) {
        $rolePat = $script:FieldPatterns[$role]
        # LinkedIn slot for the role: field name mentions both the role and linkedin.
        $li = Get-FieldValue -Fields $Fields -Pattern ("(?=.*$rolePat)(?=.*linkedin)")
        if (-not [string]::IsNullOrWhiteSpace($li)) {
            if (Test-PlaceholderLinkedIn -Value $li) { $placeholder = $true }
            elseif (-not (Test-PlaceholderValue -Value $li)) { $filled++ }
        }
        $ph = Get-FieldValue -Fields $Fields -Pattern ("(?=.*$rolePat)(?=.*(phone|mobile|cell|tel))")
        if (-not (Test-PlaceholderValue -Value $ph)) { $filled++ }
        $em = Get-FieldValue -Fields $Fields -Pattern ("(?=.*$rolePat)(?=.*e-?mail)")
        if (-not (Test-PlaceholderValue -Value $em)) { $filled++ }
    }
    return [pscustomobject]@{ Fraction = [math]::Round($filled / $total, 3); Placeholder = $placeholder }
}

function Get-ContactsScore {
    # pid-33 primary + technical contact presence -> 0..1 (0.5 each).
    [OutputType([double])]
    param([Parameter()]$Fields)
    $score = 0.0
    $primary = Get-FieldValue -Fields $Fields -Pattern $script:FieldPatterns.Primary
    if (-not (Test-PlaceholderValue -Value $primary)) { $score += 0.5 }
    $technical = Get-FieldValue -Fields $Fields -Pattern $script:FieldPatterns.Technical
    if (-not (Test-PlaceholderValue -Value $technical)) { $score += 0.5 }
    return $score
}

function Get-FieldFillRate {
    # Fraction of returned custom fields that carry a real (non-placeholder)
    # value. 0 when there are no fields.
    [OutputType([double])]
    param([Parameter()]$Fields)
    $all = @($Fields | Where-Object { $_ })
    if ($all.Count -eq 0) { return 0.0 }
    $filled = @($all | Where-Object { -not (Test-PlaceholderValue -Value ([string]$_.value)) }).Count
    return [math]::Round($filled / $all.Count, 3)
}

# --------------------------------------------------------------------------
# Legal-status vs product-track (miscategorization) helpers (pure).
# --------------------------------------------------------------------------

function Get-NormalizedLegalStatus {
    # Map the onboarding 'What is the legal status of your organization?' answer to
    # a canonical bucket:
    #   full    -> an IRS-determined 501(c)(3) ('501c(3) Nonprofit',
    #              '4. 501c3 General Organization')
    #   pre     -> still forming ('pre-501c(3) Nonprofit')
    #   other   -> a different recognized form (state-recognized nonprofit,
    #              not-for-profit, other charitable organization)
    #   unknown -> absent / unrecognized (no signal)
    [OutputType([string])]
    param([string]$Value)
    if ([string]::IsNullOrWhiteSpace($Value)) { return 'unknown' }
    $v = $Value.Trim().ToLowerInvariant()
    # 'pre-501c(3)' MUST be tested before the bare '501c(3)' so the pre- prefix wins.
    if ($v -match 'pre[-\s]*501') { return 'pre' }
    if ($v -match '501\s*\(?c\)?\s*\(?3\)?') { return 'full' }
    if ($v -match 'state[-\s]*recognized|not[-\s]*for[-\s]*profit|other charitable|charitable organization') { return 'other' }
    return 'unknown'
}

function Get-CategoryMismatch {
    # Decide whether an application filed on the WRONG onboarding track. Returns
    # @{ IsMismatch; Note }.
    #   pid 16 (pre-501c3) but the org reports a full 501(c)(3) legal status, OR
    #     carries an IRS-verified 501(c)(3) EIN -> mismatch (belongs on the full track).
    #   pid 33 (full 501c3) but the org reports pre-501c3 / other-undetermined legal
    #     status -> mismatch (belongs on the pre track).
    # A blank/unknown legal status is NOT a mismatch on its own (no signal).
    [OutputType([pscustomobject])]
    param(
        [Parameter(Mandatory = $true)][int]$ProductPid,
        [Parameter()][string]$LegalStatus = 'unknown',
        # $true / $false / $null (null = not verified / verification skipped).
        [Parameter()]$EinIs501c3 = $null
    )
    $mismatch = $false
    $notes = [System.Collections.Generic.List[string]]::new()
    if ($ProductPid -eq 16) {
        if ($LegalStatus -eq 'full') {
            $mismatch = $true
            $notes.Add('filed on the pre-501(c)(3) track but reports a full 501(c)(3) legal status')
        }
        if ($EinIs501c3 -eq $true) {
            $mismatch = $true
            $notes.Add('EIN is an IRS-determined 501(c)(3) yet the application used the pre-501(c)(3) track')
        }
    }
    elseif ($ProductPid -eq 33) {
        if ($LegalStatus -eq 'pre') {
            $mismatch = $true
            $notes.Add('filed on the full 501(c)(3) track but reports pre-501(c)(3) (undetermined) legal status')
        }
        elseif ($LegalStatus -eq 'other') {
            $mismatch = $true
            $notes.Add('filed on the full 501(c)(3) track but reports a non-501(c)(3) legal status')
        }
    }
    return [pscustomobject]@{ IsMismatch = $mismatch; Note = ($notes -join '; ') }
}

function Get-EinFromCandidUrl {
    # Candid/GuideStar profile URLs sometimes embed the EIN in the slug
    # (e.g. .../profile/12-3456789 or .../ein/123456789). Return the 9 EIN digits
    # (digits only) when present, else ''.
    [OutputType([string])]
    param([string]$Value)
    $candidate = Get-HrefOrRaw -Value $Value
    if ([string]::IsNullOrWhiteSpace($candidate)) { return '' }
    $m = [regex]::Match($candidate, '\b(\d{2}-?\d{7})\b')
    if ($m.Success) { return ($m.Groups[1].Value -replace '\D', '') }
    return ''
}

function Resolve-EinFieldValue {
    # Resolve the EIN custom-field VALUE by NAME (fieldname LIKE '%EIN%' / employer
    # identification / tax id), robust to the differing EIN label on pid 16 vs pid 33.
    # Mirrors the by-name resolution used for every other field -- the EIN field id is
    # NEVER hard-coded. When a per-pid $FieldIdCache is supplied the resolved field id
    # is remembered so later applications of the same product read their EIN directly.
    # Among name-matching fields a valid-looking EIN wins, else the first populated one.
    [OutputType([string])]
    param(
        [Parameter()]$Fields,
        [Parameter()][int]$ProductPid = 0,
        [Parameter()][hashtable]$FieldIdCache
    )
    $all = @($Fields | Where-Object { $_ })
    if ($all.Count -eq 0) { return '' }

    # Fast path: a field id already resolved for this product.
    if ($FieldIdCache -and $ProductPid -ne 0 -and $FieldIdCache.ContainsKey($ProductPid)) {
        $cachedId = [string]$FieldIdCache[$ProductPid]
        $hit = @($all | Where-Object { [string]$_.id -eq $cachedId }) | Select-Object -First 1
        if ($hit -and -not [string]::IsNullOrWhiteSpace([string]$hit.value)) { return ([string]$hit.value).Trim() }
    }

    # Name-match candidates (case-sensitive 'EIN' acronym + spelled-out phrases).
    $named = @($all | Where-Object { [regex]::IsMatch([string]$_.name, $script:FieldPatterns.Ein) })
    if ($named.Count -eq 0) { return '' }

    $chosen = @($named | Where-Object { Test-ValidEin -Value ([string]$_.value) }) | Select-Object -First 1
    if (-not $chosen) { $chosen = @($named | Where-Object { -not [string]::IsNullOrWhiteSpace([string]$_.value) }) | Select-Object -First 1 }
    if (-not $chosen) { $chosen = $named[0] }

    if ($FieldIdCache -and $ProductPid -ne 0 -and $chosen -and -not [string]::IsNullOrWhiteSpace([string]$chosen.id)) {
        $FieldIdCache[$ProductPid] = [string]$chosen.id
    }
    return ([string]$chosen.value).Trim()
}

function Get-ApplicationEin {
    # Robust EIN resolution feeding BOTH scoring and live verification.
    #   1) EIN custom field, resolved by NAME (Resolve-EinFieldValue, cached per pid).
    #   2) FALLBACK: when the EIN field is blank/invalid but a Candid/GuideStar profile
    #      URL is present, derive the EIN from the profile slug (Get-EinFromCandidUrl)
    #      and use it -- source 'candid'. Several pid-33 applications have live Candid
    #      profiles whose slug embeds the EIN even though the EIN field read blank,
    #      which previously scored every one of them as 'missing/invalid EIN'.
    # Returns @{ Raw; FieldRaw; Digits; Formatted; Source } (Source: 'field'|'candid'|'').
    [OutputType([pscustomobject])]
    param(
        [Parameter()]$Fields,
        [Parameter()][int]$ProductPid = 0,
        [Parameter()][hashtable]$FieldIdCache
    )
    $result = [pscustomobject]@{ Raw = ''; FieldRaw = ''; Digits = ''; Formatted = ''; Source = '' }
    $fieldVal = Resolve-EinFieldValue -Fields $Fields -ProductPid $ProductPid -FieldIdCache $FieldIdCache
    $result.FieldRaw = $fieldVal

    if (Test-ValidEin -Value $fieldVal) {
        $result.Raw = $fieldVal
        $result.Source = 'field'
    }
    else {
        # Candid-slug fallback (only when the field did not yield a usable EIN).
        $gsValue = Get-FieldValue -Fields $Fields -Pattern $script:FieldPatterns.Guidestar
        $candidEin = Get-EinFromCandidUrl -Value $gsValue
        if ($candidEin.Length -eq 9) {
            $result.Raw = $candidEin
            $result.Source = 'candid'
        }
        elseif (-not [string]::IsNullOrWhiteSpace($fieldVal)) {
            # Preserve the (invalid) field value so downstream can still report it.
            $result.Raw = $fieldVal
            $result.Source = 'field'
        }
    }

    # Normalize to ######### / ##-#######.
    $digits = ([string]$result.Raw -replace '\D', '')
    if ($digits.Length -eq 9) {
        $result.Digits = $digits
        $result.Formatted = $digits.Substring(0, 2) + '-' + $digits.Substring(2)
    }
    return $result
}

function Test-NameMismatch {
    # True when two org names share NO significant token (they "differ greatly").
    # Common org keywords / stopwords are stripped first so a shared 'Foundation'
    # or 'Inc' alone never counts as a match.
    [OutputType([bool])]
    param([string]$NameA, [string]$NameB)
    if ([string]::IsNullOrWhiteSpace($NameA) -or [string]::IsNullOrWhiteSpace($NameB)) { return $false }
    $stop = 'the|of|and|for|a|an|inc|incorporated|llc|corp|co|company|foundation|fund|society|ministries|ministry|church|association|assoc|institute|coalition|alliance|council|network|project|initiative|center|centre|charity|charities|nonprofit|org|organization|organisation|group|services|community|club|league|team|academy|school|trust|guild|shelter|rescue|relief|outreach|mission|house|home|works|collective|partnership|federation|us|usa|national|international|america|american'
    $tokenize = {
        param($n)
        @(($n.ToLowerInvariant() -replace '[^a-z0-9\s]', ' ' -split '\s+') |
                Where-Object { $_ -and ($_ -notmatch "^($stop)$") })
    }
    $a = & $tokenize $NameA
    $b = & $tokenize $NameB
    if ($a.Count -eq 0 -or $b.Count -eq 0) { return $false }
    $common = @($a | Where-Object { $b -contains $_ })
    return ($common.Count -eq 0)
}

# --------------------------------------------------------------------------
# FFC READINESS SCORING (mission-weighted) -- the operator's definition of
# "best". This MIRRORS the authoritative model in
# FreeForCharity/FFC-IN-ffcadmin.org src/lib/readiness/config.ts (MISSION_POINTS,
# BASIC_NEEDS_KEYWORDS / VETERANS_KEYWORDS, CHARITY_STAGE_POINTS,
# CANDID_PROFILE_URL / CANDID_SEAL_POINTS, BOARD_REQUIRED). Only the SUBSET of
# that model the WHMCS onboarding fields actually support is computed here; the
# ffcadmin categories that live ONLY in the ffcadmin intake form (and are NOT
# derivable from WHMCS onboarding data) are enumerated in
# $script:ReadinessNotDerivable and excluded (never fabricated).
# --------------------------------------------------------------------------

# ffcadmin BASIC_NEEDS_KEYWORDS (config.ts). Basic-needs is favored first.
$script:BasicNeedsKeywords = @(
    'food', 'hunger', 'hungry', 'meal', 'meals', 'nutrition', 'pantry', 'famine',
    'water', 'sanitation', 'shelter', 'homeless', 'homelessness', 'unhoused', 'housing'
)
# ffcadmin VETERANS_KEYWORDS (config.ts).
$script:VeteransKeywords = @(
    'veteran', 'veterans', 'military', 'servicemember', 'troops', 'armed forces', 'wounded warrior'
)

# ffcadmin MISSION_POINTS: basic-needs favored over veterans over general.
$script:MissionPoints = @{ 'basic-needs' = 50; 'veterans' = 30; 'general' = 0 }
# ffcadmin CHARITY_STAGE_POINTS (keyed by the legal-status-derived stage).
$script:CharityStagePoints = @{ '501c3' = 20; 'pre-501c3' = 5; 'non-pursuing' = 0 }
# ffcadmin CANDID_PROFILE_URL (a live/verified Candid/GuideStar profile on a
# verified 501(c)(3)). The seal LEVEL (gold/platinum -> CANDID_SEAL_POINTS) is
# NOT derivable from WHMCS onboarding data, so only the profile-URL credit is
# awarded here.
$script:CandidProfilePoints = 10
# ffcadmin BOARD_REQUIRED (config.ts): a named officer +3, a real LinkedIn +5,
# a missing officer -15. Applied to President/Secretary/Treasurer (pid 33 only).
$script:BoardRequiredPoints = @{ missing = -15; named = 3; linkedin = 5 }

# ffcadmin readiness categories that CANNOT be derived from WHMCS onboarding
# fields (they live in the ffcadmin intake form). Documented here + in the PR;
# excluded from ffcReadinessScore rather than fabricated.
$script:ReadinessNotDerivable = @(
    'affiliation (AFFILIATION_POINTS)',
    'revenue form / 990 tier (REVENUE_FORM_POINTS)',
    'growth trajectory (TRAJECTORY_POINTS)',
    'funding model (FUNDING_MODEL_POINTS)',
    'phone type (PHONE_POINTS)',
    'email type (EMAIL_POINTS)',
    'mailing address type (ADDRESS_POINTS)',
    'Form 1023 status (FORM_1023_POINTS)',
    'operations evidence (OPERATIONS_POINTS)',
    'partnership due diligence (PARTNERSHIP_POINTS)',
    'documents (DOCUMENT_POINTS)',
    'integration platforms (INTEGRATION_POINTS_EACH)',
    'policy pages (POLICY_POINTS_EACH)',
    'existing-website tier (EXISTING_WEBSITE_POINTS)',
    'Candid seal level gold/platinum (CANDID_SEAL_POINTS)'
)

function Get-MissionCategory {
    # Classify a free-text mission the SAME way ffcadmin classifyMission does:
    # word-boundary, case-insensitive keyword match; basic-needs wins over
    # veterans on overlap (a "food for veterans" charity lands basic-needs).
    # Returns 'basic-needs' | 'veterans' | 'general'.
    [OutputType([string])]
    param([string]$MissionText)
    $t = ([string]$MissionText).ToLowerInvariant()
    if ([string]::IsNullOrWhiteSpace($t)) { return 'general' }
    $matchAny = {
        param($words)
        foreach ($w in $words) {
            $escaped = [regex]::Escape($w) -replace '\\ ', '\s+'
            if ([regex]::IsMatch($t, "\b$escaped\b")) { return $true }
        }
        return $false
    }
    if (& $matchAny $script:BasicNeedsKeywords) { return 'basic-needs' }
    if (& $matchAny $script:VeteransKeywords) { return 'veterans' }
    return 'general'
}

function Get-CharityStageFromLegalStatus {
    # Map the normalized legal-status bucket (Get-NormalizedLegalStatus) to the
    # ffcadmin CharityStage key. full -> '501c3'; pre -> 'pre-501c3';
    # other/unknown -> 'non-pursuing' (0 pts).
    [OutputType([string])]
    param([string]$LegalStatus)
    switch ($LegalStatus) {
        'full' { return '501c3' }
        'pre' { return 'pre-501c3' }
        default { return 'non-pursuing' }
    }
}

function Get-BoardReadinessPoints {
    # Board readiness (pid 33 only), mirroring ffcadmin BOARD_REQUIRED: for each
    # of President/Secretary/Treasurer, a named officer scores +3 (a real
    # LinkedIn/phone/email in that role slot), a real LinkedIn adds +5, and a
    # wholly-missing officer scores -15. The founder-placeholder LinkedIn
    # (/in/clarkemoyer) does NOT count as a real member. Returns the summed points.
    [OutputType([int])]
    param([Parameter()]$Fields)
    $roles = @('President', 'Secretary', 'Treasurer')
    $points = 0
    foreach ($role in $roles) {
        $rolePat = $script:FieldPatterns[$role]
        $li = Get-FieldValue -Fields $Fields -Pattern ("(?=.*$rolePat)(?=.*linkedin)")
        $ph = Get-FieldValue -Fields $Fields -Pattern ("(?=.*$rolePat)(?=.*(phone|mobile|cell|tel))")
        $em = Get-FieldValue -Fields $Fields -Pattern ("(?=.*$rolePat)(?=.*e-?mail)")
        $realLinkedIn = (-not [string]::IsNullOrWhiteSpace($li)) -and
        (-not (Test-PlaceholderLinkedIn -Value $li)) -and (-not (Test-PlaceholderValue -Value $li))
        $hasPhone = -not (Test-PlaceholderValue -Value $ph)
        $hasEmail = -not (Test-PlaceholderValue -Value $em)
        if ($realLinkedIn -or $hasPhone -or $hasEmail) {
            $points += $script:BoardRequiredPoints.named
            if ($realLinkedIn) { $points += $script:BoardRequiredPoints.linkedin }
        }
        else {
            $points += $script:BoardRequiredPoints.missing
        }
    }
    return $points
}

function Get-FfcReadinessScore {
    <#
    .SYNOPSIS
        Compute the mission-weighted FFC readiness score from the WHMCS-derivable
        subset of the ffcadmin readiness model. This is the operator's ranking key.
    .DESCRIPTION
        Components (all from the authoritative ffcadmin config.ts point tables):
          - mission (headline): classify the mission TEXT -> basic-needs +50,
            veterans +30, general 0 (MISSION_POINTS).
          - charityStage: from the legal-status field -> 501c3 +20, pre-501c3 +5,
            other/none 0 (CHARITY_STAGE_POINTS).
          - candidProfile: +10 (CANDID_PROFILE_URL) when a live/verified Candid or
            GuideStar profile AND an IRS-verified 501(c)(3) EIN both exist.
          - board (pid 33 only): BOARD_REQUIRED points across the three officers.
        Returns @{ Score; Mission; Components (ordered breakdown); NotDerivable }.
    #>
    [OutputType([pscustomobject])]
    param(
        [Parameter()]$Fields,
        [Parameter(Mandatory = $true)][int]$ProductPid,
        [Parameter()][string]$LegalStatus = 'unknown',
        [Parameter()]$EinIs501c3 = $null,
        [Parameter()]$GuidestarLive = $false
    )
    $missionText = Get-FieldValue -Fields $Fields -Pattern $script:FieldPatterns.Mission
    $mission = Get-MissionCategory -MissionText $missionText
    $missionPts = [int]$script:MissionPoints[$mission]

    $stage = Get-CharityStageFromLegalStatus -LegalStatus $LegalStatus
    $stagePts = [int]$script:CharityStagePoints[$stage]

    # Candid-seal-style credit: only when a Candid/GuideStar profile is live AND
    # the EIN verifies as an IRS 501(c)(3). Both signals are injected by the live
    # verification layer; absent them (unit tests / -SkipEinVerify) this is 0.
    $candidPts = 0
    if (([bool]$GuidestarLive) -and ($EinIs501c3 -eq $true)) { $candidPts = $script:CandidProfilePoints }

    $notDerivable = @($script:ReadinessNotDerivable)
    $boardPts = 0
    if ($ProductPid -eq 33) {
        $boardPts = Get-BoardReadinessPoints -Fields $Fields
    }
    else {
        # The pre-501(c)(3) onboarding track (pid 16) captures no board roster.
        $notDerivable += 'board composition (BOARD_REQUIRED) -- pre-501(c)(3) track captures no board roster'
    }

    $components = [ordered]@{
        mission       = [pscustomobject]@{ category = $mission; points = $missionPts }
        charityStage  = [pscustomobject]@{ stage = $stage; points = $stagePts }
        candidProfile = [pscustomobject]@{ awarded = ($candidPts -gt 0); points = $candidPts }
    }
    if ($ProductPid -eq 33) {
        $components['board'] = [pscustomobject]@{ points = $boardPts }
    }

    $score = $missionPts + $stagePts + $candidPts + $boardPts
    return [pscustomobject]@{
        Score        = [int]$score
        Mission      = $mission
        Components   = $components
        NotDerivable = @($notDerivable)
    }
}

# --------------------------------------------------------------------------
# The rubric (documented weights, each component contributes weight x fill,
# where fill is 0..1). Weights per group sum to 100.
# --------------------------------------------------------------------------

$script:Rubric = @{
    16 = [ordered]@{
        fillRate  = 30
        ein       = 12
        guidestar = 10
        facebook  = 8
        linkedin  = 8
        usAttest  = 8
        tos       = 8
        mission   = 10
        hosting   = 6
    }
    33 = [ordered]@{
        fillRate  = 20
        ein       = 8
        guidestar = 8
        facebook  = 5
        linkedin  = 5
        usAttest  = 6
        tos       = 6
        mission   = 8
        hosting   = 4
        board     = 18
        contacts  = 8
        timezone  = 4
    }
}

function Get-ApplicationScore {
    <#
    .SYNOPSIS
        Score one application 0-100 with a per-component breakdown, a top-gaps
        list, and a one-line rationale.
    .DESCRIPTION
        $Application is a pscustomobject with: orderid, clientid, pid,
        productName, charityName, fields (@{id;name;value} nodes).

        RUBRIC (weights sum to 100 per group; each component = weight x fill,
        fill in 0..1):
          Both groups: fillRate, valid EIN, well-formed GuideStar/Candid URL,
          facebook.com page, linkedin.com/company org page, US-attestation tick,
          ToS tick, mission substance, hosting answered.
          pid 33 additionally: board roster (President/Secretary/Treasurer each
          LinkedIn+phone+email, founder's own /in/clarkemoyer treated as a
          PLACEHOLDER), primary+technical contacts, US timezone, and BOTH
          GuideStar links (guidestar component = min(2,validLinks)/2).

        QUALITY PENALTIES (subtracted, score floored at 0):
          -15 person's name in the charity field in ALLCAPS; -8 person-like
          Title-Case; -10 a placeholder LinkedIn used for a board member;
          -6 duplicate contact email/phone reused across roles.
    #>
    [OutputType([pscustomobject])]
    param([Parameter(Mandatory = $true)]$Application)

    $productPid = [int]$Application.pid
    $fields = @($Application.fields)
    $weights = $script:Rubric[$productPid]
    if (-not $weights) { $weights = $script:Rubric[16] }

    $fill = [ordered]@{}

    $fill.fillRate = Get-FieldFillRate -Fields $fields
    # EIN resolved robustly by NAME across both products, with a Candid-slug fallback
    # when the field is blank/invalid but a Candid/GuideStar profile embeds the EIN.
    $einInfo = Get-ApplicationEin -Fields $fields -ProductPid $productPid
    $fill.ein = if (Test-ValidEin -Value $einInfo.Raw) { 1.0 } else { 0.0 }

    $gsValues = @(Get-FieldValues -Fields $fields -Pattern $script:FieldPatterns.Guidestar)
    $gsValid = @($gsValues | Where-Object { Test-GuidestarUrl -Value $_ }).Count
    if ($productPid -eq 33) {
        $fill.guidestar = [math]::Round([math]::Min(2, $gsValid) / 2.0, 3)
    }
    else {
        $fill.guidestar = if ($gsValid -ge 1) { 1.0 } else { 0.0 }
    }

    $fbValue = Get-FieldValue -Fields $fields -Pattern $script:FieldPatterns.Facebook
    $fill.facebook = if (Test-FacebookPageUrl -Value $fbValue) { 1.0 } else { 0.0 }

    # LinkedIn ORG page: prefer a field whose name mentions linkedin but NOT a
    # board role (President/Secretary/Treasurer) so a board member's profile
    # never satisfies the org-page signal.
    $liOrg = Get-FieldValue -Fields $fields -Pattern '(?=.*linkedin)(?!.*(president|secretary|treasurer|board))'
    if ([string]::IsNullOrWhiteSpace($liOrg)) { $liOrg = Get-FieldValue -Fields $fields -Pattern 'linkedin.*(page|company|organi)' }
    $fill.linkedin = if (Test-LinkedInOrgUrl -Value $liOrg) { 1.0 } else { 0.0 }

    $fill.usAttest = if (Test-TruthyTick -Value (Get-FieldValue -Fields $fields -Pattern $script:FieldPatterns.UsAttest)) { 1.0 } else { 0.0 }
    $fill.tos = if (Test-TruthyTick -Value (Get-FieldValue -Fields $fields -Pattern $script:FieldPatterns.Tos)) { 1.0 } else { 0.0 }
    $fill.mission = Get-MissionQuality -Value (Get-FieldValue -Fields $fields -Pattern $script:FieldPatterns.Mission)
    $fill.hosting = if (-not (Test-PlaceholderValue -Value (Get-FieldValue -Fields $fields -Pattern $script:FieldPatterns.Hosting))) { 1.0 } else { 0.0 }

    $boardPlaceholder = $false
    if ($productPid -eq 33) {
        $board = Get-BoardRosterScore -Fields $fields
        $fill.board = $board.Fraction
        $boardPlaceholder = $board.Placeholder
        $fill.contacts = Get-ContactsScore -Fields $fields
        $fill.timezone = if (Test-UsTimezone -Value (Get-FieldValue -Fields $fields -Pattern $script:FieldPatterns.Timezone)) { 1.0 } else { 0.0 }
    }

    # Weighted base score.
    $base = 0.0
    $breakdown = [ordered]@{}
    foreach ($key in $weights.Keys) {
        $w = [double]$weights[$key]
        $f = [double]($fill[$key])
        $pts = [math]::Round($w * $f, 1)
        $base += $pts
        $breakdown[$key] = [pscustomobject]@{ weight = $w; fill = [math]::Round($f, 3); points = $pts }
    }

    # Quality penalties.
    $penalties = [System.Collections.Generic.List[string]]::new()
    $penalty = 0.0
    $person = Test-PersonNameCompany -Name ([string]$Application.charityName)
    if ($person.IsPerson) {
        if ($person.IsAllCaps) { $penalty += 15; $penalties.Add('charity name is a person (ALLCAPS) -15') }
        else { $penalty += 8; $penalties.Add('charity name looks like a person -8') }
    }
    elseif ([bool]$Application.companyIsPersonName) {
        # The client companyname is a placeholder that just repeats the applicant's
        # own name -- a real charity name is missing.
        $penalty += 8; $penalties.Add('company name matches applicant name -8')
    }
    if ($boardPlaceholder) { $penalty += 10; $penalties.Add('placeholder LinkedIn in a board slot -10') }

    # Duplicate contact values reused across roles (emails/phones).
    $contactVals = @(Get-FieldValues -Fields $fields -Pattern '(president|secretary|treasurer|primary contact|technical contact).*(e-?mail|phone|mobile|cell)')
    $normalized = @($contactVals | ForEach-Object { $_.ToLowerInvariant().Trim() } | Where-Object { -not (Test-PlaceholderValue -Value $_) })
    $dupes = @($normalized | Group-Object | Where-Object { $_.Count -gt 1 })
    if ($dupes.Count -gt 0) { $penalty += 6; $penalties.Add('duplicate contact value reused across roles -6') }

    $score = [math]::Round([math]::Max(0.0, [math]::Min(100.0, $base - $penalty)), 1)

    # Top gaps: highest-weighted components with the least fill.
    $gapLabels = @{
        fillRate  = 'incomplete fields'
        ein       = 'missing/invalid EIN'
        guidestar = 'GuideStar/Candid link'
        facebook  = 'Facebook page'
        linkedin  = 'LinkedIn org page'
        usAttest  = 'US attestation'
        tos       = 'ToS not accepted'
        mission   = 'weak mission'
        hosting   = 'hosting not answered'
        board     = 'incomplete board roster'
        contacts  = 'missing primary/technical contact'
        timezone  = 'US timezone'
    }
    $gaps = foreach ($key in $weights.Keys) {
        $f = [double]($fill[$key])
        if ($f -lt 0.75) {
            [pscustomobject]@{ label = $gapLabels[$key]; missingPts = [math]::Round([double]$weights[$key] * (1 - $f), 1) }
        }
    }
    $topGaps = @($gaps | Sort-Object -Property missingPts -Descending | Select-Object -First 3 | ForEach-Object { $_.label })

    $strong = @(foreach ($key in $weights.Keys) { if ([double]($fill[$key]) -ge 0.99) { $gapLabels[$key] -replace '^(missing/invalid |missing |weak |incomplete )', '' } })
    $strongTxt = if ($strong.Count -gt 0) { ($strong | Select-Object -First 3) -join ', ' } else { 'few complete fields' }
    $gapTxt = if ($topGaps.Count -gt 0) { $topGaps -join ', ' } else { 'none' }
    $penTxt = if ($penalties.Count -gt 0) { ' Penalties: ' + ($penalties -join '; ') + '.' } else { '' }

    # ---- Legal-status vs product-track + live-verification signals ----
    # legalStatus is pure (from the custom fields). The EIN/GuideStar verification
    # fields are OPTIONAL and injected by the live layer (Get-ApplicationVerification)
    # before scoring; when absent (unit tests / -SkipEinVerify) they read as
    # unset/false and only the legal-status signal drives categoryMismatch.
    $prop = { param($n) if ($Application.PSObject.Properties[$n]) { $Application.$n } else { $null } }
    $legalStatusRaw = Get-FieldValue -Fields $fields -Pattern $script:FieldPatterns.LegalStatus
    $legalStatus = Get-NormalizedLegalStatus -Value $legalStatusRaw
    $einIs501c3 = & $prop 'einIs501c3'
    $einVerified = [bool](& $prop 'einVerified')
    $einChecked = [bool](& $prop 'einChecked')
    $irsName = [string](& $prop 'irsName')
    $subsectionCode = & $prop 'subsectionCode'
    $rulingDate = & $prop 'rulingDate'
    $guidestarLive = [bool](& $prop 'guidestarLive')
    $guidestarChecked = [bool](& $prop 'guidestarChecked')
    $nameMismatch = [bool](& $prop 'nameMismatch')
    $guidestarEinMismatch = [bool](& $prop 'guidestarEinMismatch')

    $cm = Get-CategoryMismatch -ProductPid $productPid -LegalStatus $legalStatus -EinIs501c3 $einIs501c3
    $categoryMismatch = [bool]$cm.IsMismatch

    $verifyNotes = [System.Collections.Generic.List[string]]::new()
    if (-not [string]::IsNullOrWhiteSpace($cm.Note)) { $verifyNotes.Add($cm.Note) }
    if ($nameMismatch -and -not [string]::IsNullOrWhiteSpace($irsName)) {
        $verifyNotes.Add("IRS-registered name '$irsName' differs greatly from the application name '$([string]$Application.charityName)'")
    }
    if ($guidestarEinMismatch) {
        $verifyNotes.Add('GuideStar/Candid profile EIN does not match the EIN field')
    }

    # Human-readable verification summary for the rationale. The EIN source (field vs
    # derived from the Candid link) is appended so a Candid-derived EIN is explicit.
    $einSource = [string](& $prop 'einSource')
    if ([string]::IsNullOrWhiteSpace($einSource)) { $einSource = [string]$einInfo.Source }
    $einSrcTxt = if ($einSource -eq 'candid') { ' (EIN derived from Candid link)' } else { '' }
    $einTxt =
    if (-not $einChecked) { "EIN not checked$einSrcTxt" }
    elseif (-not $einVerified) { "EIN unverified (not found at IRS/ProPublica)$einSrcTxt" }
    elseif ($einIs501c3 -eq $true) {
        $extra = @()
        if ($subsectionCode) { $extra += "subsection $subsectionCode" }
        if ($rulingDate) { $extra += "ruling $rulingDate" }
        $suffix = if ($extra.Count -gt 0) { ' (' + ($extra -join ', ') + ')' } else { '' }
        "EIN verified 501(c)(3)$suffix$einSrcTxt"
    }
    else { "EIN verified but not a 501(c)(3) (subsection $subsectionCode)$einSrcTxt" }

    # ---- FFC readiness score (mission-weighted) -- the PRIMARY ranking key ----
    # Computed from the WHMCS-derivable subset of the ffcadmin readiness model
    # (mission type headline, charity stage, Candid-profile credit, board). The
    # rationale LEADS with the mission type + readiness points; the 0-100
    # completeness score is retained as a documented tiebreaker signal.
    $readiness = Get-FfcReadinessScore -Fields $fields -ProductPid $productPid `
        -LegalStatus $legalStatus -EinIs501c3 $einIs501c3 -GuidestarLive $guidestarLive
    $ffcReadinessScore = [int]$readiness.Score
    $mission = [string]$readiness.Mission

    $rationale = "FFC readiness $ffcReadinessScore pts (mission: $mission). Completeness $score/100 (pid $productPid). Strong: $strongTxt. Gaps: $gapTxt.$penTxt $einTxt."
    if ($verifyNotes.Count -gt 0) { $rationale += ' ' + ($verifyNotes -join '. ') + '.' }

    return [pscustomobject]@{
        orderid                  = [string]$Application.orderid
        ordernum                 = [string]$Application.ordernum
        clientid                 = [string]$Application.clientid
        pid                      = $productPid
        productName              = [string]$Application.productName
        charityName              = [string]$Application.charityName
        mission                  = $mission
        ffcReadinessScore        = $ffcReadinessScore
        ffcReadiness             = $readiness.Components
        ffcReadinessNotDerivable = $readiness.NotDerivable
        score                    = $score
        breakdown                = $breakdown
        penalties                = $penalties.ToArray()
        topGaps                  = $topGaps
        legalStatus              = $legalStatus
        categoryMismatch         = $categoryMismatch
        categoryMismatchNote     = [string]$cm.Note
        einChecked               = $einChecked
        einVerified              = $einVerified
        einIs501c3               = $einIs501c3
        einSource                = $einSource
        irsName                  = $irsName
        subsectionCode           = $subsectionCode
        rulingDate               = $rulingDate
        guidestarChecked         = $guidestarChecked
        guidestarLive            = $guidestarLive
        nameMismatch             = $nameMismatch
        guidestarEinMismatch     = $guidestarEinMismatch
        verifyNotes              = $verifyNotes.ToArray()
        rationale                = $rationale
    }
}

function Get-ApplicationRanking {
    # Deterministic ranking. The PRIMARY key is the mission-weighted FFC readiness
    # score (the operator's definition of "best"); the 0-100 completeness score and
    # EIN verification are TIEBREAKERS; orderid ASC (numeric) is the final stable
    # tie-break. A more-complete-but-general application therefore ranks BELOW a
    # basic-needs/veterans application with a higher readiness score.
    [OutputType([object[]])]
    param([Parameter()]$ScoredApplications)
    return @($ScoredApplications | Sort-Object -Property `
        @{ Expression = { [int]($_.ffcReadinessScore) }; Descending = $true }, `
        @{ Expression = { [bool]($_.einVerified) }; Descending = $true }, `
        @{ Expression = 'score'; Descending = $true }, `
        @{ Expression = { [int64]($_.orderid) }; Descending = $false })
}

function Split-ByCategory {
    # Segregate scored applications into correctly-categorized vs miscategorized
    # (filed the wrong track). Each list is returned ranked. Miscategorized apps
    # can NEVER be the group's top pick.
    [OutputType([pscustomobject])]
    param([Parameter()]$ScoredApplications)
    $all = @($ScoredApplications | Where-Object { $_ })
    $ok = @($all | Where-Object { -not $_.categoryMismatch })
    $mis = @($all | Where-Object { $_.categoryMismatch })
    return [pscustomobject]@{
        Ok             = @(Get-ApplicationRanking -ScoredApplications $ok)
        Miscategorized = @(Get-ApplicationRanking -ScoredApplications $mis)
    }
}

function Select-VerifiedBest {
    # From the ranked, correctly-categorized applications pick the "verified best":
    # the HIGHEST FFC-READINESS one whose EIN verifies live at the IRS/ProPublica
    # (the input is already ranked by ffcReadinessScore, so $verified[0] is the
    # highest-readiness verified app). If none verifies, fall back to the
    # highest-readiness correctly-categorized app and say so. Returns
    # @{ Item; Verified; Note } or $null when the group is empty.
    [OutputType([pscustomobject])]
    param([Parameter()]$RankedOkApplications)
    $ranked = @($RankedOkApplications | Where-Object { $_ })
    if ($ranked.Count -eq 0) { return $null }
    $verified = @($ranked | Where-Object { $_.einVerified })
    if ($verified.Count -gt 0) {
        return [pscustomobject]@{
            Item     = $verified[0]
            Verified = $true
            Note     = 'highest FFC-readiness correctly-categorized application whose EIN verifies live at the IRS'
        }
    }
    return [pscustomobject]@{
        Item     = $ranked[0]
        Verified = $false
        Note     = 'no correctly-categorized application had a live-verified EIN; showing the highest FFC-readiness correctly-categorized application'
    }
}

# --------------------------------------------------------------------------
# Reconcile helpers (pure): duplicate + miscategorized cleanup planning and the
# paste-ready re-file email composition. Used by reconcile-report (read-only)
# and reconcile (mutating, explicit-orderids-only).
# --------------------------------------------------------------------------

# The versioned re-file / duplicate-cleanup email template (WHMCS id 123). The
# runner prefers the LIVE template fetched from WHMCS GetEmailTemplates; this
# file is the version-controlled fallback + review surface.
$script:RefileTemplateId = 123
$script:RefileTemplateName = 'FFC - Application Re-file / Duplicate Cleanup'

function Get-ReconciliationPlan {
    <#
    .SYNOPSIS
        Plan a duplicate + miscategorized cleanup across the scored pending
        onboarding applications. PURE (no API calls).
    .DESCRIPTION
        Groups the scored applications by clientid. For a client with MORE THAN
        ONE pending onboarding order the KEEPER is the single order for the
        client's HIGHEST application type (full 501(c)(3) pid 33 > pre-501(c)(3)
        pid 16); on a tie of type the most-ready / most-complete order wins.
        Every other order for that client is a duplicate CANCEL candidate.

        Independently, any pid-16 (pre-501(c)(3)) order flagged categoryMismatch
        (filed pre but reporting / IRS-verified as a full 501(c)(3)) is a
        wrong-track CANCEL candidate to be re-filed on the 501(c)(3) form -- even
        if it is the client's only order.

        Every CANCEL candidate is slated to receive the re-file / duplicate
        cleanup email (WHMCS template 123). Returns
        @{ Clients = @(...); CancelCandidates = @(...) }.
    #>
    [OutputType([pscustomobject])]
    param([Parameter()]$ScoredApplications)
    $all = @($ScoredApplications | Where-Object { $_ })
    # Group by clientid preserving deterministic order.
    $byClient = [ordered]@{}
    foreach ($a in $all) {
        $cid = [string]$a.clientid
        if (-not $byClient.Contains($cid)) { $byClient[$cid] = [System.Collections.Generic.List[object]]::new() }
        $byClient[$cid].Add($a)
    }

    $clients = [System.Collections.Generic.List[object]]::new()
    $cancelCandidates = [System.Collections.Generic.List[object]]::new()
    foreach ($cid in $byClient.Keys) {
        $orders = @($byClient[$cid])
        # Highest application type first (pid 33 > pid 16), then most-ready, then
        # most-complete, then lowest orderid -- the keeper is the top of this sort.
        $sorted = @($orders | Sort-Object -Property `
            @{ Expression = { [int]$_.pid }; Descending = $true }, `
            @{ Expression = { [int]$_.ffcReadinessScore }; Descending = $true }, `
            @{ Expression = { [double]$_.score }; Descending = $true }, `
            @{ Expression = { [int64]$_.orderid }; Descending = $false })
        $keeperId = [string]$sorted[0].orderid
        $isDuplicateClient = $sorted.Count -gt 1

        $orderRows = [System.Collections.Generic.List[object]]::new()
        foreach ($o in $sorted) {
            $reasons = [System.Collections.Generic.List[string]]::new()
            if ($isDuplicateClient -and ([string]$o.orderid -ne $keeperId)) {
                $reasons.Add('duplicate (client has a higher/again onboarding order kept)')
            }
            if (([int]$o.pid -eq 16) -and [bool]$o.categoryMismatch) {
                $reasons.Add('wrong-track (pre-501(c)(3) filing but full 501(c)(3) -- re-file on the 501(c)(3) form)')
            }
            $disposition = if ($reasons.Count -gt 0) { 'cancel' } else { 'keep' }
            $email = if ($disposition -eq 'cancel') { "$($script:RefileTemplateName) (id $($script:RefileTemplateId))" } else { '' }
            $row = [pscustomobject]@{
                orderid           = [string]$o.orderid
                clientid          = $cid
                pid               = [int]$o.pid
                charityName       = [string]$o.charityName
                mission           = [string]$o.mission
                ffcReadinessScore = [int]$o.ffcReadinessScore
                score             = [double]$o.score
                disposition       = $disposition
                reason            = ($reasons -join '; ')
                email             = $email
            }
            $orderRows.Add($row)
            if ($disposition -eq 'cancel') { $cancelCandidates.Add($row) }
        }
        $clients.Add([pscustomobject]@{
                clientid = $cid
                keeper   = $keeperId
                orders   = @($orderRows)
            })
    }
    return [pscustomobject]@{
        Clients          = @($clients)
        CancelCandidates = @($cancelCandidates)
    }
}

function ConvertTo-HtmlEncoded {
    # Minimal, dependency-free HTML text escaping for values injected into the
    # {$prior_answers} list (these emails go to the applicant themselves, so no
    # masking -- but the values must not break the HTML).
    [OutputType([string])]
    param([string]$Text)
    if ([string]::IsNullOrEmpty($Text)) { return '' }
    return ($Text -replace '&', '&amp;' -replace '<', '&lt;' -replace '>', '&gt;' -replace '"', '&quot;')
}

function Format-PriorAnswers {
    # Build a paste-ready 'Question: Answer' HTML list from an application's
    # submitted onboarding field values. Blank / placeholder fields are skipped.
    # URL fields stored anchor-wrapped are unwrapped to the bare URL. Returns an
    # HTML <ul>...</ul> (or a short note when nothing was submitted).
    [OutputType([string])]
    param([Parameter()]$Fields)
    $items = [System.Collections.Generic.List[string]]::new()
    foreach ($f in @($Fields)) {
        if (-not $f) { continue }
        $name = [string]$f.name
        $value = [string]$f.value
        if ([string]::IsNullOrWhiteSpace($name)) { continue }
        if (Test-PlaceholderValue -Value $value) { continue }
        # Unwrap anchor-wrapped URL values for readability.
        if ($value -match 'href=') { $value = Get-HrefOrRaw -Value $value }
        $q = ConvertTo-HtmlEncoded -Text $name.Trim()
        $a = ConvertTo-HtmlEncoded -Text $value.Trim()
        # ${q} braces: a bare "$q:" would parse the trailing colon as a drive-scope
        # qualifier (e.g. $env:) and drop the variable.
        $items.Add("<li><strong>${q}:</strong> ${a}</li>")
    }
    if ($items.Count -eq 0) { return '<p><em>(no onboarding answers were submitted on this application)</em></p>' }
    return "<ul>`n" + ($items -join "`n") + "`n</ul>"
}

function New-RefileEmailBody {
    # Compose the re-file / duplicate-cleanup email body by injecting the
    # paste-ready prior-answers list into the {$prior_answers} placeholder of the
    # (live or versioned) template body. Every other WHMCS merge field is left
    # intact for WHMCS to resolve at send time. Returns the composed HTML.
    [OutputType([string])]
    param(
        [Parameter(Mandatory = $true)][string]$TemplateBody,
        [Parameter()]$Fields
    )
    $priorAnswers = Format-PriorAnswers -Fields $Fields
    # Replace the literal placeholder token (WHMCS syntax {$prior_answers}).
    return ($TemplateBody -replace [regex]::Escape('{$prior_answers}'), $priorAnswers)
}

function Invoke-ProPublicaEin {
    # Live, key-less EIN check against ProPublica Nonprofit Explorer. Cached per EIN,
    # paced (250ms), 8s timeout; any non-200 / 404 / error is treated as UNVERIFIED.
    # Captures organization.subsection_code (3 = 501(c)(3)), ruling_date, and name.
    [OutputType([pscustomobject])]
    param(
        [Parameter(Mandatory = $true)][string]$Ein,
        [Parameter(Mandatory = $true)][string]$BaseUrl,
        [Parameter(Mandatory = $true)][hashtable]$Cache,
        [int]$TimeoutSec = 8,
        [int]$PaceMs = 250
    )
    # NotFound: ProPublica answered and has no record (404, or its 200
    # "Unknown Organization" placeholder), as opposed to a lookup that failed.
    $unverified = { param($reason, $notFound = $false) [pscustomobject]@{ Verified = $false; Is501c3 = $null; SubsectionCode = $null; RulingDate = $null; Name = ''; Reason = $reason; NotFound = [bool]$notFound } }
    $digits = ([string]$Ein -replace '\D', '')
    if ($digits.Length -ne 9) { return (& $unverified 'no valid 9-digit EIN') }
    if ($Cache.ContainsKey($digits)) { return $Cache[$digits] }

    Start-Sleep -Milliseconds $PaceMs
    $url = ($BaseUrl.TrimEnd('/')) + "/$digits.json"
    $result = $null
    try {
        $resp = Invoke-RestMethod -Method Get -Uri $url -TimeoutSec $TimeoutSec -ErrorAction Stop
        $org = if ($resp -and $resp.PSObject.Properties['organization']) { $resp.organization } else { $null }
        if (-not $org) {
            $result = & $unverified 'no organization node in response'
        }
        else {
            $sub = if ($org.PSObject.Properties['subsection_code']) { $org.subsection_code } else { $null }
            $rul = if ($org.PSObject.Properties['ruling_date']) { $org.ruling_date } else { $null }
            $nm = if ($org.PSObject.Properties['name']) { [string]$org.name } else { '' }
            $is3 = $null
            if ($null -ne $sub) { $is3 = ([int]$sub -eq 3) }
            if ($nm -eq 'Unknown Organization' -and $null -eq $sub) {
                # ProPublica answers 200 with this placeholder for an EIN it
                # has no record of (measured 2026-11-21 on 99-9999999).
                $result = & $unverified 'no ProPublica record (placeholder)' $true
            }
            else {
                $result = [pscustomobject]@{ Verified = $true; Is501c3 = $is3; SubsectionCode = $sub; RulingDate = $rul; Name = $nm; Reason = 'ok'; NotFound = $false }
            }
        }
    }
    catch {
        # 404 (org not found) and every other transport/HTTP error => unverified.
        # Only a 404 counts as "no record"; anything else is a failed lookup.
        $code = $null
        try { if ($_.Exception.Response) { $code = [int]$_.Exception.Response.StatusCode } } catch { $code = $null }
        $is404 = ($code -eq 404) -or ($_.Exception.Message -match '\b404\b')
        $result = & $unverified "lookup failed: $($_.Exception.Message)" $is404
    }
    $Cache[$digits] = $result
    return $result
}

# --------------------------------------------------------------------------
# IRS exempt-organization lists (Clarke 2026-11-21: the IRS lists are the
# 501(c)(3) test, ProPublica a second opinion). Two bulk files, both public,
# key-less, refreshed by the IRS about monthly:
#   Pub 78 (organizations eligible to receive deductible contributions)
#     https://apps.irs.gov/pub/epostcard/data-download-pub78.zip
#     EIN|Name|City|State|Country|Deductibility codes
#   Automatic revocation of exemption list
#     https://apps.irs.gov/pub/epostcard/data-download-revocation.zip
#     EIN|Name|DBA|Street|City|State|ZIP|Country|ExemptType|RevocationDate|PostingDate|ReinstatementDate
# The parsers are pure (lines in, lookup tables out) so tests feed fixtures;
# Import-IrsEoList is the only function that downloads.
# --------------------------------------------------------------------------

$script:IrsPub78Url = 'https://apps.irs.gov/pub/epostcard/data-download-pub78.zip'
$script:IrsRevocationUrl = 'https://apps.irs.gov/pub/epostcard/data-download-revocation.zip'

function ConvertFrom-IrsPub78Line {
    # Pub 78 lines -> @{ <9-digit EIN> = <IRS name> }. Lines that do not start
    # with a 9-digit EIN and a pipe (blank lines, headers) are skipped.
    [OutputType([hashtable])]
    param([Parameter()][AllowEmptyCollection()][string[]]$Line)
    $map = @{}
    foreach ($ln in @($Line)) {
        if ([string]::IsNullOrEmpty($ln) -or $ln.Length -lt 10 -or $ln[9] -ne '|') { continue }
        $ein = $ln.Substring(0, 9)
        if ($ein -notmatch '^\d{9}$') { continue }
        $parts = $ln.Split('|')
        $map[$ein] = if ($parts.Count -gt 1) { $parts[1].Trim() } else { '' }
    }
    return $map
}

function ConvertFrom-IrsRevocationLine {
    # Revocation list lines -> @{ <EIN> = [pscustomobject]@{ Name; RevocationDate;
    # PostingDate; ReinstatementDate } }. An EIN listed more than once keeps
    # its LAST row (the file is in posting order), so a later reinstatement wins.
    [OutputType([hashtable])]
    param([Parameter()][AllowEmptyCollection()][string[]]$Line)
    $map = @{}
    foreach ($ln in @($Line)) {
        if ([string]::IsNullOrEmpty($ln)) { continue }
        $parts = $ln.Split('|')
        if ($parts.Count -lt 11) { continue }
        $ein = $parts[0].Trim()
        if ($ein -notmatch '^\d{9}$') { continue }
        $map[$ein] = [pscustomobject]@{
            Name              = $parts[1].Trim()
            RevocationDate    = $parts[9].Trim()
            PostingDate       = $parts[10].Trim()
            ReinstatementDate = if ($parts.Count -gt 11) { $parts[11].Trim() } else { '' }
        }
    }
    return $map
}

function Get-IrsEinStatus {
    # One EIN against the loaded IRS lists. Pure. Revoked means listed with no
    # reinstatement date. Checked is false when the lists did not load, so a
    # caller can fail closed rather than read "not listed" as a pass.
    [OutputType([pscustomobject])]
    param(
        [Parameter()][string]$Ein,
        [Parameter()]$Lists
    )
    $digits = ([string]$Ein -replace '\D', '')
    $loaded = $Lists -and [bool]$Lists.Loaded
    $out = [pscustomobject]@{
        Checked           = $false
        InPub78           = $false
        Pub78Name         = ''
        Revoked           = $false
        RevocationDate    = ''
        ReinstatementDate = ''
        RevocationName    = ''
    }
    if (-not $loaded -or $digits.Length -ne 9) { return $out }
    $out.Checked = $true
    if ($Lists.Pub78.ContainsKey($digits)) {
        $out.InPub78 = $true
        $out.Pub78Name = [string]$Lists.Pub78[$digits]
    }
    if ($Lists.Revocation.ContainsKey($digits)) {
        $r = $Lists.Revocation[$digits]
        $out.RevocationDate = [string]$r.RevocationDate
        $out.ReinstatementDate = [string]$r.ReinstatementDate
        $out.RevocationName = [string]$r.Name
        $out.Revoked = [string]::IsNullOrWhiteSpace($out.ReinstatementDate)
    }
    return $out
}

function Read-IrsZipLine {
    # Download one IRS zip and return the lines of its single text file
    # (latin-1, as the IRS publishes it) plus the server's Last-Modified date.
    [OutputType([pscustomobject])]
    param(
        [Parameter(Mandatory = $true)][string]$Url,
        [int]$TimeoutSec = 300
    )
    $tmp = [System.IO.Path]::GetTempFileName()
    try {
        $resp = Invoke-WebRequest -Uri $Url -OutFile $tmp -TimeoutSec $TimeoutSec -PassThru -UseBasicParsing -ErrorAction Stop
        $modified = ''
        if ($resp -and $resp.Headers -and $resp.Headers['Last-Modified']) { $modified = [string](@($resp.Headers['Last-Modified'])[0]) }
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        $zip = [System.IO.Compression.ZipFile]::OpenRead($tmp)
        try {
            $entry = @($zip.Entries | Where-Object { $_.Length -gt 0 })[0]
            $reader = [System.IO.StreamReader]::new($entry.Open(), [System.Text.Encoding]::GetEncoding('iso-8859-1'))
            $lines = [System.Collections.Generic.List[string]]::new()
            try { while ($null -ne ($l = $reader.ReadLine())) { $lines.Add($l) } } finally { $reader.Dispose() }
        }
        finally { $zip.Dispose() }
        return [pscustomobject]@{ Lines = $lines.ToArray(); LastModified = $modified }
    }
    finally { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }
}

function Import-IrsEoList {
    # Download Pub 78 and the revocation list once per run. Never throws: on any
    # failure Loaded is false and Error says why, and every EIN then reads as
    # unchecked (callers fail closed on that).
    [OutputType([pscustomobject])]
    param(
        [string]$Pub78Url = $script:IrsPub78Url,
        [string]$RevocationUrl = $script:IrsRevocationUrl,
        [int]$TimeoutSec = 300
    )
    try {
        $p = Read-IrsZipLine -Url $Pub78Url -TimeoutSec $TimeoutSec
        $r = Read-IrsZipLine -Url $RevocationUrl -TimeoutSec $TimeoutSec
        $pub78 = ConvertFrom-IrsPub78Line -Line $p.Lines
        $rev = ConvertFrom-IrsRevocationLine -Line $r.Lines
        if ($pub78.Count -lt 100000) { throw "Pub 78 parsed to only $($pub78.Count) rows; refusing a truncated list." }
        return [pscustomobject]@{
            Loaded             = $true
            Pub78              = $pub78
            Revocation         = $rev
            Pub78Modified      = $p.LastModified
            RevocationModified = $r.LastModified
            Error              = ''
        }
    }
    catch {
        return [pscustomobject]@{ Loaded = $false; Pub78 = @{}; Revocation = @{}; Pub78Modified = ''; RevocationModified = ''; Error = $_.Exception.Message }
    }
}

function Invoke-UrlLiveness {
    # HEAD/GET a URL and report whether it responds 200. Cached per URL, paced, 8s
    # timeout; any error / non-200 => not live. Used for Candid/GuideStar links.
    [OutputType([bool])]
    param(
        [Parameter(Mandatory = $true)][string]$Url,
        [Parameter(Mandatory = $true)][hashtable]$Cache,
        [int]$TimeoutSec = 8,
        [int]$PaceMs = 250
    )
    $target = Get-HrefOrRaw -Value $Url
    if ([string]::IsNullOrWhiteSpace($target)) { return $false }
    if ($Cache.ContainsKey($target)) { return [bool]$Cache[$target] }
    Start-Sleep -Milliseconds $PaceMs
    $live = $false
    try {
        $resp = Invoke-WebRequest -Method Get -Uri $target -TimeoutSec $TimeoutSec -MaximumRedirection 5 -ErrorAction Stop
        $live = ([int]$resp.StatusCode -eq 200)
    }
    catch {
        $live = $false
    }
    $Cache[$target] = $live
    return $live
}

function Get-ApplicationVerification {
    # Live-verify one application's EIN (ProPublica) and GuideStar/Candid link. Pure
    # decision layer: with -SkipEinVerify it makes ZERO network calls and returns
    # unchecked defaults. Returns a hashtable of fields that the live layer merges
    # onto the application object BEFORE scoring (so categoryMismatch can be
    # reinforced by an IRS-verified 501(c)(3) EIN on the pre-501c3 track).
    [OutputType([hashtable])]
    param(
        [Parameter(Mandatory = $true)]$Application,
        [switch]$SkipEinVerify,
        [string]$EinBaseUrl = 'https://projects.propublica.org/nonprofits/api/v2/organizations',
        [hashtable]$EinCache = @{},
        [hashtable]$UrlCache = @{},
        [hashtable]$FieldIdCache = @{},
        [int]$TimeoutSec = 8,
        # Import-IrsEoList output. Omitted (226) => the irs* fields stay unchecked.
        [Parameter()]$IrsLists = $null
    )
    $out = @{
        einChecked           = $false
        einVerified          = $false
        einNotFound          = $false
        irsChecked           = $false
        irsInPub78           = $false
        irsRevoked           = $false
        irsRevocationDate    = ''
        einIs501c3           = $null
        einSource            = ''
        irsName              = ''
        subsectionCode       = $null
        rulingDate           = $null
        guidestarChecked     = $false
        guidestarLive        = $false
        nameMismatch         = $false
        guidestarEinMismatch = $false
    }
    if ($SkipEinVerify) { return $out }

    $fields = @($Application.fields)
    # Resolve the EIN robustly by NAME across both products; fall back to the Candid
    # slug when the field is blank/invalid but a Candid/GuideStar profile embeds it.
    $einInfo = Get-ApplicationEin -Fields $fields -ProductPid ([int]$Application.pid) -FieldIdCache $FieldIdCache
    $einValue = $einInfo.Raw
    $out.einSource = $einInfo.Source
    if (Test-ValidEin -Value $einValue) {
        $out.einChecked = $true
        $v = Invoke-ProPublicaEin -Ein $einValue -BaseUrl $EinBaseUrl -Cache $EinCache -TimeoutSec $TimeoutSec
        $out.einVerified = [bool]$v.Verified
        $out.einNotFound = [bool]($v.PSObject.Properties['NotFound'] -and $v.NotFound)
        $out.einIs501c3 = $v.Is501c3
        if ($IrsLists) {
            $irs = Get-IrsEinStatus -Ein $einValue -Lists $IrsLists
            $out.irsChecked = [bool]$irs.Checked
            $out.irsInPub78 = [bool]$irs.InPub78
            $out.irsRevoked = [bool]$irs.Revoked
            $out.irsRevocationDate = [string]$irs.RevocationDate
        }
        $out.irsName = [string]$v.Name
        $out.subsectionCode = $v.SubsectionCode
        $out.rulingDate = $v.RulingDate
        if ($out.einVerified -and -not [string]::IsNullOrWhiteSpace($out.irsName)) {
            $out.nameMismatch = Test-NameMismatch -NameA $out.irsName -NameB ([string]$Application.charityName)
        }
        elseif ($IrsLists -and $irs.InPub78 -and -not [string]::IsNullOrWhiteSpace($irs.Pub78Name)) {
            # ProPublica had no answer; Pub 78's own name is the IRS name.
            $out.irsName = [string]$irs.Pub78Name
            $out.nameMismatch = Test-NameMismatch -NameA $out.irsName -NameB ([string]$Application.charityName)
        }
    }

    $gsValue = Get-FieldValue -Fields $fields -Pattern $script:FieldPatterns.Guidestar
    if (-not [string]::IsNullOrWhiteSpace($gsValue)) {
        $out.guidestarChecked = $true
        $out.guidestarLive = Invoke-UrlLiveness -Url $gsValue -Cache $UrlCache -TimeoutSec $TimeoutSec
        # Mismatch is judged against the EIN *field* value (not a Candid-derived one),
        # so a Candid-sourced EIN never "disagrees" with its own slug.
        $candidEin = Get-EinFromCandidUrl -Value $gsValue
        $einDigits = ([string]$einInfo.FieldRaw -replace '\D', '')
        if ($candidEin.Length -eq 9 -and $einDigits.Length -eq 9 -and $candidEin -ne $einDigits) {
            $out.guidestarEinMismatch = $true
        }
    }

    return $out
}

function Get-ClientNameParts {
    # Extract the org/person name pieces from a WHMCS GetClientsDetails response,
    # tolerant of the flat shape and the older `client`-nested shape. companyname
    # is the authoritative charity display name for onboarding applications (the
    # product custom fields rarely carry a usable org name -- see
    # Get-CharityDisplayName). Returns @{ CompanyName; FirstName; LastName; FullName }.
    [OutputType([pscustomobject])]
    param([Parameter()]$Details)
    $company = ''; $first = ''; $last = ''
    if ($Details) {
        $node = $Details
        if ($Details.PSObject.Properties['client'] -and $Details.client) { $node = $Details.client }
        if ($node.PSObject.Properties['companyname'] -and $node.companyname) { $company = [string]$node.companyname }
        if ($node.PSObject.Properties['firstname'] -and $node.firstname) { $first = [string]$node.firstname }
        if ($node.PSObject.Properties['lastname'] -and $node.lastname) { $last = [string]$node.lastname }
    }
    return [pscustomobject]@{
        CompanyName = $company.Trim()
        FirstName   = $first.Trim()
        LastName    = $last.Trim()
        FullName    = ("$first $last").Trim()
    }
}

function Get-CharityDisplayName {
    # Resolve the charity/org display name. The client's companyname (from
    # GetClientsDetails) is authoritative; the onboarding custom fields are a
    # secondary source (they seldom carry a usable org name); the applicant's own
    # name is the last-resort fallback so a blank name never surfaces.
    [OutputType([string])]
    param([Parameter()]$Fields, [string]$CompanyName, [string]$FallbackName)
    # 1. Authoritative: the client-record companyname.
    if (-not (Test-PlaceholderValue -Value $CompanyName)) { return $CompanyName.Trim() }
    # 2. Secondary: a custom-field-derived org name, if ever populated.
    $org = Get-FieldValue -Fields $Fields -Pattern $script:FieldPatterns.OrgName
    if (-not (Test-PlaceholderValue -Value $org)) { return $org }
    # 3. Fallback: the applicant's own name (firstname lastname).
    if (-not [string]::IsNullOrWhiteSpace($FallbackName)) { return $FallbackName }
    return '(unknown org)'
}

function Get-WhmcsClientDetails {
    # Fetch a client record via WHMCS GetClientsDetails, memoized per clientid so
    # a client shared across several pending orders is only fetched once. Returns
    # the raw API response (or $null on a missing/failed lookup). Reuses the same
    # auth/gateway plumbing as every other call in this runner.
    param(
        [Parameter(Mandatory = $true)][string]$Api,
        [Parameter(Mandatory = $true)][hashtable]$Auth,
        [Parameter()][string]$ClientId,
        [Parameter(Mandatory = $true)][hashtable]$Cache
    )
    if ([string]::IsNullOrWhiteSpace($ClientId)) { return $null }
    if ($Cache.ContainsKey($ClientId)) { return $Cache[$ClientId] }
    $body = $Auth.Clone()
    $body.action = 'GetClientsDetails'
    $body.clientid = $ClientId
    $body.stats = $false
    $details = $null
    try {
        $details = Invoke-WhmcsApi -ApiUrl $Api -Body $body
    }
    catch {
        Write-Warning "GetClientsDetails failed for client ${ClientId}: $($_.Exception.Message)"
    }
    $Cache[$ClientId] = $details
    return $details
}

# The pre-acceptance completeness review (scripts/charity-lane-completeness.ps1):
# the standard both accept paths share. approve mode refuses any order that
# does not pass it (Clarke, 2026-11-13).
. (Join-Path $PSScriptRoot 'charity-lane-completeness.ps1')

# The application's desired-domain answer: pid 33 'desired-domain', labelled
# "Your website domain (your current site, or the domain you want)", and on the
# current form "Current or desired website domain (e.g. yourcharity.org)": an
# accept on that form reported NO_DESIRED_DOMAIN and started no build. Anchored
# at the start of the name on purpose: 232's looser pattern also matches
# "Current public website or page, if any (even without your own domain)",
# whose answer is a page URL (a canva.site link, say), never the repo name.
# pid 16 asks "What is your current/desired domain name?".
$script:AcceptDesiredDomainPattern = '(?i)^\s*(desired-domain\b|your website domain|desired domain|requested domain|current or desired website domain|what is your current/desired domain)'

function ConvertTo-AcceptDomain {
    # A desired-domain answer reduced to a bare lowercase hostname, or '' when it
    # does not parse as one (same rules as 232's ConvertTo-LaneDomain). Pure.
    [OutputType([string])]
    param([string]$Value)
    $v = Get-HrefOrRaw -Value $Value
    if ([string]::IsNullOrWhiteSpace($v)) { return '' }
    $v = $v.Trim().ToLowerInvariant()
    if ($v.Contains('@')) { return '' }
    $v = $v -replace '^[a-z][a-z0-9+.-]*://', ''
    $v = $v -replace '[/?#].*$', ''
    $v = $v -replace ':\d+$', ''
    $v = $v.TrimEnd('.')
    if ($v.StartsWith('www.')) { $v = $v.Substring(4) }
    if ($v.Length -lt 4 -or $v.Length -gt 253) { return '' }
    if ($v -notmatch '^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$') { return '' }
    # The label invites "your current site", so a platform page (Facebook, a
    # wixsite / canva.site page) is an expected answer. Its host is never the
    # charity's own domain: FFC-EX-facebook.com must never be created.
    foreach ($h in $script:AcceptPlatformHosts) {
        if ($v -eq $h -or $v.EndsWith(".$h")) { return '' }
    }
    return $v
}

$script:AcceptPlatformHosts = @(
    'facebook.com', 'fb.com', 'instagram.com', 'linkedin.com', 'x.com', 'twitter.com', 'youtube.com',
    'tiktok.com', 'wixsite.com', 'wix.com', 'squarespace.com', 'canva.site', 'godaddysites.com',
    'weebly.com', 'wordpress.com', 'google.com', 'carrd.co', 'linktr.ee', 'github.io', 'zeffy.com',
    'idealist.org', 'guidestar.org', 'candid.org', 'gofundme.com', 'blogspot.com', 'webflow.io',
    'square.site', 'business.site', 'netlify.app', 'vercel.app', 'mystrikingly.com', 'jimdosite.com'
)

# 701's own footer rules (isValidUsPhone / splitCityState in
# 701-website-provision.yml): a value 234 accepts but 701 rejects would fail the
# whole build, so it is dropped here and the summary names the field instead.
# Keep these in step with 701.
$script:AcceptUsStates = [ordered]@{
    AL = 'Alabama'; AK = 'Alaska'; AZ = 'Arizona'; AR = 'Arkansas'; CA = 'California'; CO = 'Colorado'
    CT = 'Connecticut'; DE = 'Delaware'; DC = 'District of Columbia'; FL = 'Florida'; GA = 'Georgia'
    HI = 'Hawaii'; ID = 'Idaho'; IL = 'Illinois'; IN = 'Indiana'; IA = 'Iowa'; KS = 'Kansas'; KY = 'Kentucky'
    LA = 'Louisiana'; ME = 'Maine'; MD = 'Maryland'; MA = 'Massachusetts'; MI = 'Michigan'; MN = 'Minnesota'
    MS = 'Mississippi'; MO = 'Missouri'; MT = 'Montana'; NE = 'Nebraska'; NV = 'Nevada'; NH = 'New Hampshire'
    NJ = 'New Jersey'; NM = 'New Mexico'; NY = 'New York'; NC = 'North Carolina'; ND = 'North Dakota'
    OH = 'Ohio'; OK = 'Oklahoma'; OR = 'Oregon'; PA = 'Pennsylvania'; RI = 'Rhode Island'
    SC = 'South Carolina'; SD = 'South Dakota'; TN = 'Tennessee'; TX = 'Texas'; UT = 'Utah'; VT = 'Vermont'
    VA = 'Virginia'; WA = 'Washington'; WV = 'West Virginia'; WI = 'Wisconsin'; WY = 'Wyoming'
    PR = 'Puerto Rico'; GU = 'Guam'; VI = 'U.S. Virgin Islands'; AS = 'American Samoa'
    MP = 'Northern Mariana Islands'
}
$script:AcceptStateNames = @($script:AcceptUsStates.Values | ForEach-Object { $_.ToLowerInvariant().Replace('.', '') } |
        Sort-Object -Property Length -Descending)
$script:AcceptCityPattern = '^[A-Za-z][A-Za-z .''-]*$'

function Test-AcceptUsPhone {
    [OutputType([bool])]
    param([string]$Value)
    $d = ($Value -replace '\D', '')
    return ($d.Length -eq 10 -or ($d.Length -eq 11 -and $d.StartsWith('1')))
}

function Test-AcceptUsState {
    [OutputType([bool])]
    param([string]$Value)
    $v = (([string]$Value).Trim().Replace('.', '') -replace '\s+', ' ')
    if ($v -cmatch '^[A-Za-z]{2}$') { return $script:AcceptUsStates.Contains($v.ToUpperInvariant()) }
    return ($script:AcceptStateNames -contains $v.ToLowerInvariant())
}

function Test-AcceptFooterLocation {
    # 701's splitCityState, plus its US-ZIP pass: "City, ST", "City, State",
    # "City ST", "City State", or anything carrying a US ZIP. Case-sensitive
    # city pattern on purpose, as in 701 (ASCII letters, space, . ' -).
    [OutputType([bool])]
    param([string]$Value)
    $v = (([string]$Value).Trim() -replace '\s+', ' ')
    if (-not $v) { return $false }
    if ($v -match '\b\d{5}(-\d{4})?\b') { return $true }
    $comma = [regex]::Match($v, '^([^,]+),\s*([^,]+)$')
    if ($comma.Success) {
        return (($comma.Groups[1].Value.Trim() -cmatch $script:AcceptCityPattern) -and (Test-AcceptUsState $comma.Groups[2].Value))
    }
    $code = [regex]::Match($v, '^(.+?)\s+([A-Za-z]{2}|[A-Za-z]\.[A-Za-z]\.)$')
    if ($code.Success -and ($code.Groups[1].Value -cmatch $script:AcceptCityPattern) -and (Test-AcceptUsState $code.Groups[2].Value)) { return $true }
    $lower = $v.ToLowerInvariant()
    foreach ($name in $script:AcceptStateNames) {
        if ($lower.EndsWith(" $name")) {
            $city = $v.Substring(0, $v.Length - $name.Length).Trim()
            if ($city -cmatch $script:AcceptCityPattern) { return $true }
        }
    }
    return $false
}

function ConvertTo-AcceptLeaderPart {
    # One name or title for a 701 `Name | Title` line: one line, no pipe, no
    # "N/A" (701 fails the whole build on an N/A anywhere in leadership), and a
    # length that fits a team card. '' when nothing usable is left. Pure.
    param([AllowEmptyString()][AllowNull()][string]$Value)
    if ([string]::IsNullOrWhiteSpace($Value)) { return '' }
    $v = ([System.Net.WebUtility]::HtmlDecode($Value) -replace '[\r\n\t|]+', ' ' -replace '\s{2,}', ' ').Trim(" -,:;`t".ToCharArray())
    if ($v -match '(?i)\bn\s*/?\s*a\b|^(none|tbd|unknown|-+)$') { return '' }
    if ($v.Length -gt 100) { return '' }
    return $v
}

function Get-AcceptLeadershipLines {
    <#
    .SYNOPSIS
        701 `leadership_lines` ("Name | Title", one per line) from the
        application's team-member, officer and "other leaders" answers. Pure.
    .DESCRIPTION
        $TeamMembers is a list of @{ Name; Role } from the older form's "Team
        Member N - Full Name / Role / Title" answers; they come first.
        $Officers maps a title to the officer's public full name (blank names
        are skipped). $OtherLeaders is the free-text "Other leaders to show on
        your website" answer: one leader per line, written "Name - Title",
        "Name, Title", "Name: Title" or "Name | Title". A line with no
        separator is kept as a name with the title "Board Member" rather than
        guessed apart. A person already listed as an officer is not repeated.
    #>
    param(
        [Parameter()]$TeamMembers,
        [Parameter()]$Officers,
        [Parameter()][AllowEmptyString()][AllowNull()][string]$OtherLeaders
    )
    $lines = [System.Collections.Generic.List[string]]::new()
    $seen = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
    $add = {
        param($name, $title)
        $n = ConvertTo-AcceptLeaderPart -Value $name
        $t = ConvertTo-AcceptLeaderPart -Value $title
        if (-not $n) { return }
        if (-not $t) { $t = 'Board Member' }
        $key = ($n -replace '[^\p{L}\p{N}]+', ' ').Trim()
        if (-not $seen.Add($key)) { return }
        $lines.Add("$n | $t")
    }
    # Team Member N name + role pairs (older pid 33 form) come first: their
    # titles are the charity's own ("Board President and Lead Advocate").
    foreach ($tm in @($TeamMembers)) {
        if ($tm) { & $add ([string]$tm.Name) ([string]$tm.Role) }
    }
    if ($Officers) {
        foreach ($k in @($Officers.Keys)) { & $add ([string]$Officers[$k]) ([string]$k) }
    }
    if (-not [string]::IsNullOrWhiteSpace($OtherLeaders)) {
        foreach ($raw in ([System.Net.WebUtility]::HtmlDecode($OtherLeaders) -split '\r?\n|<br\s*/?>')) {
            $l = ($raw.Trim() -replace '^[\*•-]\s+|^\d+[.)]\s+', '').Trim()
            if (-not $l) { continue }
            # "Name - Role" also as "Name- Role" / "Name -Role"; a hyphen with
            # no space on either side is part of a name (Mary-Jane).
            $m = [regex]::Match($l, '^(?<n>[^|,:\u2013\u2014]+?)\s*(\||,|:|\s+[-\u2013\u2014]\s*|[-\u2013\u2014]\s+)\s*(?<t>.+)$')
            if ($m.Success) { & $add $m.Groups['n'].Value $m.Groups['t'].Value }
            else { & $add $l '' }
        }
    }
    return $lines.ToArray()
}

function Get-AcceptSiteDetails {
    <#
    .SYNOPSIS
        The application's site-content answers (tagline, descriptions, SEO
        keywords, programs, brand colour, logo URL, founding year, other
        names) as one ordered map for 701's `site_json` input and the 708
        refill. Pure. Takes the resolved allowlist fields
        (Resolve-LaneApplicationSiteFields .fields); keys with no answer are
        left out, so an empty map means the application gave none.
    #>
    param([Parameter()]$SiteFields)
    $site = [ordered]@{}
    if ($null -eq $SiteFields) { return $site }
    $text = {
        param($k)
        if (-not $SiteFields.Contains($k)) { return '' }
        $v = $SiteFields[$k]
        if ($null -eq $v) { return '' }
        return ([string]$v).Trim()
    }
    $list = {
        param($k)
        if (-not $SiteFields.Contains($k) -or $null -eq $SiteFields[$k]) { return @() }
        return @(@($SiteFields[$k]) | ForEach-Object { ([string]$_).Trim() } | Where-Object { $_ })
    }
    foreach ($pair in @(
            @('tagline', 'tagline'),
            @('siteDescription', 'description'),
            @('siteShortDescription', 'shortDescription'),
            @('brandColor', 'brandColor'),
            @('logoUrl', 'logoUrl'),
            @('foundingYear', 'foundingYear')
        )) {
        $v = & $text $pair[0]
        if ($v) { $site[$pair[1]] = $v }
    }
    if ($site.Contains('brandColor')) {
        $hex = $site.brandColor.TrimStart('#')
        if ($hex.Length -eq 3) { $hex = -join ($hex.ToCharArray() | ForEach-Object { "$_$_" }) }
        $site.brandColor = '#' + $hex.ToUpperInvariant()
    }
    $keywords = @(& $list 'seoKeywords')
    if ($keywords.Count -gt 0) { $site.keywords = $keywords }
    $names = @(& $list 'alternateNames')
    if ($names.Count -gt 0) { $site.alternateNames = $names }
    $programs = [System.Collections.Generic.List[object]]::new()
    foreach ($n in 1..3) {
        $title = & $text "program${n}Title"
        if (-not $title) { continue }
        $programs.Add([ordered]@{ title = $title; description = (& $text "program${n}Description") })
    }
    if ($programs.Count -gt 0) { $site.programs = $programs.ToArray() }
    return $site
}

function Get-AcceptProvisionRequest {
    <#
    .SYNOPSIS
        The 701 (Website - Provision) inputs for one just-accepted order. Pure.
    .DESCRIPTION
        "We build by automation" (Clarke, 2026-11-29): an accepted application
        starts its own site build. 226 approve calls this for every order it
        accepted and the workflow dispatches 701 with the result.

        Every value comes from the application, read exactly as 234 / the
        completeness review read it (Resolve-LaneApplicationSiteFields), so only
        allowlisted, validated, publishable fields can appear. The applicant's
        GitHub username (the "technical contact GitHub username (your website
        maintainer)" answer) becomes technical_poc_github_username, which 701
        grants `maintain` on the new repo and greets in its first issue.

        Fixed choices, never taken from the application:
          - dry_run = false (the accept is the decision; 701 still waits at its
            github-prod gate);
          - skip_dns = true (an unattended build never touches DNS; a cutover
            stays its own reviewed step).

        Returns @{ ok; reason; domain; inputs }. ok=$false with a reason code
        when no build can start (no usable desired domain), so the run reports
        it instead of guessing a repo name.
    #>
    param(
        [Parameter()]$Fields,
        [Parameter(Mandatory = $true)][int]$ProductPid,
        [Parameter()][string]$CharityName,
        [Parameter()]$Config
    )
    $domain = ''
    foreach ($candidate in @(Get-FieldValues -Fields $Fields -Pattern $script:AcceptDesiredDomainPattern)) {
        $domain = ConvertTo-AcceptDomain -Value $candidate
        if ($domain) { break }
    }
    if (-not $domain) {
        return [ordered]@{ ok = $false; reason = 'NO_DESIRED_DOMAIN'; domain = ''; inputs = $null; dropped = @() }
    }
    $doc = Resolve-LaneApplicationSiteFields -Fields $Fields -ProductPid $ProductPid -Config $Config
    $f = $doc.fields
    $get = { param($k) if ($f.Contains($k)) { [string]$f[$k] } else { '' } }

    $inputs = [ordered]@{
        domain   = $domain
        dry_run  = 'false'
        skip_dns = 'true'
    }
    $name = & $get 'charityName'
    if (-not $name) { $name = [string]$CharityName }
    if ($name) { $inputs.charity_name = $name.Trim() }

    $template = & $get 'templateChoice'
    if ($template -match '(?i)single') { $inputs.template_repo = 'FreeForCharity/FFC-IN-FFC_Single_Page_Template' }

    $dropped = [System.Collections.Generic.List[string]]::new()
    $phone = & $get 'publicPhone'
    if ($phone -and (Test-AcceptUsPhone -Value $phone)) { $inputs.footer_phone = $phone }
    elseif ($phone) { $dropped.Add('footer_phone') }

    foreach ($pair in @(
            @('publicEmail', 'footer_email'),
            @('ein', 'footer_ein'),
            @('mission', 'mission'),
            @('donationUrl', 'donation_url'),
            @('volunteerUrl', 'volunteer_url'),
            @('currentWebsiteUrl', 'current_website_url')
        )) {
        $v = & $get $pair[0]
        if ($v) { $inputs[$pair[1]] = $v }
    }

    # Footer address (Clarke, 2026-11-12): City, State always; the street line
    # only when the applicant typed it into the public street-address field.
    $location = & $get 'footerLocation'
    $street = & $get 'footerStreetAddress'
    if ($location -and -not (Test-AcceptFooterLocation -Value $location)) {
        $dropped.Add('footer_address')
    }
    elseif ($location -and $street) { $inputs.footer_address = "$street, $location" }
    elseif ($location) { $inputs.footer_address = $location }

    # IRS status: pid 16 is the pre-501(c)(3) track. pid 33 is a 501(c)(3), and
    # 701 then requires both Candid links; without one the status is left
    # unset rather than failing the build.
    $candid = & $get 'candidProfileUrl'
    if ($ProductPid -eq 16) {
        $inputs.irs_status = 'Not yet / pending (pre-501(c)(3))'
    }
    elseif ($candid) {
        $inputs.irs_status = '501(c)(3) (approved)'
        $inputs.guidestar_profile_url = $candid
        $inputs.guidestar_direct_profile_url = $candid
    }

    $social = [System.Collections.Generic.List[string]]::new()
    foreach ($pair in @(
            @('facebookUrl', 'facebook'),
            @('linkedinUrl', 'linkedin'),
            @('instagramUrl', 'instagram'),
            @('xUrl', 'x'),
            @('youtubeUrl', 'youtube')
        )) {
        $v = & $get $pair[0]
        if ($v -match '^https://') { $social.Add("$($pair[1]): $v") }
    }
    if ($social.Count -gt 0) { $inputs.social_links = ($social -join "`n") }

    # Team / leadership (Clarke, 2026-12-12: "why would it not start with the
    # team info from the application"). The application asks each officer's
    # public name and, optionally, other leaders; without this the build showed
    # "Awaiting information from the charity" in the Team section and opened an
    # issue asking for names the charity had already given.
    $officers = [ordered]@{
        'Board President' = (& $get 'leader1Name')
        'Board Secretary' = (& $get 'leader2Name')
        'Board Treasurer' = (& $get 'leader3Name')
    }
    $teamMembers = @(foreach ($n in 1..10) {
            $tmName = Get-FieldValue -Fields $Fields -Pattern "(?i)^team member $n - full name"
            if ([string]::IsNullOrWhiteSpace($tmName)) { continue }
            [pscustomobject]@{
                Name = $tmName
                Role = (Get-FieldValue -Fields $Fields -Pattern "(?i)^team member $n - role")
            }
        })
    $leaders = @(Get-AcceptLeadershipLines -TeamMembers $teamMembers -Officers $officers -OtherLeaders (& $get 'leadershipLines'))
    if ($leaders.Count -gt 0) { $inputs.leadership_lines = ($leaders -join "`n") }

    $gh = (& $get 'maintainerGithub').Trim().TrimStart('@')
    if ($gh) {
        $inputs.technical_poc_github_username = $gh
        # Set explicitly: left blank, 701 defaults the requester to the run's
        # actor, which for a GITHUB_TOKEN dispatch is the bot.
        $inputs.requester_github_username = $gh
    }

    # The rest of what the application asks for the site (Clarke, 2026-12-12:
    # "The whole point of the application to template link is to update all
    # the content sections"): tagline, descriptions, keywords, programs, brand
    # colour. 701 has room for one more input, so they travel as one JSON
    # object that 701 hands to scripts/Update-CharitySiteFromApplication.ps1.
    $site = Get-AcceptSiteDetails -SiteFields $f
    if ($site.Count -gt 0) { $inputs.site_json = ($site | ConvertTo-Json -Compress -Depth 5) }

    return [ordered]@{ ok = $true; reason = ''; domain = $domain; inputs = $inputs; dropped = $dropped.ToArray() }
}

# When dot-sourced (unit tests), stop here: only the functions are needed.
if ($MyInvocation.InvocationName -eq '.') { return }

# ==========================================================================
# Runner (live) -- everything below performs / orchestrates API calls.
# ==========================================================================

function New-DirectoryForFile {
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) { return }
    $dir = Split-Path -Parent $Path
    if (-not [string]::IsNullOrWhiteSpace($dir)) {
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
    }
}

function Write-Summary {
    param([string]$Text)
    if (-not [string]::IsNullOrWhiteSpace($env:GITHUB_STEP_SUMMARY)) {
        $Text | Out-File -FilePath $env:GITHUB_STEP_SUMMARY -Append -Encoding utf8
    }
    Write-Host $Text
}

function Get-PendingOnboardingApplications {
    # Reads the live pending onboarding applications (both pids) and returns a
    # list of application objects ready for scoring. Read-only.
    param(
        [Parameter(Mandatory = $true)][string]$Api,
        [Parameter(Mandatory = $true)][hashtable]$Auth,
        [Parameter(Mandatory = $true)][int[]]$ProductPids,
        [int]$PageSizeInner = 250
    )

    # 1) Pending orders -> orderid -> order metadata.
    $pendingOrders = @{}
    $start = 0
    while ($true) {
        $body = $Auth.Clone()
        $body.action = 'GetOrders'
        $body.status = 'Pending'
        $body.limitstart = $start
        $body.limitnum = $PageSizeInner
        $resp = Invoke-WhmcsApi -ApiUrl $Api -Body $body
        $page = Get-OrdersFromResponse -Response $resp
        if ($page.Count -le 0) { break }
        foreach ($o in $page) {
            $oid = [string]$o.id
            if (-not [string]::IsNullOrWhiteSpace($oid)) { $pendingOrders[$oid] = $o }
        }
        $start += $page.Count
        $total = 0
        if ($resp.totalresults) { [void][int]::TryParse($resp.totalresults.ToString(), [ref]$total) }
        if ($total -gt 0 -and $start -ge $total) { break }
    }
    Write-Host "Pending orders found: $($pendingOrders.Count)"

    # 2) Onboarding services per pid, joined to pending orders via orderid.
    #    A per-client GetClientsDetails cache supplies the authoritative charity
    #    display name (companyname) without re-fetching a shared client.
    $clientCache = @{}
    $apps = [System.Collections.Generic.List[object]]::new()
    foreach ($productPid in $ProductPids) {
        $start = 0
        while ($true) {
            $body = $Auth.Clone()
            $body.action = 'GetClientsProducts'
            $body.pid = $productPid
            $body.limitstart = $start
            $body.limitnum = $PageSizeInner
            $resp = Invoke-WhmcsApi -ApiUrl $Api -Body $body
            $page = Get-ProductsFromResponse -Response $resp
            if ($page.Count -le 0) { break }
            foreach ($svc in $page) {
                $orderId = [string]$svc.orderid
                if ([string]::IsNullOrWhiteSpace($orderId) -or -not $pendingOrders.ContainsKey($orderId)) { continue }
                $order = $pendingOrders[$orderId]
                $fields = Get-CustomFieldNodes -Node $svc
                $clientId = [string]$order.userid
                # Authoritative charity name: the client-record companyname (falls
                # back to the applicant's name), fetched once per client.
                $clientDetails = Get-WhmcsClientDetails -Api $Api -Auth $Auth -ClientId $clientId -Cache $clientCache
                $nameParts = Get-ClientNameParts -Details $clientDetails
                $charity = Get-CharityDisplayName -Fields $fields -CompanyName $nameParts.CompanyName -FallbackName $nameParts.FullName
                # Quality signal: the displayed charity name is literally the
                # applicant's own name (blank/placeholder companyname, or a
                # companyname that just repeats firstname+lastname).
                $companyIsPerson = $false
                if (-not [string]::IsNullOrWhiteSpace($nameParts.FullName) -and
                    $charity.Trim().ToLowerInvariant() -eq $nameParts.FullName.ToLowerInvariant()) {
                    $companyIsPerson = $true
                }
                $apps.Add([pscustomobject]@{
                        orderid             = $orderId
                        ordernum            = [string]$order.ordernum
                        clientid            = $clientId
                        pid                 = [int]$productPid
                        productName         = [string]$svc.name
                        charityName         = $charity
                        companyIsPersonName = $companyIsPerson
                        fields              = $fields
                    })
            }
            $start += $page.Count
            $total = 0
            if ($resp.totalresults) { [void][int]::TryParse($resp.totalresults.ToString(), [ref]$total) }
            if ($total -gt 0 -and $start -ge $total) { break }
        }
    }
    return $apps
}

function Get-WhmcsOrderStatus {
    [OutputType([string])]
    param(
        [Parameter(Mandatory = $true)][string]$Api,
        [Parameter(Mandatory = $true)][hashtable]$Auth,
        [Parameter(Mandatory = $true)][string]$OrderId
    )
    $body = $Auth.Clone()
    $body.action = 'GetOrders'
    $body.id = $OrderId
    $resp = Invoke-WhmcsApi -ApiUrl $Api -Body $body
    foreach ($o in (Get-OrdersFromResponse -Response $resp)) {
        if ([string]$o.id -eq $OrderId) { return [string]$o.status }
    }
    return $null
}

function Get-WhmcsEmailTemplate {
    # Fetch a WHMCS email template (subject + message) via GetEmailTemplates,
    # matched by id first then by name. Returns @{ Subject; Message } or $null when
    # not found / the call fails (the caller falls back to the versioned file).
    param(
        [Parameter(Mandatory = $true)][string]$Api,
        [Parameter(Mandatory = $true)][hashtable]$Auth,
        [Parameter(Mandatory = $true)][int]$TemplateId,
        [Parameter()][string]$TemplateName
    )
    $body = $Auth.Clone()
    $body.action = 'GetEmailTemplates'
    $resp = $null
    try { $resp = Invoke-WhmcsApi -ApiUrl $Api -Body $body }
    catch { Write-Warning "GetEmailTemplates failed: $($_.Exception.Message)"; return $null }
    $nodes = Get-WhmcsListNode -Node $resp.emailtemplates -ChildName 'emailtemplate'
    $match = $null
    foreach ($t in $nodes) {
        if ($t.PSObject.Properties['id'] -and [string]$t.id -eq [string]$TemplateId) { $match = $t; break }
    }
    if (-not $match -and -not [string]::IsNullOrWhiteSpace($TemplateName)) {
        foreach ($t in $nodes) {
            if ($t.PSObject.Properties['name'] -and [string]$t.name -eq $TemplateName) { $match = $t; break }
        }
    }
    if (-not $match) { return $null }
    $subject = if ($match.PSObject.Properties['subject']) { [string]$match.subject } else { '' }
    $message = if ($match.PSObject.Properties['message']) { [string]$match.message } else { '' }
    return [pscustomobject]@{ Subject = $subject; Message = $message }
}

try {
    $api = Resolve-WhmcsApiUrl -ApiUrlParam $ApiUrl
    $creds = Resolve-WhmcsCredentials -IdentifierParam $Identifier -SecretParam $Secret -CredentialsJsonParam $CredentialsJson
    $resolvedAccessKey = Resolve-WhmcsAccessKey -AccessKeyParam $AccessKey
    $auth = New-WhmcsAuthBody -Creds $creds -AccessKey $resolvedAccessKey

    $productPids = @($PreProductId, $FullProductId)

    # Read the live pending onboarding applications (both modes need the ranking;
    # approve additionally uses it to describe what it is accepting).
    $rawApps = Get-PendingOnboardingApplications -Api $api -Auth $auth -ProductPids $productPids -PageSizeInner $PageSize

    # Live legitimacy verification (EIN via ProPublica + GuideStar/Candid link).
    # -SkipEinVerify => zero outbound calls (offline / test). Caches are shared
    # across all apps so a repeated EIN/URL is fetched once.
    if ($SkipEinVerify) {
        Write-Host 'EIN/GuideStar verification: SKIPPED (-SkipEinVerify).'
    }
    else {
        Write-Host "EIN/GuideStar verification: ON (ProPublica base $EinApiBaseUrl)."
    }
    $einCache = @{}
    $urlCache = @{}
    $einFieldIdCache = @{}
    $scored = foreach ($a in $rawApps) {
        $verify = Get-ApplicationVerification -Application $a -SkipEinVerify:$SkipEinVerify `
            -EinBaseUrl $EinApiBaseUrl -EinCache $einCache -UrlCache $urlCache -FieldIdCache $einFieldIdCache
        foreach ($kv in $verify.GetEnumerator()) {
            $a | Add-Member -NotePropertyName $kv.Key -NotePropertyValue $kv.Value -Force
        }
        Get-ApplicationScore -Application $a
    }

    # Segregate each group into correctly-categorized (rankable) vs miscategorized
    # (filed the wrong track -- can NEVER be the group's top pick).
    $groups = [ordered]@{
        "$PreProductId"  = @{ label = "pre-501(c)(3) (pid $PreProductId)"; scored = @() }
        "$FullProductId" = @{ label = "full 501(c)(3) (pid $FullProductId)"; scored = @() }
    }
    foreach ($s in $scored) {
        $k = "$([int]$s.pid)"
        if ($groups.Contains($k)) { $groups[$k].scored = @($groups[$k].scored) + $s }
    }
    foreach ($k in $groups.Keys) {
        $split = Split-ByCategory -ScoredApplications $groups[$k].scored
        $groups[$k].ok = @($split.Ok)
        $groups[$k].mis = @($split.Miscategorized)
        $groups[$k].verifiedBest = Select-VerifiedBest -RankedOkApplications $split.Ok
    }

    function Format-VerifyCell {
        param($It)
        $ein =
        if (-not $It.einChecked) { 'ein n/c' }
        elseif (-not $It.einVerified) { 'ein unverified' }
        elseif ($It.einIs501c3 -eq $true) { 'ein 501c3 ✅' }
        else { "ein sub-$($It.subsectionCode)" }
        $gs = if (-not $It.guidestarChecked) { '' } elseif ($It.guidestarLive) { ', gs live' } else { ', gs down' }
        return "$ein$gs"
    }

    # ------- Ranked report (both modes emit it) -------
    Write-Summary "## WHMCS application triage ($Mode)"
    Write-Summary ''
    $verifyState = if ($SkipEinVerify) { 'OFF (-SkipEinVerify)' } else { 'ON (ProPublica IRS EIN + GuideStar/Candid liveness)' }
    Write-Summary "_Live legitimacy verification: $verifyState._"
    Write-Summary ''
    foreach ($k in $groups.Keys) {
        $g = $groups[$k]
        $ok = @($g.ok)
        $mis = @($g.mis)
        $total = $ok.Count + $mis.Count
        Write-Summary "### $($g.label) - $total pending application(s)"
        Write-Summary ''
        if ($total -eq 0) {
            Write-Summary '_No pending applications in this group._'
            Write-Summary ''
            continue
        }
        if ($ok.Count -eq 0) {
            Write-Summary '_No correctly-categorized applications in this group._'
            Write-Summary ''
        }
        else {
            Write-Summary '| rank | readiness | mission | score | orderid | charity | legal status | verification | top gaps |'
            Write-Summary '| --- | --- | --- | --- | --- | --- | --- | --- | --- |'
            $rank = 0
            foreach ($it in $ok) {
                $rank++
                $charity = ([string]$it.charityName) -replace '\|', '\\|'
                $gaps = (@($it.topGaps) -join ', ') -replace '\|', '\\|'
                if ([string]::IsNullOrWhiteSpace($gaps)) { $gaps = '-' }
                $verifyCell = (Format-VerifyCell -It $it) -replace '\|', '\\|'
                Write-Summary "| $rank | $($it.ffcReadinessScore) | $($it.mission) | $($it.score) | $($it.orderid) | $charity | $($it.legalStatus) | $verifyCell | $gaps |"
            }
            Write-Summary ''
            $top = $ok[0]
            Write-Summary "**Top of group:** order $($top.orderid) - $($top.charityName)"
            Write-Summary ''
            $vb = $g.verifiedBest
            if ($vb) {
                $tag = if ($vb.Verified) { 'EIN-verified' } else { 'unverified (no live-verified EIN in group)' }
                Write-Summary "**Verified best ($tag):** order $($vb.Item.orderid) - $($vb.Item.charityName) (readiness $($vb.Item.ffcReadinessScore) pts, mission $($vb.Item.mission))"
                Write-Summary ''
                Write-Summary "> $($vb.Item.rationale)"
                Write-Summary ''
            }
        }
        if ($mis.Count -gt 0) {
            Write-Summary "#### ⚠️ Miscategorized (filed wrong track) - $($mis.Count) application(s)"
            Write-Summary ''
            Write-Summary '_These filed the wrong onboarding product for their legal status; they are excluded from the group''s top pick. Re-file / move to the correct track before accepting._'
            Write-Summary ''
            Write-Summary '| readiness | mission | score | orderid | charity | legal status | verification | why miscategorized |'
            Write-Summary '| --- | --- | --- | --- | --- | --- | --- | --- |'
            foreach ($it in $mis) {
                $charity = ([string]$it.charityName) -replace '\|', '\\|'
                $why = ([string]$it.categoryMismatchNote) -replace '\|', '\\|'
                if ([string]::IsNullOrWhiteSpace($why)) { $why = 'category mismatch' }
                $verifyCell = (Format-VerifyCell -It $it) -replace '\|', '\\|'
                Write-Summary "| $($it.ffcReadinessScore) | $($it.mission) | $($it.score) | $($it.orderid) | $charity | $($it.legalStatus) | $verifyCell | $why |"
            }
            Write-Summary ''
        }
    }
    Write-Summary "_Ranking key: mission-weighted FFC readiness score (primary), then EIN verification + completeness as tiebreakers. ffcadmin readiness categories NOT derivable from WHMCS onboarding data (excluded, not fabricated): $($script:ReadinessNotDerivable -join '; ')._"
    Write-Summary ''

    # ------- JSON artifact (deterministic) -------
    New-DirectoryForFile -Path $OutputFile
    $report = [pscustomobject]@{
        mode                  = $Mode
        generatedAt           = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
        einVerify             = (-not $SkipEinVerify)
        einApiBase            = $EinApiBaseUrl
        rankingKey            = 'ffcReadinessScore (mission-weighted) primary; einVerified + completeness score tiebreakers'
        readinessNotDerivable = @($script:ReadinessNotDerivable)
        groups                = @(
            foreach ($k in $groups.Keys) {
                $vb = $groups[$k].verifiedBest
                [pscustomobject]@{
                    pid            = [int]$k
                    label          = $groups[$k].label
                    applications   = @($groups[$k].ok)
                    miscategorized = @($groups[$k].mis)
                    verifiedBest   = if ($vb) { [pscustomobject]@{ orderid = [string]$vb.Item.orderid; verified = [bool]$vb.Verified; note = [string]$vb.Note } } else { $null }
                }
            }
        )
    }
    $report | ConvertTo-Json -Depth 12 | Out-File -FilePath $OutputFile -Encoding utf8
    Write-Host "Report written: $OutputFile"

    if ($Mode -eq 'report') {
        exit 0
    }

    # Index the pending onboarding orders we just scored (shared by reconcile and
    # approve for a pre-action summary + confirming an id is a pending onboarding order).
    $byOrder = @{}
    foreach ($s in $scored) { $byOrder[[string]$s.orderid] = $s }

    # ==================== reconcile-report / reconcile modes ====================
    if ($Mode -eq 'reconcile-report' -or $Mode -eq 'reconcile') {
        $plan = Get-ReconciliationPlan -ScoredApplications $scored

        Write-Summary "### Reconcile ($Mode) - duplicate + miscategorized cleanup"
        Write-Summary ''
        Write-Summary '_KEEPER = the single order for the client''s highest application type (full 501(c)(3) pid 33 > pre-501(c)(3) pid 16; ties broken by FFC readiness then completeness). Duplicates and wrong-track (pre-501c3 filings that are full 501(c)(3)) are CANCEL candidates; each cancel-candidate client receives the re-file / duplicate-cleanup email (template 123) with {$prior_answers} filled from that application''s own answers._'
        Write-Summary ''
        $cancelIds = @($plan.CancelCandidates | ForEach-Object { [string]$_.orderid })
        foreach ($client in $plan.Clients) {
            $multi = if (@($client.orders).Count -gt 1) { ' (multiple onboarding orders)' } else { '' }
            Write-Summary "#### client $($client.clientid)$multi"
            Write-Summary ''
            Write-Summary '| disposition | orderid | pid | charity | readiness | reason | email |'
            Write-Summary '| --- | --- | --- | --- | --- | --- | --- |'
            foreach ($o in $client.orders) {
                $charity = ([string]$o.charityName) -replace '\|', '\\|'
                $reason = if ([string]::IsNullOrWhiteSpace($o.reason)) { '-' } else { ([string]$o.reason) -replace '\|', '\\|' }
                $email = if ([string]::IsNullOrWhiteSpace($o.email)) { '-' } else { ([string]$o.email) -replace '\|', '\\|' }
                $disp = if ($o.disposition -eq 'cancel') { '❌ CANCEL' } else { '✅ KEEP' }
                Write-Summary "| $disp | $($o.orderid) | $($o.pid) | $charity | $($o.ffcReadinessScore) | $reason | $email |"
            }
            Write-Summary ''
        }
        Write-Summary "**Cancel candidates ($($cancelIds.Count)):** $(if ($cancelIds.Count -gt 0) { $cancelIds -join ', ' } else { 'none' })"
        Write-Summary ''

        # Persist the reconcile plan alongside the triage report.
        $reconcileFile = ($OutputFile -replace '\.json$', '') + '.reconcile.json'
        [pscustomobject]@{
            mode             = $Mode
            generatedAt      = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
            clients          = @($plan.Clients)
            cancelCandidates = @($plan.CancelCandidates)
        } | ConvertTo-Json -Depth 10 | Out-File -FilePath $reconcileFile -Encoding utf8
        Write-Host "Reconcile plan written: $reconcileFile"

        if ($Mode -eq 'reconcile-report') {
            exit 0
        }

        # -------- reconcile (mutating) -- explicit orderids ONLY --------
        $ids = @(($OrderIds -split ',') | ForEach-Object { $_.Trim() } | Where-Object { $_ })
        if ($ids.Count -eq 0) {
            throw "reconcile mode requires -OrderIds (the explicit comma-separated CANCEL list). Refusing to run without it -- there is no cancel-all; only the listed ids are cancelled. Run reconcile-report first to obtain the cancel candidates."
        }

        # Fetch the live re-file template (id 123); fall back to the versioned file.
        $tmpl = Get-WhmcsEmailTemplate -Api $api -Auth $auth -TemplateId $script:RefileTemplateId -TemplateName $script:RefileTemplateName
        $templateBody = $null
        $templateSubject = $null
        if ($tmpl -and -not [string]::IsNullOrWhiteSpace($tmpl.Message)) {
            $templateBody = [string]$tmpl.Message
            $templateSubject = [string]$tmpl.Subject
            Write-Host "Re-file template: loaded live WHMCS template id $($script:RefileTemplateId)."
        }
        else {
            $fallback = Join-Path $PSScriptRoot '..' 'whmcs' 'email-templates' '123_application_refile.html'
            if (-not (Test-Path $fallback)) { throw "Re-file template id $($script:RefileTemplateId) not found in WHMCS and no versioned fallback at $fallback." }
            $templateBody = Get-Content -Raw -Path $fallback
            Write-Host "Re-file template: WHMCS template unavailable; using versioned fallback $fallback."
        }
        if ([string]::IsNullOrWhiteSpace($templateSubject)) { $templateSubject = 'Action needed: re-file your Free For Charity application' }

        Write-Summary "### Reconcile actions (reconcile mode)"
        Write-Summary ''
        $reconciled = [System.Collections.Generic.List[object]]::new()
        foreach ($id in $ids) {
            $item = $byOrder[$id]
            if ($item) {
                $flag = if (@($cancelIds) -contains $id) { '' } else { ' (NOT a cancel candidate in this run -- proceeding as explicitly requested)' }
                Write-Summary "- **order $id** - $($item.charityName) (client $($item.clientid), pid $($item.pid), readiness $($item.ffcReadinessScore))$flag"
                Write-Host "Pre-cancel: order $id => $($item.rationale)"
            }
            else {
                Write-Summary "- **order $id** - not found among pending onboarding (pid $PreProductId/$FullProductId) applications"
            }

            # Safety re-check: only ever cancel a still-Pending onboarding order in this run.
            $current = Get-WhmcsOrderStatus -Api $api -Auth $auth -OrderId $id
            if ($null -eq $current) {
                Write-Summary "  - SKIP: order $id not found via GetOrders."
                $reconciled.Add([pscustomobject]@{ orderid = $id; result = 'skipped'; reason = 'not-found' }); continue
            }
            if ($current -ne 'Pending') {
                Write-Summary "  - SKIP: order $id is '$current', not Pending."
                $reconciled.Add([pscustomobject]@{ orderid = $id; result = 'skipped'; reason = "already-$($current.ToLowerInvariant())" }); continue
            }
            if (-not $item) {
                Write-Summary "  - SKIP: order $id is Pending but is not a pid $PreProductId/$FullProductId onboarding order in this run."
                $reconciled.Add([pscustomobject]@{ orderid = $id; result = 'skipped'; reason = 'not-onboarding-order' }); continue
            }

            # EMAIL-FIRST: compose + send the re-file email BEFORE cancelling. If the
            # email fails we do NOT cancel -- we never cancel an order silently.
            $emailed = $false
            try {
                $composed = New-RefileEmailBody -TemplateBody $templateBody -Fields $item.fields
                $e = $auth.Clone()
                $e.action = 'SendEmail'
                $e.customtype = 'general'
                $e.id = [string]$item.clientid
                $e.customsubject = $templateSubject
                $e.custommessage = $composed
                [void](Invoke-WhmcsApi -ApiUrl $api -Body $e)
                $emailed = $true
                Write-Summary "  - EMAILED: re-file email (template $($script:RefileTemplateId), {`$prior_answers} filled) sent to client $($item.clientid)."
            }
            catch {
                Write-Summary "  - ⚠️ WARNING: re-file email FAILED for order $id ($($_.Exception.Message)); NOT cancelling (email-first safety)."
                Write-Warning "order ${id}: re-file email failed, cancel skipped: $($_.Exception.Message)"
                $reconciled.Add([pscustomobject]@{ orderid = $id; result = 'skipped'; reason = 'email-failed'; error = "$($_.Exception.Message)" }); continue
            }

            # CANCEL (soft): sets the order status to Cancelled (a preserved record),
            # NOT DeleteOrder. sendemail=false -- the client already got the re-file email.
            $c = $auth.Clone()
            $c.action = 'CancelOrder'
            $c.orderid = $id
            $c.cancelreason = 'FFC triage reconcile: duplicate / wrong-track onboarding order; applicant emailed to re-file'
            $c.sendemail = $false
            [void](Invoke-WhmcsApi -ApiUrl $api -Body $c)
            Write-Summary "  - CANCELLED: order $id (soft Cancelled record; re-file email already sent)."
            $reconciled.Add([pscustomobject]@{ orderid = $id; result = 'cancelled'; emailed = $emailed; clientid = $item.clientid; pid = $item.pid; charity = $item.charityName })
        }

        $reconcileResultFile = ($OutputFile -replace '\.json$', '') + '.reconcile-results.json'
        $reconciled | ConvertTo-Json -Depth 6 | Out-File -FilePath $reconcileResultFile -Encoding utf8
        Write-Host "Reconcile results written: $reconcileResultFile"
        exit 0
    }

    # ==================== approve mode ====================
    $ids = @(($OrderIds -split ',') | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    if ($ids.Count -eq 0) {
        throw "approve mode requires -OrderIds (a comma-separated list of order ids). Refusing to run without an explicit list -- there is no accept-all and no accept-top-N."
    }

    # ($byOrder was indexed above -- shared by reconcile and approve.)

    Write-Summary "### Acceptance (approve mode)"
    Write-Summary ''
    $accepted = [System.Collections.Generic.List[object]]::new()
    $provisionRequests = [System.Collections.Generic.List[object]]::new()
    # Outside the uploaded artifact's glob on purpose: these are the footer
    # inputs, kept in the job only.
    $provisionFile = Join-Path (Split-Path -Parent $OutputFile) 'provision-requests.json'
    New-DirectoryForFile -Path $provisionFile
    '[]' | Out-File -FilePath $provisionFile -Encoding utf8
    $reviewLinkCache = @{}; $reviewGithubCache = @{}
    $adjudicated = Get-LaneAdjudicatedOrders -Path $AdjudicatedOrdersPath
    foreach ($id in $ids) {
        $summaryItem = $byOrder[$id]
        if ($summaryItem) {
            Write-Summary "- **order $id** - $($summaryItem.charityName) (pid $($summaryItem.pid), score $($summaryItem.score))"
            Write-Host "Pre-accept: order $id => $($summaryItem.rationale)"
            # Prominent (non-blocking) warning if this order looks miscategorized or
            # its IRS-registered name differs greatly from the application name.
            if ($summaryItem.categoryMismatch -or $summaryItem.nameMismatch) {
                $flags = @()
                if ($summaryItem.categoryMismatch) { $flags += "MISCATEGORIZED ($($summaryItem.categoryMismatchNote))" }
                if ($summaryItem.nameMismatch) { $flags += "NAME MISMATCH vs IRS ('$($summaryItem.irsName)')" }
                $warn = "  - ⚠️ WARNING: order $id is flagged -- $($flags -join '; '). Proceeding to accept as explicitly requested; verify the track/legitimacy is correct."
                Write-Summary $warn
                Write-Warning "order ${id}: $($flags -join '; ')"
            }
        }
        else {
            Write-Summary "- **order $id** - not found among pending onboarding (pid $PreProductId/$FullProductId) applications"
        }

        # Safety re-check against the live API (never accept a non-Pending order,
        # and only accept ids confirmed as onboarding orders in this run).
        $current = Get-WhmcsOrderStatus -Api $api -Auth $auth -OrderId $id
        if ($null -eq $current) {
            Write-Summary "  - SKIP: order $id not found via GetOrders."
            $accepted.Add([pscustomobject]@{ orderid = $id; result = 'skipped'; reason = 'not-found' })
            continue
        }
        if ($current -ne 'Pending') {
            Write-Summary "  - SKIP: order $id is '$current', not Pending."
            $accepted.Add([pscustomobject]@{ orderid = $id; result = 'skipped'; reason = "already-$($current.ToLowerInvariant())" })
            continue
        }
        if (-not $summaryItem) {
            Write-Summary "  - SKIP: order $id is Pending but is not a pid $PreProductId/$FullProductId onboarding order in this run."
            $accepted.Add([pscustomobject]@{ orderid = $id; result = 'skipped'; reason = 'not-onboarding-order' })
            continue
        }

        # Pre-acceptance completeness review (scripts/charity-lane-completeness.ps1).
        # Blocking: an application that is not complete is never accepted
        # (Clarke, 2026-11-13). The one exception is an order Clarke adjudicated
        # himself, listed in config/charity-lane-adjudicated-orders.json by a
        # merged PR; it is accepted with its gaps recorded and the gap ticket
        # owed in the same pass. The same review
        # runs in 232, so the routine sees NEED_INFO / ESCALATE, not ACCEPT.
        $rawApp = @($rawApps | Where-Object { [string]$_.orderid -eq [string]$id }) | Select-Object -First 1
        if (-not $rawApp) {
            Write-Summary "  - REFUSED: order $id has no application fields in this run, so the completeness review cannot run."
            $accepted.Add([pscustomobject]@{ orderid = $id; result = 'refused'; reason = 'completeness-not-checked'; codes = @('COMPLETENESS_NOT_CHECKED') })
            continue
        }
        $review = Invoke-LaneCompletenessReview -Fields $rawApp.fields -ProductPid ([int]$rawApp.pid) -LinkCache $reviewLinkCache -GithubCache $reviewGithubCache
        $adjudication = $null
        if (@($review.Blocking).Count -gt 0 -and $adjudicated.ContainsKey([string]$id)) {
            $adjudication = $adjudicated[[string]$id]
            Write-Summary "  - ADJUDICATED: order $id has gaps ($((@($review.Blocking) | ForEach-Object { '`' + $_ + '`' }) -join ' ')) and is accepted on Clarke's own decision ($($adjudication.decision), $($adjudication.adjudicatedOn)). Open the onboarding_accepted_gaps ticket now."
        }
        elseif (@($review.Blocking).Count -gt 0) {
            Write-Summary "  - REFUSED: order $id is not complete: $((@($review.Blocking) | ForEach-Object { '`' + $_ + '`' }) -join ' '). Send the onboarding_need_info ticket (or, for an ESCALATE code, have a human open the links); do not accept."
            $accepted.Add([pscustomobject]@{ orderid = $id; result = 'refused'; reason = 'incomplete'; codes = @($review.Blocking) })
            continue
        }
        else {
            Write-Summary "  - Completeness review: pass$(if (@($review.Codes).Count -gt 0) { ' (INFO: ' + (@($review.Codes) -join ', ') + ')' })."
        }

        # $0 "No Payment Required" onboarding order: AcceptOrder does not collect
        # payment. sendemail=true so the charity receives the acceptance email.
        $body = $auth.Clone()
        $body.action = 'AcceptOrder'
        $body.orderid = $id
        $body.sendemail = [bool]$SendEmail
        if ($AutoSetup) { $body.autosetup = $true }
        # AcceptOrder can outlive the gateway: Cloudflare answers 524 after ~120s
        # while WHMCS goes on to complete the accept (orders 875/876, 2026-11-12).
        # Failing the run there leaves an accepted order reported as an error, and
        # an immediate re-read can still say Pending, which invites a second
        # accept. So on ANY call failure, re-read the order's own status for up to
        # ~3 minutes and treat Active as success; anything else re-raises.
        $acceptResult = 'accepted'
        try {
            [void](Invoke-WhmcsApi -ApiUrl $api -Body $body)
        }
        catch {
            $callError = $_
            Write-Summary "  - AcceptOrder call for order $id failed ($($callError.Exception.Message)); re-reading the order before deciding."
            $after = $null
            for ($attempt = 1; $attempt -le 6; $attempt++) {
                Start-Sleep -Seconds 30
                try { $after = Get-WhmcsOrderStatus -Api $api -Auth $auth -OrderId $id } catch { $after = $null }
                if ($after -eq 'Active') { break }
            }
            if ($after -ne 'Active') {
                Write-Summary "  - FAILED: order $id is '$after' after the failed AcceptOrder call. Do NOT re-run approve until the order's status has been checked in WHMCS."
                throw $callError
            }
            $acceptResult = 'accepted-after-timeout'
        }
        Write-Summary "  - ACCEPTED: order $id (sendemail=$SendEmail, autosetup=$AutoSetup, result=$acceptResult)."
        $entry = [pscustomobject]@{ orderid = $id; result = $acceptResult; pid = $summaryItem.pid; charity = $summaryItem.charityName }
        if ($adjudication) {
            $entry.result = "$acceptResult-adjudicated"
            $entry | Add-Member -NotePropertyName codes -NotePropertyValue @($review.Blocking)
            # Get-LaneApplicantFixList returns its array with the unary comma, so wrapping the call in @()
            # would make a one-element array holding a string[] (printed as "System.String[]").
            [string[]]$fixList = Get-LaneApplicantFixList -Codes @($review.Blocking)
            $entry | Add-Member -NotePropertyName fixList -NotePropertyValue $fixList
            $entry | Add-Member -NotePropertyName ticketTemplate -NotePropertyValue 'onboarding_accepted_gaps'
            $entry | Add-Member -NotePropertyName decision -NotePropertyValue ([string]$adjudication.decision)
        }
        # "We build by automation" (Clarke, 2026-11-29): the accept starts the
        # site build. The workflow dispatches 701 from provision-requests.json;
        # only the domain (public) goes into the uploaded accept results.
        $build = Get-AcceptProvisionRequest -Fields $rawApp.fields -ProductPid ([int]$rawApp.pid) -CharityName $summaryItem.charityName
        if ($build.ok) {
            $provisionRequests.Add([ordered]@{ orderid = $id; domain = $build.domain; inputs = $build.inputs })
            # Rewritten after every accept: a later order's failed AcceptOrder
            # rethrows, and the orders already accepted must still get built.
            ConvertTo-Json -InputObject @($provisionRequests) -Depth 6 | Out-File -FilePath $provisionFile -Encoding utf8
            $entry | Add-Member -NotePropertyName buildDomain -NotePropertyValue $build.domain
            if (@($build.dropped).Count -gt 0) {
                Write-Summary "  - BUILD NOTE: left out of the footer because 701 would reject them: $(@($build.dropped) -join ', '). Fix them in the repo's site config."
            }
            Write-Summary "  - BUILD: site build queued for $($build.domain) (701, skip_dns=true, maintainer: $(if ($build.inputs.Contains('technical_poc_github_username')) { '@' + $build.inputs.technical_poc_github_username } else { 'none on the application' }))."
        }
        else {
            $entry | Add-Member -NotePropertyName buildBlocked -NotePropertyValue $build.reason
            Write-Summary "  - BUILD NOT STARTED: order $id has no usable desired domain ($($build.reason)). Find the charity's domain (pipeline Gate 3 step 2) or send onboarding_need_info; do not guess a repo name."
            Write-Output "::warning::Order $id was accepted but its site build was not started: $($build.reason)."
        }
        $accepted.Add($entry)
    }

    ConvertTo-Json -InputObject @($provisionRequests) -Depth 6 | Out-File -FilePath $provisionFile -Encoding utf8
    Write-Host "Provision requests written: $provisionFile ($($provisionRequests.Count))"

    $acceptFile = ($OutputFile -replace '\.json$', '') + '.accept-results.json'
    $accepted | ConvertTo-Json -Depth 6 | Out-File -FilePath $acceptFile -Encoding utf8
    Write-Host "Accept results written: $acceptFile"
    # A refused order fails the run, so a by-hand accept cannot read as done.
    $owed = @($accepted | Where-Object { [string]$_.result -like '*-adjudicated' })
    foreach ($o in $owed) {
        Write-Output "::warning::Order $($o.orderid) was accepted with gaps on Clarke's adjudication. Open the onboarding_accepted_gaps ticket (205) now with the preview URL and: $(@($o.fixList) -join ' ')"
    }
    $refused = @($accepted | Where-Object { $_.result -eq 'refused' })
    if ($refused.Count -gt 0) {
        Write-Output "::error::$($refused.Count) order(s) refused by the pre-acceptance completeness review: $((@($refused) | ForEach-Object { $_.orderid }) -join ', ')."
        exit 1
    }
    exit 0
}
catch {
    Write-Error $_
    exit 1
}
