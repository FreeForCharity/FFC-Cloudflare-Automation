<#
.SYNOPSIS
    Replaces Free For Charity's logo, photos and icons in a charity site's
    public/ folder with neutral placeholder images.

.DESCRIPTION
    Clarke, 2026-12-12: "We can't be leaving our photos, logo, and branding on
    ... We should have an option that when it builds we have a plug image other
    than the free for charity logo and pictures." The FFC templates ship FFC's
    own logo, hero picture, volunteer picture, social-share image and icons;
    a site built from them showed those as the charity's own.

    Every file listed in assets/site-placeholders/manifest.json is replaced by
    the placeholder of the same name ONLY when the site's copy is still
    byte-identical to one of the listed FFC originals (sha256). An image the
    charity has already supplied is never touched, so the script is safe to
    run again and to run across existing FFC-EX repos.

    701's content step calls it for every new site. Returns the replaced
    paths (relative to public/).

.EXAMPLE
    ./scripts/Set-NeutralSitePlaceholders.ps1 -RepoPath ../FFC-EX-example.org
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$RepoPath,
    [string]$PlaceholderDir = (Join-Path $PSScriptRoot '..' 'assets' 'site-placeholders')
)

$ErrorActionPreference = 'Stop'

$manifestPath = Join-Path $PlaceholderDir 'manifest.json'
$manifest = Get-Content -Raw -LiteralPath $manifestPath | ConvertFrom-Json
$publicDir = Join-Path (Resolve-Path -LiteralPath $RepoPath).Path 'public'
$replaced = [System.Collections.Generic.List[string]]::new()

foreach ($entry in $manifest.files.PSObject.Properties) {
    $rel = [string]$entry.Name
    if ($rel -match '(^|[\\/])\.\.([\\/]|$)' -or [System.IO.Path]::IsPathRooted($rel)) {
        throw "manifest.json path '$rel' must be relative to public/ without '..'."
    }
    $target = Join-Path $publicDir $rel
    $source = Join-Path $PlaceholderDir $rel
    if (-not (Test-Path -LiteralPath $source)) { throw "Placeholder missing: $source" }
    if (-not (Test-Path -LiteralPath $target)) { continue }
    $hash = (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash.ToLowerInvariant()
    $ffc = @($entry.Value | ForEach-Object { ([string]$_).ToLowerInvariant() })
    if ($ffc -notcontains $hash) { continue }
    Copy-Item -LiteralPath $source -Destination $target -Force
    $replaced.Add($rel)
}

if ($replaced.Count -gt 0) {
    Write-Host ("Replaced Free For Charity images with neutral placeholders: {0}." -f ($replaced -join ', '))
}
else {
    Write-Host 'No Free For Charity images left to replace.'
}
return $replaced.ToArray()
