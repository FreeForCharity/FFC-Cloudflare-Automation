# FFC-Cloudflare-Automation

[![CodeQL](https://github.com/FreeForCharity/FFC-Cloudflare-Automation/actions/workflows/codeql-analysis.yml/badge.svg)](https://github.com/FreeForCharity/FFC-Cloudflare-Automation/actions/workflows/codeql-analysis.yml)
[![CI](https://github.com/FreeForCharity/FFC-Cloudflare-Automation/actions/workflows/ci.yml/badge.svg)](https://github.com/FreeForCharity/FFC-Cloudflare-Automation/actions/workflows/ci.yml)
[![License: AGPL v3](https://img.shields.io/badge/License-AGPL%20v3-blue.svg)](https://www.gnu.org/licenses/agpl-3.0)

Automation utilities for Cloudflare tasks supporting Free For Charity.

## 🌐 GitHub Pages

View our automation tracking page:
[FFC Cloudflare Automation Tracker](https://freeforcharity.github.io/FFC-Cloudflare-Automation/)

The static site provides an overview of the automation, current status, key features, and helpful
resources.

## Overview

This repository contains automation utilities and scripts for managing Free For Charity's Cloudflare
DNS configuration. Administrators execute DNS changes based on structured issue requests, using
either the Cloudflare Dashboard for manual updates or PowerShell scripts and Cloudflare API tools
for automated, consistent, and auditable domain management.

For details on the GitHub Actions standard enforcement workflow (including required GitHub Pages
AAAA records), see [docs/enforce-standard-workflow.md](docs/enforce-standard-workflow.md).

For Microsoft 365 domain status checks and DKIM helpers (work in progress), see
[docs/m365-domain-and-dkim.md](docs/m365-domain-and-dkim.md).

For the end-to-end runbook to align a domain across Cloudflare + Microsoft 365 (including Defender
DKIM v2 validation), see
[docs/end-to-end-testing-m365-cloudflare.md](docs/end-to-end-testing-m365-cloudflare.md).

## Simplified domain workflow

For the simplified approach (tracked in issue #61), use these GitHub Actions:

1. **01. Domain - Status (All Sources) [CF+M365]**

- Read-only report across Cloudflare + M365
- Includes a Cloudflare “what will change” dry-run preview

2. **03. Domain - Enforce Standard (GitHub Apex + M365) [CF+M365]**

- Cloudflare standard enforcement + M365 DKIM enable flow (when run in LIVE mode)

3. **Issue post-back (optional)**

- Both workflows accept an optional `issue_number` input and will comment results back to that
  issue.

Additional operational workflows:

- **02. Domain - Add to FFC Cloudflare + WHMCS Nameservers (Admin) [CF+WHMCS]**: common onboarding
  path.
- **04. Domain - Export Inventory (All Sources) [CF+M365+WHMCS+WPMUDEV]**: inventory reconciliation.
- **10. DNS - Create Redirect Rule (Admin) [CF]**: configure a Cloudflare Single Redirect (301/302/
  307/308) on a source zone, pointing at a target domain. Idempotent and dry-run-by-default. See
  [docs/redirect-rules.md](docs/redirect-rules.md).

## Features

### Issue-Based Workflow

- **Structured Requests**: Use GitHub issue templates for domain management requests
- **Automated Tracking**: All DNS changes tracked via GitHub issues
- **Administrator Execution**: FFC Cloudflare administrators execute changes based on approved
  issues
- **Full Audit Trail**: Complete history of all domain operations
- **Standardized Procedures**: Consistent workflows for common operations

### DNS Management Utilities

- **Python Scripts**: Flexible DNS record management using Cloudflare API
- **Create, update, search, and delete** DNS records
- **Supports A, AAAA, and CNAME** record types for GitHub Pages configuration
- **Dry-run mode** to preview changes before execution
- **Cloudflare proxy** (orange cloud) support with explicit --no-proxy flag
- **Secure token handling** via environment variables
- **Export Tools**: Export DNS configurations for backup and analysis
- **Manual Option**: Administrators can also use Cloudflare Dashboard for manual DNS updates

### Supported Operations

1. **Purchase and add new .org domains** to the Cloudflare account
2. **Add existing domains** to Cloudflare from other providers
3. **Remove domains** from the Cloudflare account
4. **Configure GitHub Pages** for apex domains (e.g., example.org)
5. **Configure GitHub Pages** for subdomains (e.g., staging.example.org)
6. **Provision a new website** from the standard template (DNS + repo + minimal content)

## Automated website provisioning (DNS + repo + content)

This repo includes a **no-touch (after assignment)** workflow to provision a charity website from
the standard FFC React/Next.js template.

### How it works

1. Create a request using the issue form **Request New Website (Primary)**:
   https://github.com/FreeForCharity/FFC-Cloudflare-Automation/issues/new?template=02-website-request.yml
2. An admin assigns the issue.
3. The assignment triggers the workflow **15. Website - Provision (Issue Assigned) [CF+Repo]**.

Manual option:

- Admins can also run the same workflow manually (Actions → Run workflow). In manual mode, `domain`
  is the only required field and the workflow will do “as much as it can” with whatever optional
  fields are provided.

Manual run quick examples:

- Minimal (domain-only): set `domain=example.org`
- More complete (also applies the React template footer): set `domain=example.org`,
  `charity_name=Example Charity`, `footer_email=info@example.org`

### What gets automated

- **Cloudflare source-of-truth check**: Verifies whether the domain exists in FFC-controlled
  Cloudflare (FFC/CM accounts) before making any DNS or GitHub Pages custom-domain changes.
  - Best-effort: if Cloudflare tokens are missing, the workflow treats the domain as not controlled
    and continues (repo still provisions).
- **DNS (conditional)**: If the domain is in FFC-controlled Cloudflare, enforces standard GitHub
  Pages DNS for the apex domain (apex + `www`) via `Update-CloudflareDns.ps1` using
  `-EnforceStandard -GitHubPagesOnly`.
- **Repo + Pages**: Creates a new repo from the template and enables GitHub Pages.
  - If the domain is in FFC-controlled Cloudflare, sets the Pages custom domain (`CNAME`) to the
    apex domain.
  - If not, enables Pages without setting a custom domain.
- **Repo access**: Adds the issue requester and the Technical POC GitHub username as repo
  maintainers.
- **Template content**: Clones the new repo and applies the request data directly into the template:
  - Footer content (email/phone/address/EIN/social)
  - Leadership/team section via JSON content (`src/data/team/*.json` + `src/data/team.ts`)
  - Also writes `ffc-content.json` into the new repo for traceability.
  - Best-effort: if `charityName` or `footerEmail` is missing, `ffc-content.json` is still written
    but React template patching is skipped.

### Idempotency

The provisioning workflow posts a completion marker comment:

- `<!-- website-provision:completed -->`

If the marker is present, subsequent assignments will skip provisioning.

Manual runs do not post issue comments and do not use the idempotency marker.

### Required environments / secrets

This workflow uses GitHub Actions **environments** (so secrets should be set on the environment, not
globally):

- Environment: `cloudflare-prod` (required only when DNS is controlled in Cloudflare)
  - `FFC_CLOUDFLARE_API_TOKEN_ZONE_AND_DNS`
  - `CM_CLOUDFLARE_API_TOKEN_ZONE_AND_DNS`
- Environment: `github-prod`
  - `CBM_TOKEN` (GitHub token used for repo creation, cloning, and pushing content)

### Hardcoded configuration

This workflow currently hardcodes:

- Target org: `FreeForCharity`
- Template repo: `FreeForCharity/FFC-IN-Footer_Only_Template` by default (footer with mission line +
  Donate / Volunteer links); a dispatch can pass
  `template_repo: FreeForCharity/FFC-IN-FFC_Single_Page_Template` instead. Either way the content
  job writes the charity's details into the template's `src/lib/site.config.ts`. Tested per template
  by **748** (see `docs/testing-provisioning-with-sample-charities.md`).

## Quick Start

### Requesting DNS Changes

To request a DNS change or domain operation:

1. Go to the [Issues](https://github.com/FreeForCharity/FFC-Cloudflare-Automation/issues/new/choose)
   page
2. Select the appropriate issue template:

- **Purchase and Add New .org Domain** - For new domain acquisitions
- **Request New Website (Primary)** - Primary path for new charity sites (repo + Pages + content;
  DNS optional)
- **[ADMIN ONLY] Add Existing Domain to Cloudflare** - For migrating domains
- **[ADMIN ONLY] Remove Domain from Cloudflare** - For domain removal
- **[ADMIN ONLY] Configure Apex Domain for GitHub Pages (Specialized)** - For root domain setup
- **[ADMIN ONLY] Configure Subdomain for GitHub Pages (Specialized)** - For subdomain setup
- **Common Issue: …** - Fully written decision guides for recurring charity questions (donation
  system, contact methods, forms, newsletters, and more). See
  [docs/common-issues.md](docs/common-issues.md)

3. Fill out all required information in the template
4. Submit the issue
5. An administrator will review and execute the request

### For Administrators: Executing DNS Changes

The simplest way to update DNS records using the PowerShell utilities:

```powershell
# Update DNS record (example: staging subdomain)
.\Update-CloudflareDns.ps1 -Zone example.org -Name staging -Type A -Content 203.0.113.42
```

You'll be prompted for your Cloudflare API token, or you can set it as an environment variable:

```powershell
$env:CLOUDFLARE_API_TOKEN = "your_token_here"
.\Update-CloudflareDns.ps1 -Zone example.org -Name staging -Type A -Content 203.0.113.42
```

**👉 [See detailed staging subdomain guide →](STAGING_README.md)**

## Prerequisites

### For DNS Script Execution (Administrators)

- PowerShell 5.1+ (Windows) or PowerShell 7+ (cross-platform)
- Cloudflare API token with DNS edit permissions
- Access to FFC Cloudflare account

## DNS Management Tools

The PowerShell scripts in this repository provide flexible DNS record management for FFC domains.

## WHMCS exports (read-only)

This repo also includes read-only WHMCS export workflows/scripts used for migrations (e.g., Zeffy).

- Runbook: `docs/zeffy-payments-import.md` (Workflow 10: WHMCS -> Zeffy Payments Import)
  - Generates a Zeffy import-ready `.xlsx` artifact for manual upload.

### Products + billing cycles (research)

- Workflow: `.github/workflows/8-whmcs-export-products.yml`
- Script: `scripts/whmcs-products-export.ps1`

This export is specifically useful to answer: “What products exist, and which are monthly vs
yearly?” It also captures the raw WHMCS gateway/paymentmethod identifiers used by services.

### What are “gateway strings”?

In WHMCS, the payment method/gateway is represented as an internal identifier string (for example
`paypal`, `stripe`, `authorize`, etc.). You’ll see these values in fields like:

- `GetTransactions.transaction[].gateway`
- `GetInvoice.paymentmethod` / `GetInvoices.invoice[].paymentmethod`
- `GetClientsProducts.product[].paymentmethod`

These raw strings are what we map into Zeffy’s allowed `paymentMethod` values (card, ach, pad,
transfer, cheque, cash, applePayOrGooglePay, unknown, etc.). If we don’t know the exact strings in
your WHMCS, the exports let us discover them deterministically.

### Zeffy approved paymentMethod values

Per Zeffy’s Payments Import Template requirements, `paymentMethod` must be exactly one of:

- card
- cash
- cheque
- transfer
- unknown
- free
- manual
- pad
- ach
- applePayOrGooglePay

To discover what WHMCS uses in your data (so we can map deterministically), use:

- Workflow: `.github/workflows/9-whmcs-export-payment-methods.yml`
- Script: `scripts/whmcs-payment-methods-export.ps1`

The export enumerates distinct values seen across `GetTransactions.gateway`,
`GetInvoices.paymentmethod`, and `GetClientsProducts.paymentmethod`.

## WPMUDEV exports (read-only)

This repo includes a read-only WPMUDEV export workflow for domain inventory and reconciliation.

### WPMUDEV domain/site inventory

- Workflow: `.github/workflows/601-wpmudev-export-sites.yml`
- Script: `scripts/wpmudev-sites-export.ps1`
- Environment: `wpmudev-prod`
- Required secret: `FFC_WPMUDEV_GA_API_Token`

This workflow exports all sites hosted on WPMUDEV's managed hosting platform, aggregated by domain.
The output CSV includes domain names, site IDs, site names, home URLs, and site counts.

**Use cases:**

- **Domain reconciliation**: Compare WPMUDEV hosted sites with Cloudflare DNS zones and WHMCS
  billing records to detect drift
- **Hosting audit**: Verify which domains are actively hosted vs. only registered
- **Migration planning**: Understand the full scope of hosted sites before infrastructure changes

**Output CSV columns:**

- `domain` (normalized to lowercase)
- `siteIds` (semicolon-separated)
- `siteNames` (semicolon+space separated; may be empty if no title)
- `homeUrls` (semicolon+space separated)
- `sitesCount` (integer)
- `source` (`wpmudev`)
- `fetchedUtc` (ISO-8601 UTC timestamp)

For detailed setup and usage, see
[docs/wpmudev-domain-inventory.md](docs/wpmudev-domain-inventory.md).

For cross-source domain reconciliation (Cloudflare + WHMCS + WPMUDEV), see
[docs/domain-inventory-reconciliation.md](docs/domain-inventory-reconciliation.md).

### Basic Examples

**Update or create an A record:**

```powershell
.\Update-CloudflareDns.ps1 -Zone example.org -Name staging -Type A -Content 203.0.113.42
```

**Update or create an AAAA record (IPv6):**

```powershell
.\Update-CloudflareDns.ps1 -Zone example.org -Name @ -Type AAAA -Content 2606:50c0:8000::153
```

**Update or create a CNAME record:**

```powershell
.\Update-CloudflareDns.ps1 -Zone example.org -Name www -Type CNAME -Content example.org
```

**List existing records:**

```powershell
.\Update-CloudflareDns.ps1 -Zone example.org -Name staging -Type A -List
```

**Delete a specific record:**

```powershell
.\Update-CloudflareDns.ps1 -Zone example.org -Name staging -Type A -Content 203.0.113.42 -Remove
```

**Enable Cloudflare proxy (orange cloud):**

```powershell
.\Update-CloudflareDns.ps1 -Zone example.org -Name staging -Type A -Content 203.0.113.42 -Proxied
```

**Disable Cloudflare proxy (DNS only - gray cloud, required for GitHub Pages):**

```powershell
# Proxy is disabled by default, no flag needed
.\Update-CloudflareDns.ps1 -Zone example.org -Name staging -Type A -Content 203.0.113.42
```

**Dry run (preview changes without applying):**

```powershell
.\Update-CloudflareDns.ps1 -Zone example.org -Name staging -Type A -Content 203.0.113.42 -DryRun
```

### Quick Subdomain Updates

For quick staging subdomain updates, use the specialized script:

```powershell
.\Update-StagingDns.ps1 -NewIp 203.0.113.42
```

**👉 [See PowerShell details in staging guide →](STAGING_README.md)**

## GitHub Pages DNS Configuration

For configuring GitHub Pages with custom domains, please use the appropriate issue template:

- **Apex domain** (e.g., example.org): Use the "Configure Apex Domain for GitHub Pages" template
- **Subdomain** (e.g., staging.example.org): Use the "Configure Subdomain for GitHub Pages" template

The issue templates provide step-by-step instructions for administrators to configure DNS records
correctly.

### Quick Reference: GitHub Pages Setup

**For Apex Domains:**

```bash
# GitHub Pages requires 4 A records pointing to these IPs:
# 185.199.108.153
# 185.199.109.153
# 185.199.110.153
# 185.199.111.153
```

**For Subdomains:**

```bash
# Create CNAME record pointing to GitHub Pages
# Example: staging.example.org -> username.github.io
```

See the issue templates for detailed configuration instructions.

## DNS Export (Cloudflare zones)

Use `Export-CloudflareDns.ps1` to export a CSV summarizing apex A/AAAA and `www` CNAME details for
Cloudflare zones.

In GitHub Actions, use **08. DNS - Export Cloudflare Zones (Report) [CF]** to run the export and
download `domain_summary.csv` as an artifact.

### Usage

```powershell
# Run the export script
.\Export-CloudflareDns.ps1 -OutputFile zone_dns_summary.csv

# Provide your token via env
$env:CLOUDFLARE_API_TOKEN = "<dns_token>"

# Or with explicit token
.\Export-CloudflareDns.ps1 -OutputFile zone_dns_summary.csv -Token "<your_token>"
```

### CSV Columns

- `zone`: zone name
- `apex_a_ips`: semicolon-separated apex A IPs
- `apex_a_proxied`: semicolon-separated proxied flags (true/false)
- `www_cname_target`: CNAME target for `www`
- `www_cname_proxied`: proxied flag for `www` CNAME
- `m365_compliant`: whether MX points to outlook.com (compliance check)

The script supports tokens with various permission levels via environment variables.

### GitHub Actions

- Secrets (recommended as Environment secrets on `cloudflare-prod`):
  - `FFC_CLOUDFLARE_API_TOKEN_ZONE_AND_DNS`
  - `CM_CLOUDFLARE_API_TOKEN_ZONE_AND_DNS`
- Workflow: `08. DNS - Export Cloudflare Zones (Report) [CF]`.
  - Produces `domain_summary.csv` as an Actions artifact (`domain_summary`).

## Repository Structure

```
.
├── .github/
│   ├── ISSUE_TEMPLATE/     # Issue templates for domain management requests
│   │   ├── config.yml      # Issue template configuration
│   │   ├── 01-purchase-new-domain.yml
│   │   ├── 02-add-existing-domain.yml
│   │   ├── 03-remove-domain.yml
│   │   ├── 04-github-pages-apex.yml
│   │   └── 05-github-pages-subdomain.yml
│   ├── workflows/          # Active GitHub Actions workflows (numbered for Actions UI ordering)
│   │   ├── 0-domain-status.yml
│   │   ├── 1-enforce-domain-standard.yml
│   │   ├── 4-export-summary.yml
│   │   ├── 4-domain-export-inventory.yml
│   │   ├── ci.yml
│   │   ├── codeql-analysis.yml
│   │   └── README.md       # Workflow documentation
│   ├── workflows-deprecated/ # Deprecated workflow backups (not shown in Actions UI)
│   └── dependabot.yml      # Dependency update configuration
├── CONTRIBUTING.md         # Contribution guidelines
├── LICENSE                 # GNU AGPL v3 license
├── README.md               # This file
├── SECURITY.md             # Security policy
├── STAGING_README.md       # Staging subdomain management guide
├── Update-CloudflareDns.ps1   # Comprehensive PowerShell DNS management script
├── Update-StagingDns.ps1      # PowerShell staging subdomain script
└── Export-CloudflareDns.ps1   # PowerShell DNS configuration export tool
```

## Deprecated Features

**Python Scripts**: This repository previously used Python scripts (`update_dns.py`,
`export_zone_dns_summary.py`) for DNS management. These have been replaced with PowerShell scripts
for better Windows integration and simplified dependency management. All DNS operations are now
performed using PowerShell scripts.

**Terraform**: This repository also previously used Terraform for infrastructure management.
Terraform support has been removed in favor of PowerShell scripts and the Cloudflare API for DNS
management.

## Security

Security is a top priority for this project. We implement multiple security measures:

- **Automated Security Scanning**: CodeQL analysis for code vulnerabilities
- **Secret Detection**: GitHub secret scanning prevents credential exposure
- **Dependency Updates**: Dependabot keeps dependencies secure and up-to-date
- **CI Validation**: Automated checks for sensitive files and misconfigurations
- **API Token Security**: Cloudflare API tokens stored securely in GitHub Secrets

### Protecting Cloudflare API Tokens in Workflows

- **Least privilege**: Use scoped Cloudflare API tokens limited to only the zones you intend to
  manage (DNS edit + zone read as needed).
- **Environment approvals**: Store tokens as Environment secrets (e.g., `cloudflare-prod`) and
  require reviewers before jobs run.
- **Apply gating**: Workflows default to `--dry-run`; set `apply=true` to make changes. Applies are
  blocked unless running on `main`.
- **Actor allowlist**: Set repository variable `ALLOWED_ACTORS` (comma-separated usernames) to
  restrict who can dispatch destructive jobs.
- **Branch protections**: Require PR reviews and status checks on `main` to prevent unreviewed
  changes.
- **Rotation**: Set token expiration in Cloudflare and rotate regularly; remove unused tokens.

Where to set Environment secrets (for both `cloudflare-prod` and `m365-prod`):

- See
  [docs/github-actions-environments-and-secrets.md](docs/github-actions-environments-and-secrets.md).

For details on our security practices and how to report vulnerabilities, see
[SECURITY.md](SECURITY.md).

## Contributing

We welcome contributions! Please see [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines on:

- Code style and conventions
- Development workflow
- Pull request process
- Security requirements

## Workflows

This repository uses GitHub Actions for automation:

- **CI Workflow**: Validates configurations and checks for security issues
- **CodeQL Analysis**: Performs automated security scanning
- **08. DNS - Export Cloudflare Zones (Report) [CF]**: Exports Cloudflare zone summaries for
  reporting
- **Dependabot**: Keeps dependencies up-to-date

For more information, see [.github/workflows/README.md](.github/workflows/README.md).

## Best Practices

### Never Commit Sensitive Data

- **Do not commit**: API keys, tokens, credentials, or configuration files with real values
- **Use instead**: Environment variables or GitHub Secrets for sensitive data
- **Reference**: Check `.gitignore` to ensure sensitive files are excluded

### DNS Management Best Practices

- Always use issue templates for requesting changes
- Test changes with `--dry-run` flag before applying
- Document all DNS changes in the corresponding issue
- Verify DNS propagation after making changes
- Keep DNS records well-documented and up-to-date
- Use Cloudflare proxy (orange cloud) appropriately - disable for GitHub Pages

## Additional Resources

- **[Staging Subdomain Guide](STAGING_README.md)** - Detailed guide for managing staging subdomains
- **[Enhancement Ideas](ENHANCEMENTS.md)** - Potential future improvements and features
- **[Issue Templates](.github/ISSUE_TEMPLATE/)** - Templates for domain management requests
- [GitHub Pages Custom Domain Documentation](https://docs.github.com/en/pages/configuring-a-custom-domain-for-your-github-pages-site)
- [Cloudflare DNS Documentation](https://developers.cloudflare.com/dns/)
- [Cloudflare API Documentation](https://developers.cloudflare.com/api/)
- [GitHub Pages IP Addresses](https://docs.github.com/en/pages/configuring-a-custom-domain-for-your-github-pages-site/managing-a-custom-domain-for-your-github-pages-site#configuring-an-apex-domain)

## License

This project is licensed under the GNU Affero General Public License v3.0 - see the
[LICENSE](LICENSE) file for details.

## Support

- **Domain Requests**: Use
  [issue templates](https://github.com/FreeForCharity/FFC-Cloudflare-Automation/issues/new/choose)
  for domain management
- **Issues**: Report bugs or request features via
  [GitHub Issues](https://github.com/FreeForCharity/FFC-Cloudflare-Automation/issues)
- **Documentation**: Check the guides and issue templates for detailed help
- **Security**: Report vulnerabilities via [SECURITY.md](SECURITY.md)

## About Free For Charity

Free For Charity is committed to using technology to support charitable giving. This automation
repository is part of our commitment to transparency and open-source development.
