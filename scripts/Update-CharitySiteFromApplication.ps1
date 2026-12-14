<#
.SYNOPSIS
    Fills an already-built FFC-EX-<domain> site from the charity's application,
    changing only what is still Free For Charity's, a build default, or marked
    "awaiting information". Never overwrites what the charity has put there.

.DESCRIPTION
    Clarke, 2026-12-12: "We need to actually create paths to fix and update the
    sites not just tell them to review something we already reviewed and know is
    wrong." Used two ways:

      - 708 (Website - Refill From Application) runs it over an existing repo
        with the 701 inputs Get-AcceptProvisionRequest builds from the
        application, then opens a PR with the result.
      - 701 runs it right after Apply-WebsiteReactTemplate.ps1 with only
        -SiteJson, so a new site also gets the tagline, description, keywords,
        programs and brand colour the application gave.

    What it fills, each only when the site still holds a template / FFC /
    build-default / pending value:
      - siteConfig: tagline, mission, description, shortDescription, keywords,
        alternateNames, foundingDate (when the key exists), themeColor;
        contactEmail (+ security.txt), phone, addresses, ein, donationUrl,
        volunteerUrl, social; siteConfig.pending is rewritten to what is left.
      - the team (src/data/team.ts), when it is empty, pending, or still FFC's
        sample staff;
      - programs (src/data/programs.ts and the Our Programs section, installed
        on sites made before the template had it);
      - the brand colour, in place of FFC's teal, only when white text on it
        meets WCAG AA (4.5:1);
      - FFC's logo, photos and icons -> neutral placeholders
        (Set-NeutralSitePlaceholders.ps1).
    Not filled: the Candid / GuideStar profile (its seal needs a live check;
    701 does that) and the logo image (a URL in the application is reported,
    not downloaded). Both are listed in the summary.

.PARAMETER InputsPath
    JSON object of 701 inputs (charity_name, footer_email, footer_phone,
    footer_address, footer_ein, social_links, leadership_lines, mission,
    donation_url, volunteer_url, site_json, ...). Optional.

.PARAMETER SiteJson
    The site_json object (tagline, description, shortDescription, keywords,
    programs, brandColor, logoUrl, foundingYear, alternateNames) as a JSON
    string. Overrides inputs.site_json.

.PARAMETER MarkPath
    Optional PNG of the site's own header mark (scripts/capture-header-mark.mjs).
    The tab and app icons are then made from it.

.PARAMETER SummaryPath
    Optional. Writes { changed: [...], skipped: [{ item, reason }], pending: [...] }.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$RepoPath,
    [string]$InputsPath,
    [string]$SiteJson,
    [string]$SummaryPath,
    [string]$MarkPath
)

$ErrorActionPreference = 'Stop'

# Shared helpers (siteConfig parsing, TS string quoting, the team writer) live
# in Apply-WebsiteReactTemplate.ps1, which is a script with mandatory
# parameters and cannot be dot-sourced. Load just its functions.
$applyPath = Join-Path $PSScriptRoot 'Apply-WebsiteReactTemplate.ps1'
$parseErrors = $null
$applyAst = [System.Management.Automation.Language.Parser]::ParseFile($applyPath, [ref]$null, [ref]$parseErrors)
if ($parseErrors -and $parseErrors.Count -gt 0) { throw "Could not parse $applyPath" }
foreach ($fn in $applyAst.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $false)) {
    . ([scriptblock]::Create($fn.Extent.Text))
}
# Add-PendingField (used by Update-TeamData) appends here.
$script:PendingFields = New-Object System.Collections.Generic.List[string]

$repoRoot = (Resolve-Path -LiteralPath $RepoPath).Path
$changed = New-Object System.Collections.Generic.List[string]
$skipped = New-Object System.Collections.Generic.List[object]
function Add-Skip { param([string]$Item, [string]$Reason) $skipped.Add([ordered]@{ item = $Item; reason = $Reason }) }

