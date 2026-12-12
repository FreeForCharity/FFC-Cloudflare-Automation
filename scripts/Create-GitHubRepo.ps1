<#
.SYNOPSIS
    Creates a new GitHub repository from a template and configures settings.

.DESCRIPTION
    This script acts as a wrapper around the GitHub CLI (gh) to streamline the creation
    of new repositories from a template. It handles:
    1. Creating the repository from a specified template.
    2. Setting visibility (Public/Private).
    3. Enabling/Disabling features (Issues, Projects, Wiki).
    4. configuring Merge Strategies (Squash, Merge, Rebase).
    5. Setting "Auto-delete head branches".
    6. Configuring GitHub Pages (optionally).
    7. Configuring Branch Protection (via API, if supported).

.PARAMETER RepoName
    The name of the new repository to create (e.g., "my-new-repo").

.PARAMETER Description
    A description for the new repository.

.PARAMETER TemplateRepo
    The "owner/repo" string of the template repository to use, or "none" to create
    an empty repository with only a README (for FFC-IN- projects that are not sites,
    such as a public skills or plugin repo).

.PARAMETER Visibility
    "public", "private", or "internal". Default: "public".

.PARAMETER EnableIssues
    Switch to enable Issues. Default: $true.

.PARAMETER EnableProjects
    Switch to enable Projects. Default: $false.

.PARAMETER EnableWiki
    Switch to enable Wiki. Default: $false.

.PARAMETER AllowSquashMerge
    Switch to allow squash merging. Default: $true.

.PARAMETER AllowMergeCommit
    Switch to allow merge commits. Default: $true.

.PARAMETER AllowRebaseMerge
    Switch to allow rebase merging. Default: $false.

.PARAMETER DeleteBranchOnMerge
    Switch to automatically delete heade branches after merging. Default: $true.

.PARAMETER EnablePages
    Switch to enable GitHub Pages on the default branch (usually 'main') and root ('/') folder.

.PARAMETER PagesDomainType
    Specifies how to configure the custom domain for GitHub Pages:
    - "apex": Uses the domain as-is (e.g., example.org)
    - "staging": Adds 'staging.' prefix (e.g., staging.example.org)
    - "github-default": No custom domain, uses GitHub-provided URL

.PARAMETER CNAME
    Custom domain (CNAME) for GitHub Pages. If not provided, will be auto-detected based on PagesDomainType.

.PARAMETER DryRun
    If set, only prints the commands that would be executed.

.EXAMPLE
    .\Create-GitHubRepo.ps1 -RepoName "FFC-EX-slopestohope.org" -TemplateRepo "FreeForCharity/FFC-IN-Single_Page_Template_Jekell" -EnablePages -DryRun
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$RepoName,

    [Parameter(Mandatory = $false)]
    [string]$Organization = "FreeForCharity",

    [Parameter(Mandatory = $false)]
    [string]$Description = "Created via automation",

    [Parameter(Mandatory = $true)]
    [string]$TemplateRepo,

    [Parameter(Mandatory = $false)]
    [ValidateSet("public", "private", "internal")]
    [string]$Visibility = "public",

    [Parameter(Mandatory = $false)]
    [bool]$EnableIssues = $true,

    [Parameter(Mandatory = $false)]
    [bool]$EnableProjects = $false,

    [Parameter(Mandatory = $false)]
    [bool]$EnableWiki = $false,

    [Parameter(Mandatory = $false)]
    [bool]$AllowSquashMerge = $true,

    [Parameter(Mandatory = $false)]
    [bool]$AllowMergeCommit = $true,

    [Parameter(Mandatory = $false)]
    [bool]$AllowRebaseMerge = $true,

    [Parameter(Mandatory = $false)]
    [bool]$DeleteBranchOnMerge = $true,

    [Parameter(Mandatory = $false)]
    [switch]$EnablePages,

    [Parameter(Mandatory = $false)]
    [ValidateSet("apex", "staging", "github-default")]
    [string]$PagesDomainType = "apex",

    [Parameter(Mandatory = $false)]
    [string]$CNAME,

    [Parameter(Mandatory = $false)]
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Invoke-GhCommand {
    param(
        [string]$CommandStr
    )
    
    if ($DryRun) {
        Write-Host "[DRY RUN] gh $CommandStr" -ForegroundColor Cyan
        return $null
    }
    else {
        Write-Host "Running: gh $CommandStr" -ForegroundColor Gray
        # Split command string safely for Invoke-Expression or just run directly
        # Note: In PowerShell, handling complex arguments in a single string can be tricky.
        # We will use Start-Process or direct invocation if possible, 
        # but for simplicity in this wrapper we use Invoke-Expression for the constructed string
        # which requires careful quoting.
        # A safer way is to just print it for the user if this is mainly for automation/doc,
        # but we want it to work.
        
        # We'll rely on the shell execution.
        $result = Invoke-Expression "gh $CommandStr"
        # Native commands (gh) do not reliably throw on failure in PowerShell, so
        # check the exit code explicitly: every call routed through this helper is a
        # required step, so a non-zero exit must be fatal. (Best-effort calls such as
        # HTTPS enforcement deliberately bypass this helper.)
        if ($LASTEXITCODE -ne 0) {
            throw "gh command failed (exit code $LASTEXITCODE): gh $CommandStr"
        }
        return $result
    }
}

