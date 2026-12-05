<#
.SYNOPSIS
    Read-only FraudLabs Pro review of WHMCS Fraud-status orders (issue #813, workflow 228).

.DESCRIPTION
    Takes a CSV of WHMCS Fraud-status orders (as produced by whmcs-orders-export.ps1 -Status Fraud),
    looks up each order's stored FraudLabs Pro verdict, and emits a triage row with a RECOMMENDED
    action (clear-recommended / hold-for-human / review-manually / no-action). It performs NO writes:
    clearing an approved false positive is a separate, gated action via workflow 211.

    Order id sent to FraudLabs Pro: the WHMCS field named by -OrderIdField (default 'ordernum'),
    which is the id the WHMCS FraudLabs Pro module submits at screening time. Adjust if a live run
    shows the module keys results by a different id (validated at live-test time — see #813).

    Outputs:
      -OutputFile   CSV of the review (order, client, masked name, amount, statuses, score, the
                    signals FraudLabs flagged - rules fired, IP country / usage type / proxy flag,
                    free email - and rec). Never the IP, email, ISP or anything finer than country.
      -SummaryFile  optional Markdown appended (e.g. $env:GITHUB_STEP_SUMMARY)
      exit 0        review completed (even if some per-order lookups failed — those rows say so)

.PARAMETER OrdersCsv
    Path to the Fraud-orders CSV to review.

.PARAMETER OutputFile
    Where to write the review CSV. Directory is created if needed.

.PARAMETER SummaryFile
    Optional path to append a Markdown summary table to (e.g. the Actions step summary).

.PARAMETER ApiKey
    FraudLabs Pro API key. Falls back to FRAUDLABSPRO_API_KEY (exported by fraudlabspro-keys-from-kv).

.PARAMETER OrderIdField
    Which CSV column to send to FraudLabs Pro as the order id. Default 'ordernum'.

.EXAMPLE
    ./whmcs-fraud-review.ps1 -OrdersCsv artifacts/whmcs/orders_Fraud.csv -OutputFile artifacts/whmcs/fraud_review.csv
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$OrdersCsv,

    [string]$OutputFile = 'fraud_review.csv',

    [string]$SummaryFile,

    [string]$ApiKey,

    [ValidateNotNullOrEmpty()]
    [string]$OrderIdField = 'ordernum'
)

$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot 'fraudlabspro-api-common.ps1')

function Format-MaskedName {
    param([string]$Name)
    if ([string]::IsNullOrWhiteSpace($Name)) { return '' }
    $t = $Name.Trim()
    if ($t.Length -le 1) { return '***' }
    return $t.Substring(0, 1) + '***'
}

function New-DirectoryForFile {
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) { return }
    $dir = Split-Path -Parent $Path
    if (-not [string]::IsNullOrWhiteSpace($dir)) {
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
    }
}

# Reads a property off the FraudLabs Pro response defensively (blank if the schema shifts).
function Get-FlpField {
    param($Object, [string[]]$Names)
    foreach ($n in $Names) {
        if ($null -ne $Object -and $Object.PSObject.Properties[$n] -and $null -ne $Object.$n -and "$($Object.$n)" -ne '') {
            return "$($Object.$n)"
        }
    }
    return ''
}

if (-not (Test-Path $OrdersCsv)) {
    throw "Orders CSV not found: $OrdersCsv"
}
# A zero-order queue arrives as an empty CSV (Export-Csv writes no header for an empty set, and the
# workflow's fallback writes a 0-byte file). Import-Csv on a headerless/empty file is ambiguous, so
# short-circuit it deterministically: an empty file means zero orders — report a clear queue.
$orders = @()
if ((Get-Item -LiteralPath $OrdersCsv).Length -gt 0) {
    $orders = @(Import-Csv -Path $OrdersCsv)
}

$key = $null
if ($orders.Count -gt 0) {
    # Only resolve the key when there is something to look up, so an empty queue never fails on a
    # missing key (the scaffold stays inert until the FraudLabs Pro key is provisioned).
    $key = Resolve-FraudLabsProApiKey -KeyParam $ApiKey
}