# ---------------------------------------------------------------- inputs
$inputs = @{}
if ($InputsPath) {
    $raw = Get-Content -LiteralPath $InputsPath -Raw -Encoding utf8 | ConvertFrom-Json
    foreach ($p in $raw.PSObject.Properties) { $inputs[$p.Name] = [string]$p.Value }
}
# Application text that is not real content: WHMCS swaps links it strips for
# "[removed]", and applicants type "to be determined" or paste lorem ipsum.
# Such a value is treated as not given (stocktonbrainboosters, 2026-12-14).
function Get-CleanAppText {
    param([AllowNull()][string]$Value)
    if ($null -eq $Value) { return '' }
    # A sentence that ENDS on "[removed]" lost its object ("email [removed].",
    # "reach the board at: [removed]"), so the whole sentence goes; a mid-sentence
    # "[removed]" is just dropped (stocktonbrainboosters PR 14, 2026-12-14).
    $sentences = [regex]::Split($Value, '(?<=[.!?])\s+') | Where-Object { $_ -notmatch '\[removed\][\s.!?:;,)]*$' }
    $v = (($sentences -join ' ') -replace '\s*\[removed\]\s*', ' ' -replace '[ \t]{2,}', ' ').Trim()
    if ($v -match '(?i)lorem ipsum|dolor sit amet') { return '' }
    if ($v -match '(?i)^(tbd|t\.b\.d\.?|to be determined|to be decided|n/?a|none|null|test|coming soon)[.!]?$') { return '' }
    # "Program 2 is to be determined", "Coming soon - TBD": a placeholder sentence, not content
    if ($v.Length -le 80 -and $v -match '(?i)\b(is|are|will be)\s+(to be determined|to be decided|tbd|coming soon|announced later)\b|\b(tbd|to be determined)[.!]?$') { return '' }
    return $v
}
$in = { param($k) if ($inputs.ContainsKey($k)) { Get-CleanAppText ([string]$inputs[$k]) } else { '' } }
if (-not $SiteJson -and $inputs.ContainsKey('site_json')) { $SiteJson = ([string]$inputs['site_json']).Trim() }  # raw JSON: cleaned per value below
$site = $null
if ($SiteJson) { $site = $SiteJson | ConvertFrom-Json }
$siteValue = {
    param($k)
    if ($null -eq $site) { return $null }
    $prop = $site.PSObject.Properties[$k]
    if ($null -eq $prop) { return $null }
    if ($prop.Value -is [string]) { return (Get-CleanAppText $prop.Value) }
    return $prop.Value
}

# FFC's own identity, in any field: an older build left these in place.
$script:FfcPattern = '(?i)free\s*for\s*charity|freeforcharity|46-2471893|5202228104|520\) 222-8104|Wake Forrest Road|clarkemoyer'
# The template's sample team: FFC's own staff.
$script:FfcTeamNames = @('Clarke Moyer', 'Chris Rae', 'Tyler Carlotto', 'Brennan Darling', 'Rebecca Cook')

function Get-ConfigRaw {
    param([string]$Text, [string]$Key)
    $props = Get-SiteConfigProperties -Source $Text
    if (-not $props.ContainsKey($Key)) { return $null }
    $span = $props[$Key]
    return $Text.Substring($span.Start, $span.End - $span.Start).Trim()
}

function ConvertFrom-TsStringLiteral {
    # A single TS string literal -> its value; anything else -> $null.
    param([AllowNull()][string]$Raw)
    if ($null -eq $Raw) { return $null }
    $m = [regex]::Match($Raw, "^(['""])(?<v>(?:\\.|(?!\1).)*)\1$", 'Singleline')
    if (-not $m.Success) { return $null }
    return [regex]::Replace($m.Groups['v'].Value, '\\(.)', '$1')
}

function Get-TsStringList {
    # Every string literal inside a TS array literal, in order.
    param([AllowNull()][string]$Raw)
    if (-not $Raw) { return @() }
    return @([regex]::Matches($Raw, "'((?:\\.|[^'\\])*)'|""((?:\\.|[^""\\])*)""") | ForEach-Object {
            $v = if ($_.Groups[1].Success) { $_.Groups[1].Value } else { $_.Groups[2].Value }
            [regex]::Replace($v, '\\(.)', '$1')
        })
}

function ConvertTo-TsStringArray {
    param([string[]]$Items)
    return '[' + ((@($Items) | ForEach-Object { ConvertTo-TsString $_ }) -join ', ') + ']'
}

function Test-Unset {
    # True when a siteConfig string is empty, FFC's, or one of $Defaults.
    param([AllowNull()][string]$Value, [string[]]$Defaults = @())
    if ([string]::IsNullOrWhiteSpace($Value)) { return $true }
    if ($Value -match $script:FfcPattern) { return $true }
    foreach ($d in $Defaults) { if ($d -and $Value.Trim() -eq $d.Trim()) { return $true } }
    return $false
}

function Get-ContrastWithWhite {
    param([string]$Hex)
    $h = $Hex.TrimStart('#')
    $lin = foreach ($i in 0, 2, 4) {
        $c = [Convert]::ToInt32($h.Substring($i, 2), 16) / 255.0
        if ($c -le 0.03928) { $c / 12.92 } else { [Math]::Pow(($c + 0.055) / 1.055, 2.4) }
    }
    $l = 0.2126 * $lin[0] + 0.7152 * $lin[1] + 0.0722 * $lin[2]
    return 1.05 / ($l + 0.05)
}