Write-Host "Starting repository creation for '$RepoName' from template '$TemplateRepo'..." -ForegroundColor Green

if ($RepoName -notmatch "^FFC-EX-") {
    Write-Warning "The repository name '$RepoName' does not follow the recommended convention 'FFC-EX-<domainname>'."
    Write-Warning "Example: 'FFC-EX-slopestohope.org'"
    # We continue execution, assuming the user might intentionally want a different name.
}

# 1. Create Repo from Template
# Propagate Organization if not in RepoName
if ($RepoName -notmatch "/") {
    $TargetRepo = "$Organization/$RepoName"
}
else {
    $TargetRepo = $RepoName
}

# gh repo create <name> --template <template> --<visibility> --description <desc> --confirm
if ($TemplateRepo -eq "none" -and $EnablePages) {
    # An empty repo has no deploy workflow, so Pages would never publish, and for an
    # FFC-EX-<domain> name it would point the live domain at that empty site.
    throw "TemplateRepo 'none' cannot be combined with EnablePages. Create the repo first, add a site, then enable Pages."
}

if ($TemplateRepo -eq "none") {
    # No template: an empty repository with a README, for FFC-IN- projects that are not sites.
    $createCmd = "repo create `"$TargetRepo`" --add-readme --$Visibility --description `"$Description`""
}
else {
    $createCmd = "repo create `"$TargetRepo`" --template `"$TemplateRepo`" --$Visibility --description `"$Description`""
}

# Check if repo exists? (gh repo create might fail or prompt)
# We assume it doesn't exist.

Invoke-GhCommand $createCmd

# Wait a moment for propagation if not dry run
if (-not $DryRun) { Start-Sleep -Seconds 5 }

# 2. Configure General Settings (Issues, Projects, Wiki, Merge Types, Auto-Delete)
# We use `gh repo edit` for some, `gh api` for others.
# gh repo edit allows: --enable-issues, --enable-projects, --enable-wiki
# --allow-squash-merge, --allow-merge-commit, --allow-rebase-merge
# --delete-branch-on-merge

