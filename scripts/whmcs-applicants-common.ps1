# Matches accepted applicants to site repositories and support conversations.
# Dot-source only. Callers log totals: never a name, domain, id or message.

function Get-HostnameList {
    # Hostnames in a free-text application answer, without social, donation,
    # directory and mailbox sites.
    param([AllowNull()][AllowEmptyString()][string]$Text)
    $skip = '(^|\.)(facebook|linkedin|instagram|twitter|x|youtube|tiktok|guidestar|candid|gmail|yahoo|outlook|hotmail|aol|icloud|google|zeffy|idealist|techsoup|paypal|godaddy|wix|squarespace|weebly|wordpress|wixsite|irs|github|freeforcharity)\.[a-z.]+$'
    $plain = "$Text" -replace '\S+@\S+', ' '
    @([regex]::Matches($plain.ToLowerInvariant(), '\b(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+(?:org|com|net|us|info|ngo|charity|foundation|co|life|church|online|site)\b') |
            ForEach-Object { $_.Value -replace '^www\.', '' } | Where-Object { $_ -notmatch $skip } | Sort-Object -Unique)
}

function Get-NameKey {
    # "The Example Group, Inc." and example-group.org both give examplegroup.
    param([AllowNull()][AllowEmptyString()][string]$Name)
    $n = [System.Net.WebUtility]::HtmlDecode("$Name").ToLowerInvariant() -replace '\b(inc|incorporated|corp|corporation|llc|ltd|co)\b\.?', ' ' -replace '&', ' and ' -replace '[^a-z0-9]', '' -replace '^the', ''
    if ($n.Length -lt 6) { return '' }
    return $n
}

function Get-TicketHelpEntry {
    # Staff messages in one ticket after its opening message, by year, and
    # whether the applicant also wrote back. The opening message never counts:
    # automation opens tickets on a client's behalf.
    param([AllowNull()]$Ticket)
    $entries = @(Get-WhmcsListFromResponse -Response $Ticket -Container 'replies' -Item 'reply' | Where-Object { $_ -and $_ -isnot [string] } | Sort-Object { [string]$_.date })
    $after = @($entries | Select-Object -Skip 1)
    $staff = @($after | Where-Object { -not [string]::IsNullOrWhiteSpace([string]$_.admin) })
    [PSCustomObject]@{
        StaffYears  = @($staff | ForEach-Object { Get-YearFromDate ([string]$_.date) } | Where-Object { $_ } | Sort-Object -Unique)
        ClientWrote = @($after | Where-Object { [string]::IsNullOrWhiteSpace([string]$_.admin) }).Count -gt 0
    }
}