# A darker shade of a #RRGGBB colour (Amount 0..1 toward black).
function Get-ShadeHex {
    param([string]$Hex, [double]$Amount = 0.35)
    $h = $Hex.TrimStart('#')
    $parts = foreach ($i in 0, 2, 4) { '{0:X2}' -f [int][Math]::Round([Convert]::ToInt32($h.Substring($i, 2), 16) * (1 - $Amount)) }
    return '#' + ($parts -join '')
}

# ---------------------------------------------------------------- siteConfig
$configFile = Join-Path $repoRoot 'src/lib/site.config.ts'
$hasConfig = Test-Path -LiteralPath $configFile
$pending = @()
$teamPendingBefore = $false
if (-not $hasConfig) {
    Add-Skip 'siteConfig' 'no src/lib/site.config.ts (not a config-driven template site)'
}
elseif ((ConvertFrom-TsStringLiteral (Get-ConfigRaw (Get-Content -LiteralPath $configFile -Raw -Encoding utf8) 'name')) -match $script:FfcPattern) {
    # Still Free For Charity's own full template (its name, team, pages): filling
    # fields would put the charity's EIN and contacts under FFC's name
    # ("Free For Charity EIN: 33-..."), so change nothing. Rebuild it with 701.
    Add-Skip 'site' 'it is still Free For Charity''s full template site (FFC''s name, team and pages); it needs a rebuild with 701, not a field fill'
    if ($SummaryPath) {
        [ordered]@{ changed = @(); skipped = $skipped.ToArray(); pending = @() } | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $SummaryPath -Encoding utf8
    }
    Write-Host 'Not changed: the site is still Free For Charity''s full template; rebuild it with 701.'
    return
}
else {
    $text = Get-Content -LiteralPath $configFile -Raw -Encoding utf8
    $name = ConvertFrom-TsStringLiteral (Get-ConfigRaw $text 'name')
    if (-not $name) { $name = & $in 'charity_name' }
    $pending = @(Get-TsStringList (Get-ConfigRaw $text 'pending'))
    $teamPendingBefore = $pending -contains 'team'
    $pendingSet = [System.Collections.Generic.List[string]]::new()
    foreach ($p in $pending) { $pendingSet.Add($p) }
    $clearPending = { param($f) [void]$pendingSet.Remove($f) }

    $setString = {
        param([string]$Key, [string]$Value, [string]$Label)
        $script:text = Set-SiteConfigValue -Source $script:text -Key $Key -ValueTs (ConvertTo-TsString $Value) -Optional
        $changed.Add($Label)
    }
    # Set-SiteConfigValue works on $text; keep one copy in script scope.
    $script:text = $text

    $currentMission = ConvertFrom-TsStringLiteral (Get-ConfigRaw $script:text 'mission')
    $appMission = (& $in 'mission') -replace "`r`n|`r|`n", ' '
    if ($appMission -and (Test-Unset $currentMission @("$name is a nonprofit organization."))) {
        & $setString 'mission' $appMission 'mission'
        $currentMission = $appMission
    }

    $tagline = [string](& $siteValue 'tagline')
    $currentTagline = ConvertFrom-TsStringLiteral (Get-ConfigRaw $script:text 'tagline')
    if ($tagline) {
        if (Test-Unset $currentTagline @('Nonprofit Organization', 'Reduce Costs, Increase Impact')) { & $setString 'tagline' $tagline 'tagline' }
        else { Add-Skip 'tagline' 'the site already has its own tagline' }
    }

    $description = [string](& $siteValue 'description')
    $currentDescription = ConvertFrom-TsStringLiteral (Get-ConfigRaw $script:text 'description')
    $descDefaults = @($currentMission, "$currentMission Learn about $name, our team, and how to support our work.")
    if ($description) {
        if (Test-Unset $currentDescription $descDefaults) { & $setString 'description' $description 'description' }
        else { Add-Skip 'description' 'the site already has its own description' }
    }
    $short = [string](& $siteValue 'shortDescription')
    if ($short) {
        $currentShort = ConvertFrom-TsStringLiteral (Get-ConfigRaw $script:text 'shortDescription')
        if (Test-Unset $currentShort @($currentMission)) { & $setString 'shortDescription' $short 'short description' }
        else { Add-Skip 'short description' 'the site already has its own' }
    }

    $keywords = @(& $siteValue 'keywords' | Where-Object { $_ })
    if ($keywords.Count -gt 0) {
        $currentKeywords = @(Get-TsStringList (Get-ConfigRaw $script:text 'keywords'))
        $buildDefault = @('nonprofit', 'charity', 'donate', 'volunteer', $name)
        $isDefault = ($currentKeywords.Count -eq 0) -or ($currentKeywords -contains 'free hosting') -or
        ($null -eq (Compare-Object $currentKeywords $buildDefault -SyncWindow 0))
        if ($isDefault) {
            $kw = [System.Collections.Generic.List[string]]::new()
            foreach ($k in @('nonprofit', $name) + $keywords) {
                if ($k -and -not ($kw | Where-Object { $_ -ieq $k })) { $kw.Add($k) }
            }
            $script:text = Set-SiteConfigValue -Source $script:text -Key 'keywords' -ValueTs (ConvertTo-TsStringArray $kw.ToArray()) -Optional
            $changed.Add('SEO keywords')
        }
        else { Add-Skip 'SEO keywords' 'the site already has its own' }
    }

    $altNames = @(& $siteValue 'alternateNames' | Where-Object { $_ })
    if ($altNames.Count -gt 0) {
        $rawAlt = Get-ConfigRaw $script:text 'alternateNames'
        if ($null -eq $rawAlt) { Add-Skip 'other names' 'this site version has no alternateNames setting' }
        elseif (@(Get-TsStringList $rawAlt).Count -eq 0 -or $rawAlt -match $script:FfcPattern) {
            $script:text = Set-SiteConfigValue -Source $script:text -Key 'alternateNames' -ValueTs (ConvertTo-TsStringArray $altNames)
            $changed.Add('other names')
        }
    }
    $year = [string](& $siteValue 'foundingYear')
    if ($year) {
        $rawYear = Get-ConfigRaw $script:text 'foundingDate'
        $currentYear = ConvertFrom-TsStringLiteral $rawYear
        if ($null -eq $rawYear) { Add-Skip 'founding year' 'the build removed the founding date setting; add it by hand if wanted' }
        elseif (Test-Unset $currentYear @('2014')) { & $setString 'foundingDate' $year 'founding year' }
    }

    # ---- footer-standard fields: pending, empty or still FFC's
    $needs = {
        param([string]$Field, [string]$Key)
        if ($pendingSet.Contains($Field)) { return $true }
        $raw = Get-ConfigRaw $script:text $Key
        if ($null -eq $raw) { return $false }
        return ($raw -match $script:FfcPattern)
    }

    $email = & $in 'footer_email'
    if ($email -and (& $needs 'email' 'contactEmail')) {
        & $setString 'contactEmail' $email 'contact email'
        Update-SecurityTxtContact -RepoRoot $repoRoot -Email $email
        & $clearPending 'email'
    }
    $phone = & $in 'footer_phone'
    if ($phone -and (Get-TelDigits -Phone $phone) -and (& $needs 'phone' 'phone')) {
        $phoneTs = '{ display: ' + (ConvertTo-TsString $phone) + ', tel: ' + (ConvertTo-TsString (Get-PublishedTel -Phone $phone)) + ' }'
        $script:text = Set-SiteConfigValue -Source $script:text -Key 'phone' -ValueTs $phoneTs
        $changed.Add('phone'); & $clearPending 'phone'
    }
    $address = & $in 'footer_address'
    $addrLines = @(Split-AddressLine -Address $address)
    if ($addrLines.Count -gt 0 -and (& $needs 'address' 'addresses')) {
        $mapUrl = 'https://www.google.com/maps/search/?api=1&query=' + (Convert-AddressToMapsQuery -Address ($addrLines -join ' '))
        $linesTs = ($addrLines | ForEach-Object { ConvertTo-TsString $_ }) -join ', '
        $addressesTs = "[`n    {`n      label: 'Main Address',`n      lines: [$linesTs],`n      mapUrl: $(ConvertTo-TsString $mapUrl),`n    },`n  ]"
        $script:text = Set-SiteConfigValue -Source $script:text -Key 'addresses' -ValueTs $addressesTs
        $changed.Add('address'); & $clearPending 'address'
    }
    $ein = & $in 'footer_ein'
    if ($ein -and (& $needs 'ein' 'ein')) {
        & $setString 'ein' $ein 'EIN'; & $clearPending 'ein'
    }
    foreach ($pair in @(@('donationUrl', 'donation_url', 'donate link'), @('volunteerUrl', 'volunteer_url', 'volunteer link'))) {
        $url = & $in $pair[1]
        if ($url -notmatch '^https://\S+$') { continue }
        $current = ConvertFrom-TsStringLiteral (Get-ConfigRaw $script:text $pair[0])
        if ($pendingSet.Contains($pair[0]) -or (Test-Unset $current)) {
            & $setString $pair[0] $url $pair[2]; & $clearPending $pair[0]
        }
        else { Add-Skip $pair[2] 'the site already has its own' }
    }
    $socialLines = @((& $in 'social_links') -split "`r?`n" | Where-Object { $_.Trim() })
    # Get-SocialEntries returns its list as ONE object (`return , $list`); unroll it,
    # or an empty list counts as one entry and writes [{ label: '', href: '' }].
    $socialEntries = @((Get-SocialEntries -Social $socialLines) | Where-Object { $_ -and $_.Href })
    if ($socialEntries.Count -gt 0 -and (& $needs 'social' 'social')) {
        $socialTs = "[`n" + (($socialEntries | ForEach-Object {
                    "    { label: $(ConvertTo-TsString $_.Label), href: $(ConvertTo-TsString $_.Href) },"
                }) -join "`n") + "`n  ]"
        $script:text = Set-SiteConfigValue -Source $script:text -Key 'social' -ValueTs $socialTs
        $changed.Add('social links'); & $clearPending 'social'
    }
    if ($pendingSet.Contains('guidestar')) {
        Add-Skip 'Candid / GuideStar profile' 'needs the seal check that the site build runs; set it in site.config.ts'
    }

    Write-LfFile -Path $configFile -Text $script:text
    $text = $script:text
}