$script:loggedKeys = $false
$reviewRows = [System.Collections.Generic.List[object]]::new()
foreach ($o in $orders) {
    $orderId = [string]$o.$OrderIdField
    # Distinguish "parsed as 0" (a real $0 onboarding order) from "missing/unparseable amount". Only
    # a KNOWN $0 may be recommended for clearing; an unknown amount stays conservative (see #813).
    $amount = [decimal]0
    $amountRaw = [string]$o.amount
    $amountKnown = (-not [string]::IsNullOrWhiteSpace($amountRaw)) -and [decimal]::TryParse($amountRaw, [ref]$amount)

    $flStatus = ''
    $flScore = ''
    $flError = ''
    $signal = Get-FraudLabsSignal $null
    if ([string]::IsNullOrWhiteSpace($orderId)) {
        $flError = "order row has no '$OrderIdField' value"
    }
    else {
        try {
            $resp = Invoke-FraudLabsProApi -OrderId $orderId -ApiKey $key
            $flStatus = Get-FlpField $resp @('fraudlabspro_status')
            $flScore = Get-FlpField $resp @('fraudlabspro_score')
            $signal = Get-FraudLabsSignal $resp
            if (-not $signal.Summary -and -not $script:loggedKeys -and $null -ne $resp -and $resp.PSObject) {
                # Field NAMES only (never values), once per run, so an empty "flagged because"
                # column can be traced to a response shape change without exposing data.
                $script:loggedKeys = $true
                $shape = foreach ($prop in $resp.PSObject.Properties) {
                    $kids = if ($null -ne $prop.Value -and $prop.Value -is [System.Management.Automation.PSCustomObject]) { '{' + (@($prop.Value.PSObject.Properties.Name) -join ',') + '}' } else { '(' + $(if ($null -eq $prop.Value) { 'null' } elseif ($prop.Value -is [string]) { "String len $($prop.Value.Length) starts '$(if ($prop.Value.Length) { $c = $prop.Value[0]; if ($c -match '[\{\[\"]') { $c } else { 'other' } })'" } else { $prop.Value.GetType().Name }) + ')' }
                    "$($prop.Name)$kids"
                }
                Write-Host "FraudLabs response carried no flag signals; its fields: $($shape -join ' ')"
            }
            $errCode = Get-FlpField $resp @('fraudlabspro_error_code')
            $errMsg = Get-FlpField $resp @('fraudlabspro_message')
            if (-not [string]::IsNullOrWhiteSpace($errCode)) {
                $flError = "FraudLabs error $errCode $errMsg".Trim()
            }
        }
        catch {
            # A single failed lookup must not abort the whole review — record it and move on.
            $flError = $_.Exception.Message
        }
    }

    $rec = Get-FraudReviewRecommendation -WhmcsStatus ([string]$o.status) -FraudLabsStatus $flStatus -Amount $amount -AmountKnown $amountKnown
    $reason = $rec.Reason
    if (-not [string]::IsNullOrWhiteSpace($flError)) {
        $reason = "$reason (lookup note: $flError)"
    }

    $reviewRows.Add([pscustomobject]@{
            ordernum         = [string]$o.ordernum
            orderid          = [string]$o.id
            userid           = [string]$o.userid
            name             = Format-MaskedName ([string]$o.name)
            amount           = [string]$o.amount
            whmcs_status     = [string]$o.status
            fraudlabs_status = $flStatus
            fraudlabs_score  = $flScore
            flagged_because  = $signal.Summary
            fraudlabs_rules  = $signal.Rules
            ip_country       = $signal.IpCountry
            ip_usage_type    = $signal.IpUsageType
            ip_proxy         = $signal.IpProxy
            ip_proxy_type    = $signal.IpProxyType
            free_email       = $signal.FreeEmail
            recommendation   = $rec.Recommendation
            reason           = $reason
        })
}

New-DirectoryForFile -Path $OutputFile
$reviewRows | Export-Csv -Path $OutputFile -NoTypeInformation -Encoding utf8
Write-Host "Reviewed $($reviewRows.Count) Fraud-status order(s); wrote $OutputFile"

if (-not [string]::IsNullOrWhiteSpace($SummaryFile)) {
    $lines = [System.Collections.Generic.List[string]]::new()
    $lines.Add('## WHMCS Fraud Review (FraudLabs Pro)')
    $lines.Add('')
    if ($reviewRows.Count -eq 0) {
        $lines.Add('_No Fraud-status orders — queue is clear._')
    }
    else {
        $clear = @($reviewRows | Where-Object { $_.recommendation -eq 'clear-recommended' }).Count
        $lines.Add("Reviewed **$($reviewRows.Count)** Fraud-status order(s); **$clear** recommended for clearing (via workflow 211).")
        $lines.Add('')
        $lines.Add('| order | client | name | amount | WHMCS | FraudLabs | score | flagged because | recommendation | reason |')
        $lines.Add('| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |')
        foreach ($r in $reviewRows) {
            $reasonCell = ([string]$r.reason) -replace '\|', '\\|'
            $lines.Add("| $($r.ordernum) (id $($r.orderid)) | $($r.userid) | $($r.name) | $($r.amount) | $($r.whmcs_status) | $($r.fraudlabs_status) | $($r.fraudlabs_score) | $($r.flagged_because) | $($r.recommendation) | $reasonCell |")
        }
    }
    $lines.Add('')
    $lines | Out-File -FilePath $SummaryFile -Append -Encoding utf8
}
