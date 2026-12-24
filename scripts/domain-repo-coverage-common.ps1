# Compares domains FFC pays for with FreeForCharity's site repositories.
# Dot-source only. Domain names only: no client, contact or price is read.

function Get-FfcSiteRepoDomain {
    # Domain -> 'live' or 'archived' for every public FFC-EX-/FFC-IN- repository.
    param([string]$Org = 'FreeForCharity')
    $map = @{}
    for ($page = 1; $page -le 20; $page++) {
        $headers = @{ 'User-Agent' = 'ffc-domain-repo-coverage' }
        if ($env:GITHUB_TOKEN) { $headers.Authorization = "Bearer $env:GITHUB_TOKEN" }
        # Assigned first: Invoke-RestMethod emits a JSON array as ONE object.
        $response = Invoke-RestMethod -Uri "https://api.github.com/orgs/$Org/repos?type=public&per_page=100&page=$page" -Headers $headers -TimeoutSec 30
        $repos = @($response | ForEach-Object { $_ })
        foreach ($r in $repos) {
            if ($r.name -match '^FFC-(EX|IN)-(.+\.[a-z]{2,})$') {
                $d = $Matches[2].ToLowerInvariant()
                $state = if ($r.archived) { 'archived' } else { 'live' }
                if ($map[$d] -ne 'live') { $map[$d] = $state }
            }
        }
        if ($repos.Count -lt 100) { break }
    }
    if ($map.Count -le 0) { throw 'GitHub returned no site repositories.' }
    return $map
}

function Get-DomainRepoCoverage {
    # Sorts each paid domain into: repo, sibling (the same name under another
    # ending has one, such as example.org for example.com), archived, or none.
    param(
        [AllowEmptyCollection()][string[]]$Domains = @(),
        [Parameter(Mandatory = $true)][hashtable]$RepoDomains
    )
    $labels = @{}
    foreach ($d in $RepoDomains.Keys) { if ($RepoDomains[$d] -eq 'live') { $labels[($d -split '\.')[0]] = $d } }
    foreach ($d in @($Domains | ForEach-Object { "$_".Trim().ToLowerInvariant() } | Where-Object { $_ } | Sort-Object -Unique)) {
        $state = if ($RepoDomains[$d] -eq 'live') { 'repo' }
        elseif ($labels.ContainsKey(($d -split '\.')[0])) { 'sibling' }
        elseif ($RepoDomains[$d] -eq 'archived') { 'archived' }
        else { 'none' }
        [PSCustomObject]@{ Domain = $d; State = $state }
    }
}

function Write-DomainRepoCoverage {
    param([string]$Source, $Coverage)
    $rows = @($Coverage)
    Write-Host "COVERAGE $Source paid=$($rows.Count) repo=$(@($rows | Where-Object State -EQ 'repo').Count) sibling=$(@($rows | Where-Object State -EQ 'sibling').Count) archived=$(@($rows | Where-Object State -EQ 'archived').Count) none=$(@($rows | Where-Object State -EQ 'none').Count)"
    foreach ($g in 'repo', 'sibling', 'archived', 'none') {
        Write-Host "COVERAGE_$($g.ToUpperInvariant()) $Source $((@($rows | Where-Object State -EQ $g).Domain) -join ' ')"
    }
}