# ---------------------------------------------------------------- team
$teamFile = Join-Path $repoRoot 'src/data/team.ts'
$leaders = @((& $in 'leadership_lines') -split "`r?`n" | Where-Object { $_.Trim() })
if ($leaders.Count -gt 0) {
    if (-not (Test-Path -LiteralPath $teamFile)) {
        Add-Skip 'team' 'no src/data/team.ts on this site'
    }
    else {
        $teamText = Get-Content -LiteralPath $teamFile -Raw -Encoding utf8
        $memberCount = ([regex]::Matches($teamText, "(?m)^import\s+\w+\s+from\s+'\./team/[^']+\.json'")).Count
        $names = @(Get-ChildItem -LiteralPath (Join-Path $repoRoot 'src/data/team') -Filter '*.json' -ErrorAction SilentlyContinue |
                ForEach-Object { try { [string](Get-Content -LiteralPath $_.FullName -Raw | ConvertFrom-Json).name } catch { '' } })
        $isFfcTeam = @($names | Where-Object { $script:FfcTeamNames -contains $_ }).Count -gt 0
        if ($memberCount -eq 0 -or $teamPendingBefore -or $isFfcTeam) {
            # git keeps no empty folder, so a site built with no team has none.
            New-Item -ItemType Directory -Force -Path (Join-Path $repoRoot 'src/data/team') | Out-Null
            Update-TeamData -RepoRoot $repoRoot -LeadershipLines $leaders
            if ($script:PendingFields -notcontains 'team') {
                $changed.Add("team ($($leaders.Count) people)")
                if ($hasConfig) { & $clearPending 'team' }
            }
        }
        else { Add-Skip 'team' "the site already lists its own team ($memberCount people)" }
    }
}