$editCmd = "repo edit `"$TargetRepo`""

if ($EnableIssues) { $editCmd += " --enable-issues" } else { $editCmd += " --enable-issues=false" }
if ($EnableProjects) { $editCmd += " --enable-projects" } else { $editCmd += " --enable-projects=false" }
if ($EnableWiki) { $editCmd += " --enable-wiki" } else { $editCmd += " --enable-wiki=false" }

if ($AllowSquashMerge) { $editCmd += " --enable-squash-merge" } else { $editCmd += " --enable-squash-merge=false" }
if ($AllowMergeCommit) { $editCmd += " --enable-merge-commit" } else { $editCmd += " --enable-merge-commit=false" }
if ($AllowRebaseMerge) { $editCmd += " --enable-rebase-merge" } else { $editCmd += " --enable-rebase-merge=false" }

if ($DeleteBranchOnMerge) { $editCmd += " --delete-branch-on-merge" } else { $editCmd += " --delete-branch-on-merge=false" }

Invoke-GhCommand $editCmd

# 3. Configure GitHub Pages
# gh api repos/{owner}/{repo}/pages -X POST -f "source[branch]=main" -f "source[path]=/"
if ($EnablePages) {
    Write-Host "Enabling GitHub Pages on 'main' branch, root folder..."
    
    # 3a. Validate PagesDomainType and CNAME compatibility
    if ($PagesDomainType -eq "github-default" -and -not [string]::IsNullOrWhiteSpace($CNAME)) {
        Write-Warning "PagesDomainType is set to 'github-default' (no custom domain), but CNAME parameter was provided. Ignoring CNAME and using GitHub-provided URL."
        $CNAME = $null
    }
    
    # 3b. Auto-detect CNAME if not provided based on PagesDomainType
    if ([string]::IsNullOrWhiteSpace($CNAME)) {
        if ($PagesDomainType -eq "github-default") {
            # No custom domain needed
            Write-Host "Using GitHub-provided URL (no custom domain)" -ForegroundColor Cyan
        }
        elseif ($RepoName -match "^FFC-EX-(.+)$") {
            $detectedDomain = $matches[1]
            
            if ($PagesDomainType -eq "staging") {
                $CNAME = "staging.$detectedDomain"
                Write-Host "Auto-detected staging subdomain (CNAME): $CNAME" -ForegroundColor Cyan
            }
            else {
                # apex domain
                $CNAME = $detectedDomain
                Write-Host "Auto-detected apex domain (CNAME): $CNAME" -ForegroundColor Cyan
            }
        }
        else {
            # Repo name doesn't match expected pattern for auto-detection
            if ($PagesDomainType -ne "github-default") {
                Write-Warning "Cannot auto-detect domain: repository name '$RepoName' does not match 'FFC-EX-<domain>' pattern. No custom domain will be configured. Please provide a manual CNAME or use 'github-default' PagesDomainType."
            }
        }
    }

    # Need to know the owner. Assuming current user context or org from RepoName if "Org/Repo" format.
    # If RepoName is just "name", it's created under current auth context.
    # We will try to get the full name from `gh repo view` if not dry run.
    
    if ($DryRun) {
        Write-Host "[DRY RUN] gh api repos/:owner/$TargetRepo/pages -X POST -F 'source[branch]=main' -F 'source[path]=/'" -ForegroundColor Cyan
        if ($CNAME) {
            Write-Host "[DRY RUN] gh api repos/:owner/$TargetRepo/pages -X PUT -F 'cname=$CNAME'" -ForegroundColor Cyan
            Write-Host "[DRY RUN] gh api repos/:owner/$TargetRepo/pages -X PUT -F 'https_enforced=true'" -ForegroundColor Cyan
        }
    }
    else {
        # Get full name (owner/repo)
        $json = gh repo view "$TargetRepo" --json nameWithOwner | ConvertFrom-Json
        $fullRepoName = $json.nameWithOwner
        
        # Enable Pages (Source = Workflow)
        # The template 'FreeForCharity/FFC-IN-Single_Page_Template_Jekell' uses GitHub Actions ('deploy.yml').
        # So we must set build_type=workflow.
        
        Write-Host "Enabling Pages with build_type=workflow..."
        $pagesCmd = "api repos/$fullRepoName/pages -X POST -F `"build_type=workflow`""
        Invoke-GhCommand $pagesCmd
        
        # Configure CNAME and Enforce HTTPS
        if ($CNAME) {
            Write-Host "Setting CNAME to $CNAME..."
            # 1. Set CNAME first (without HTTPS enforcement to avoid 'Certificate not ready' errors)
            $cnameCmd = "api repos/$fullRepoName/pages -X PUT -F `"cname=$CNAME`""
            Invoke-GhCommand $cnameCmd

            # 2. Try to Enforce HTTPS (This often fails immediately after CNAME set due to cert provisioning)
            Write-Host "Attempting to enforce HTTPS (may fail if cert is not yet provisioned)..."
            if ($DryRun) {
                Write-Host "[DRY RUN] gh api repos/$fullRepoName/pages -X PUT -F 'https_enforced=true'" -ForegroundColor Cyan
            }
            else {
                # HTTPS enforcement is best-effort: it routinely returns a non-zero
                # exit (HTTP 422) right after the CNAME is set because the GitHub
                # certificate is still provisioning. Native commands do NOT throw in
                # PowerShell, so the try/catch never fired and the failure's exit code
                # was left in $LASTEXITCODE, which the GitHub Actions pwsh wrapper then
                # propagated -- failing the whole step even though the repo was fully
                # set up. Detect the exit code explicitly and clear it so a non-ready
                # certificate doesn't fail provisioning.
                gh api repos/$fullRepoName/pages -X PUT -F "https_enforced=true" 2>&1 | Out-Null
                if ($LASTEXITCODE -eq 0) {
                    Write-Host "HTTPS Enforcement Enabled." -ForegroundColor Green
                }
                else {
                    Write-Warning "Could not enforce HTTPS immediately (certificate likely provisioning). Please enable it later in Settings."
                    $global:LASTEXITCODE = 0
                }
            }
        }
    }
}

Write-Host "Repository setup complete!" -ForegroundColor Green

# No blanket `exit 0` here: required `gh` calls fail fatally via Invoke-GhCommand,
# and the only best-effort call (HTTPS enforcement) already clears its own stray
# non-zero $LASTEXITCODE. Forcing a 0 exit would mask genuine earlier failures.