if ($hasConfig) {
    $remaining = @($pendingSet)
    if ((@($pending) -join ',') -ne ($remaining -join ',')) {
        [void](Update-SiteConfigPending -ConfigFile $configFile -Pending $remaining)
    }
    $pending = $remaining
}

# ---------------------------------------------------------------- programs
$programs = @(& $siteValue 'programs' | Where-Object { $_ -and (Get-CleanAppText ([string]$_.title)) } | ForEach-Object {
        [pscustomobject]@{ title = (Get-CleanAppText ([string]$_.title)); description = (Get-CleanAppText ([string]$_.description)) }
    } | Where-Object { $_.description -or $_.title -notmatch '(?i)^program \d+$' })
if ($programs.Count -gt 0) {
    $programsFile = Join-Path $repoRoot 'src/data/programs.ts'
    $homeFile = Join-Path $repoRoot 'src/app/home-page/index.tsx'
    $visibilityFile = Join-Path $repoRoot 'src/lib/section-visibility.ts'
    $entriesTs = ($programs | ForEach-Object {
            "  {`n    title: $(ConvertTo-TsString $_.title),`n    description: $(ConvertTo-TsString ([string]$_.description)),`n  },"
        }) -join "`n"
    $listTs = "export const programs: Program[] = [`n$entriesTs`n]"
    $emptyRe = '(?m)^export const programs: Program\[\]\s*=\s*\[\s*\]'
    if (Test-Path -LiteralPath $programsFile) {
        $pt = Get-Content -LiteralPath $programsFile -Raw -Encoding utf8
        if ([regex]::IsMatch($pt, $emptyRe)) {
            Write-LfFile -Path $programsFile -Text ([regex]::Replace($pt, $emptyRe, { param($m) $listTs }))
            $changed.Add("programs ($($programs.Count))")
        }
        else { Add-Skip 'programs' 'the site already lists its own programs' }
    }
    elseif ((Test-Path -LiteralPath $homeFile) -and (Test-Path -LiteralPath $visibilityFile) -and
        ((Get-Content -LiteralPath $visibilityFile -Raw) -match 'export function programsSectionVisible\(')) {
        # A site made before the template had the section: install it.
        $assets = Join-Path $PSScriptRoot '..' 'assets' 'site-programs'
        $componentDir = Join-Path $repoRoot 'src/components/home-page/Charity-Programs'
        New-Item -ItemType Directory -Force -Path $componentDir | Out-Null
        Copy-Item -LiteralPath (Join-Path $assets 'Charity-Programs.tsx') -Destination (Join-Path $componentDir 'index.tsx') -Force
        $dataText = (Get-Content -LiteralPath (Join-Path $assets 'programs.ts') -Raw -Encoding utf8)
        Write-LfFile -Path $programsFile -Text ([regex]::Replace($dataText, $emptyRe, { param($m) $listTs }))

        $vt = Get-Content -LiteralPath $visibilityFile -Raw -Encoding utf8
        if ($vt -notmatch 'charityProgramsSectionVisible') {
            $lastVisImport = [regex]::Matches($vt, "(?m)^(?:import [^\n]*|\} from [^\n]*)\n") | Select-Object -Last 1
            $at = if ($lastVisImport) { $lastVisImport.Index + $lastVisImport.Length } else { 0 }
            $vt = $vt.Substring(0, $at) + "import { configuredPrograms } from '@/data/programs'`n" + $vt.Substring($at)
            $vt = $vt.TrimEnd() + "`n`n" + (Get-Content -LiteralPath (Join-Path $assets 'section-visibility.ts.txt') -Raw -Encoding utf8).TrimEnd() + "`n"
            Write-LfFile -Path $visibilityFile -Text $vt
        }
        $ht = Get-Content -LiteralPath $homeFile -Raw -Encoding utf8
        if ($ht -notmatch 'Charity-Programs') {
            $ht = [regex]::Replace($ht, "(?m)^(import Mission from [^\n]+\n)", { param($m) $m.Groups[1].Value + "import CharityPrograms from '@/components/home-page/Charity-Programs'`n" })
            $ht = [regex]::Replace($ht, '(?m)^(\s*)<Mission />\r?\n', { param($m) $m.Value + $m.Groups[1].Value + "<CharityPrograms />`n" })
            Write-LfFile -Path $homeFile -Text $ht
        }
        # Header / footer / hero link to #programs when either block shows.
        foreach ($rel in @('src/components/header/index.tsx', 'src/components/footer/index.tsx', 'src/components/home-page/Hero/index.tsx')) {
            $f = Join-Path $repoRoot $rel
            if (-not (Test-Path -LiteralPath $f)) { continue }
            $t = Get-Content -LiteralPath $f -Raw -Encoding utf8
            $t2 = [regex]::Replace($t, '\bprogramsSectionVisible\b', 'anyProgramsSectionVisible')
            if ($t2 -ne $t) { Write-LfFile -Path $f -Text $t2 }
        }
        # The FFC-programs tests assume the charity has none (see the template).
        $mock = "`n// These tests are about Free For Charity's own programs block. Pin the`n// charity's own list (src/data/programs.ts) empty so a site that fills it in`n// keeps these assertions true.`njest.mock('@/data/programs', () => ({ programs: [], configuredPrograms: [] }))`n"
        foreach ($rel in @('__tests__/components/nav-visibility.test.tsx', '__tests__/components/home-page/Hero.test.tsx')) {
            $f = Join-Path $repoRoot $rel
            if (-not (Test-Path -LiteralPath $f)) { continue }
            $t = Get-Content -LiteralPath $f -Raw -Encoding utf8
            if ($t -match "jest\.mock\('@/data/programs'") { continue }
            $lastImport = [regex]::Matches($t, "(?m)^(?:import [^\n]*|\} from [^\n]*)\n") | Select-Object -Last 1
            if ($lastImport) {
                $at = $lastImport.Index + $lastImport.Length
                Write-LfFile -Path $f -Text ($t.Substring(0, $at) + $mock + $t.Substring($at))
            }
        }
        $changed.Add("programs ($($programs.Count), new Our Programs section)")
    }
    else { Add-Skip 'programs' 'this site has no home-page sections to add Our Programs to' }
}

# ---------------------------------------------------------------- brand colour
$brand = [string](& $siteValue 'brandColor')
if ($brand) {
    if ($brand -notmatch '^#[0-9A-Fa-f]{6}$') { Add-Skip 'brand colour' "not a 6-digit hex colour ($brand)" }
    else {
        $ratio = Get-ContrastWithWhite $brand
        # FFC's teals (the hero's base layer is #2E6F8E); the hero's orange
        # band (#E4731E) becomes a darker shade of the brand colour, so no FFC
        # colour is left in the hero (ritualaztecainc, 2026-12-14).
        $ffcTeal = '(?i)#2B627B|#2A6682|#2E6F8E'
        $srcDir = Join-Path $repoRoot 'src'
        $files = @(Get-ChildItem -LiteralPath $srcDir -Recurse -File -Include '*.ts', '*.tsx', '*.css' -ErrorAction SilentlyContinue |
                Where-Object { (Get-Content -LiteralPath $_.FullName -Raw) -match $ffcTeal })
        if ($files.Count -eq 0) { Add-Skip 'brand colour' 'the site no longer uses FFC''s teal (its own colours are in place)' }
        elseif ($ratio -lt 4.5) {
            Add-Skip 'brand colour' ("{0} is too light for white text ({1:N1}:1, AA needs 4.5:1); FFC's teal is kept, pick a darker shade" -f $brand, $ratio)
        }
        else {
            foreach ($f in $files) {
                $t = Get-Content -LiteralPath $f.FullName -Raw -Encoding utf8
                # prettier lower-cases hex colours in CSS, so write them that way
                # there or format:check fails (btsscv, james3atheart, 2026-12-14)
                $isCss = $f.Extension -eq '.css'
                $hex = if ($isCss) { $brand.ToLowerInvariant() } else { $brand.ToUpperInvariant() }
                $shadeHex = Get-ShadeHex $brand 0.35
                if ($isCss) { $shadeHex = $shadeHex.ToLowerInvariant() }
                $t = [regex]::Replace($t, $ffcTeal, $hex)
                $t = [regex]::Replace($t, '(?i)#E4731E', $shadeHex)
                Write-LfFile -Path $f.FullName -Text $t
            }
            if ($hasConfig) {
                $ct = Get-Content -LiteralPath $configFile -Raw -Encoding utf8
                $theme = ConvertFrom-TsStringLiteral (Get-ConfigRaw $ct 'themeColor')
                if ($null -ne $theme -and $theme -in @('#ffffff', '#FFFFFF', '#2B627B', '#2A6682', '#2a6682', '#2b627b')) {
                    Write-LfFile -Path $configFile -Text (Set-SiteConfigValue -Source $ct -Key 'themeColor' -ValueTs (ConvertTo-TsString $brand.ToUpperInvariant()))
                }
            }
            $changed.Add("brand colour $($brand.ToUpperInvariant()) in place of FFC's teal ($($files.Count) files)")
        }
    }
}

$logo = [string](& $siteValue 'logoUrl')
if ($logo) { Add-Skip 'logo' "the application links a logo ($logo); it is not downloaded automatically" }

# ---------------------------------------------------------------- images
$replaced = @(& (Join-Path $PSScriptRoot 'Set-NeutralSitePlaceholders.ps1') -RepoPath $repoRoot)

# The charity's own clean images in place of the neutral ones (Clarke,
# 2026-12-13: "a very clean replacement for each site and they can also relate
# to the charity"): a monogram + name logo in its colour, icons from its own
# header mark when -MarkPath gives one, and section images themed on its
# mission. Only files still FFC's or still the neutral placeholders change.
$branded = 0
$brandNote = ''
$cfgText = if (Test-Path -LiteralPath $configFile) { Get-Content -LiteralPath $configFile -Raw -Encoding utf8 } else { '' }
$charityName = if ($cfgText) { ConvertFrom-TsStringLiteral (Get-ConfigRaw $cfgText 'name') } else { $null }
# A site whose config has no name (or no config: Footer-only and copied sites)
# is named by its own live header: capture-header-mark.mjs writes the logo's
# alt text or the page title beside the mark (legioninthewoods,
# mitchellnchistory, freedomrisingusa, 2026-12-14).
$markInfo = $null
if ($MarkPath -and (Test-Path -LiteralPath "$MarkPath.json")) {
    try { $markInfo = Get-Content -LiteralPath "$MarkPath.json" -Raw -Encoding utf8 | ConvertFrom-Json } catch { $markInfo = $null }
}
$nameFromHeader = $false
if ((-not $charityName -or $charityName -match $script:FfcPattern) -and $markInfo -and $markInfo.name -and [string]$markInfo.name -notmatch $script:FfcPattern) {
    $charityName = [string]$markInfo.name
    $nameFromHeader = $true
}
if (-not $charityName -or $charityName -match $script:FfcPattern) {
    Add-Skip 'branded images' 'the site config does not hold the charity''s name yet, so the neutral placeholders are used'
}
elseif (-not (Get-Command python3 -ErrorAction SilentlyContinue) -and -not (Get-Command python -ErrorAction SilentlyContinue)) {
    Add-Skip 'branded images' 'Python is not available here to draw them; the neutral placeholders are used'
}
else {
    $py = if (Get-Command python3 -ErrorAction SilentlyContinue) { 'python3' } else { 'python' }
    $missionText = if ($cfgText) { ConvertFrom-TsStringLiteral (Get-ConfigRaw $cfgText 'mission') } else { '' }
    if (-not $missionText -and $markInfo -and $markInfo.description) { $missionText = [string]$markInfo.description }
    $colour = [string](& $siteValue 'brandColor')
    if ($colour -notmatch '^#[0-9A-Fa-f]{6}$' -and $cfgText) {
        $theme = ConvertFrom-TsStringLiteral (Get-ConfigRaw $cfgText 'themeColor')
        $colour = if ($theme -match '^#[0-9A-Fa-f]{6}$' -and $theme -notmatch '(?i)^#(ffffff|2B627B|2A6682)$') { $theme } else { '' }
    }
    if ($colour -notmatch '^#[0-9A-Fa-f]{6}$') { $colour = '' }  # the generator then takes it from the header mark, or the name
    $genArgs = @((Join-Path $PSScriptRoot 'generate-charity-brand-images.py'), '--public', (Join-Path $repoRoot 'public'),
        '--name', $charityName, '--color', $colour, '--mission', [string]$missionText)
    if ($MarkPath -and (Test-Path -LiteralPath $MarkPath)) { $genArgs += @('--mark', $MarkPath) }
    $genOut = @(& $py @genArgs 2>&1)
    if ($LASTEXITCODE -ne 0) {
        Add-Skip 'branded images' ("drawing them failed: {0}" -f (($genOut | Select-Object -Last 1) -join ''))
    }
    else {
        $m = [regex]::Match(($genOut -join "`n"), '(?m)^(\d+) file\(s\) written')
        if ($m.Success) { $branded = [int]$m.Groups[1].Value }
        $first = $genOut | Where-Object { $_ -match '^\S+: .+ \((#[0-9A-F]{6}), (\w+), ' } | Select-Object -First 1
        if ($first -and $first -match '\((#[0-9A-F]{6}), (\w+), ') { $brandNote = " (colour $($Matches[1]), $($Matches[2]) symbol$(if ($genOut -match '^icons: header mark') { ', icons from its header mark' })$(if ($genOut -match '^logo: header mark') { ', logo from its header' })$(if ($nameFromHeader) { ", name '$charityName' from its header" }))" }
    }
}
if ($branded -gt 0) { $changed.Add("the charity's own logo, icons and images in place of FFC's$brandNote ($branded files)") }
elseif ($replaced.Count -gt 0) { $changed.Add("neutral placeholder images in place of FFC's ($($replaced.Count) files)") }

# ---------------------------------------------------------------- tidy up
if ($changed.Count -gt 0) {
    $formatPaths = @('src/lib/site.config.ts', 'src/data/team.ts', 'src/data/team', 'src/data/programs.ts',
        'src/components/home-page/Charity-Programs', 'src/app/home-page/index.tsx', 'src/lib/section-visibility.ts',
        'src/components/header/index.tsx', 'src/components/footer/index.tsx', 'src/components/home-page/Hero/index.tsx',
        '__tests__/components/nav-visibility.test.tsx', '__tests__/components/home-page/Hero.test.tsx') |
        Where-Object { Test-Path -LiteralPath (Join-Path $repoRoot $_) }
    if (@($formatPaths).Count -gt 0) { Invoke-RepoPrettier -RepoRoot $repoRoot -Paths @($formatPaths) }  # a copied static site has none

    # public/site-profile.json is generated from site.config at build time and
    # committed; until it is regenerated it still names Free For Charity.
    $profileScript = Join-Path $repoRoot 'scripts/generate-site-profile.cjs'
    if (Test-Path -LiteralPath $profileScript) {
        Push-Location $repoRoot
        try {
            & node $profileScript 2>&1 | Out-Null
            if ($LASTEXITCODE -ne 0) { Add-Skip 'site profile' 'public/site-profile.json could not be regenerated here; the site build does it' }
        }
        catch { Add-Skip 'site profile' 'node is not available to regenerate public/site-profile.json' }
        finally { Pop-Location }
    }
}

if ($SummaryPath) {
    [ordered]@{ changed = $changed.ToArray(); skipped = $skipped.ToArray(); pending = [string[]]@($pending) } |
        ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $SummaryPath -Encoding utf8
}
Write-Host ("Filled from the application: {0}" -f $(if ($changed.Count) { $changed -join '; ' } else { 'nothing' }))
foreach ($s in $skipped) { Write-Host "Not changed: $($s.item) -- $($s.reason)" }
