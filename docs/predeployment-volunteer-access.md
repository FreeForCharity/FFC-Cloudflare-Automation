# Proposed pre-deployment volunteer GitHub team

Tracking: [implementation #2190](https://github.com/FreeForCharity/FFC-Cloudflare-Automation/issues/2190) and [volunteer access epic](https://github.com/FreeForCharity/FFC-IN-ffcadmin.org/issues/2184).

## Lifecycle and sources of truth

A repository's name or `has_pages` bit is not sufficient evidence it is ready
for cohort Write. Workflow 703's `sites-list/sites_list.json` and CSV establish
the domain/hosting inventory; use the charity lane and current owner/hold and
migration tracking (`site_maintainers.csv`, build queue, Hostinger shutdown
inventory) to qualify each site. Recheck the current public apex and www DNS,
Pages custom domain and source CNAME, preview response and redirect,
and absence of an active/approved cutover. Follow the BYOA
[site rules](https://github.com/FreeForCharity/FFC-IN-Bring-Your-Own-Agent/blob/main/WHICH-SITES.md).
Unknown evidence is ineligible; never turn stale inventory into a grant.

Use a standalone team `ffc-predeployment-volunteers` with no parent or child
teams. The writer must be an authenticated organization owner. Create the
closed team with no repository associations, then pin its exact team ID in
the reviewed config. Membership decisions remain in the existing private
verification process and workflow 754; this workflow never creates invitations,
adds members or changes base permissions. No volunteer receives rights to
this control repository.

The reviewed `config/predeployment-volunteer-sites.json` is a **grant allowlist**,
not a second public backlog. It is empty and disabled at first. For each grant,
an authorized reviewer records exact public repo name/ID, reviewed default head
SHA, check time and evidence for every required eligibility flag:

- current authoritative apex/www DNS not live; working preview not forwarding;
- no cutover pending, reserved owner, charity hold or conflicting active work;
- owner-approved scope, protected main with independent human approval and
  required CI, workflow/secret/deployment isolation, and a successful
  non-maintainer permission test;
- effective access audited (direct grants, other teams, base permissions);
- reviewed live activation-path interlocks verified.

These are owner-reviewed attestations, **not facts a script can infer from
a public GitHub API response**, and must be refreshed within one hour before
grant. The code independently compares the exact fresh repo identity, protected
branch and pinned SHA, complete tree (no CNAME), default GitHub Pages URL,
built status and missing custom domain. The first phase deliberately excludes
custom staging CNAMEs until explicitly supported. A green default build alone
does not prove the permission gates. Do not set `grants_enabled` or
`activation_paths_verified` true until all listed controls are independently
tested and every alternative activation path is protected.

## Workflow 761

- Audit lists only team identity and associated repository names, never roster.
- Create defaults to dry-run, then uses the existing approval-gated
  `github-prod` environment to create the exact team if absent. No repositories
  are granted on creation. GitHub may add the token owner as team maintainer.
- Grant is one exact reviewed repo per run; dry-run by default. It refuses
  mismatched group ID, unverified owner, inherited parent/children, missing or
  stale evidence, non-public repo, changed head, unexpected CNAME, active
  custom domain, permission uncertainty, unreviewed drift, and unknown scope.
  After the exact team-repository PUT Write, re-read the team role with the
  GitHub repository media type and complete associated-repo list. A failed
  postcheck rolls back only the new association proven absent before the run and verifies absence. An unverified rollback requires immediate owner investigation, never a success.
- The preflight job has read-only credentials; the apply job runs only on
  main, uses the existing gated writer identity, and is skipped for dry-run
  and audit. No new secret or token. Permissions require Members read/write
  for team creation and repo Administration write + Members read for a team
  repository association; check actual scope in the gated tests.
- Workflow 761 shares workflow 120's `bulk-cutover-github-pages` concurrency
  group to avoid new grants during canonical cutover.

## Production transition

The separate workflow 120 revocation gate must verify this exact team's
association is absent before the first custom CNAME commit or apex/www DNS
activation, even when the CNAME or DNS stage is skipped. Never re-add after a
failed cutover without renewed classification. 701, 103, 112 and manual
Pages/DNS controls can also activate sites; require their own implemented/tested
interlock or enforce an owner-only revoke-before-activation process before
enabling grants. Preview-only Pages builds do not revoke team access.

Removal of the team association removes only this cohort's grant. Other direct,
team or org-base permissions may remain; verify effective access without
silently revoking an independently authorized role. No automatic production
permissions grant to volunteers. Current draft keeps grants disabled; no
live API call, team creation, permission grant or cutover has been tested.

## Activation-path register (must remain current)

The machine-readable [activation register](../config/predeployment-activation-paths.json)
is deliberately incomplete for approval: all activation routes are unverified or
draft-gated. Workflow 761 refuses any grant unless every required route has
reviewed evidence, the register audit is completed, and the actual reviewed
main checkout's workflow, script and agent-skill tree SHAs match the recorded
audit. Any change to these trees invalidates the prior attestation. The
register does not identify every possible external manual action; owner-only
control and periodic reconciliation remain required. No new permissions can
be granted from a merely green PR or a public staging URL.

| Route | Confirmed effect or outstanding question |
|---|---|
| 120 canonical cutover | CNAME commit, apex/www DNS, post-smoke Pages API PUT. Draft gate #2191 covers both CNAME and DNS-only paths; not deployed. |
| 701, 720 and `scripts/Create-GitHubRepo.ps1` | Direct Pages custom-domain binding in repo creation; 701 can also write DNS even if repo exists. Guard all event/dispatch modes. |
| 102, 103, 106 | Standard Pages DNS; 102 can move nameservers as well. |
| 105, 112, 128, 131 | Arbitrary DNS, bulk A-record replace, active-zone import and prepared nameserver activation can expose Pages. |
| 110, 111 | Zone-create and redirect operations are indirect/uncertain; review for exposing a public preview. |
| 753, FFCadmin intake workflow, onboarding conductor | Dispatch/approval upstream can route to 701, 103 and 120. Enforce in the leaf before any write; upstream approval is not proof of revocation. |
| 119 | Staging CNAME only; staging custom binding remains excluded from first group rollout. |
| 129, 130 | Domain-verification TXT, pending-zone preparation; not direct activation. |
| 702, 706, 707, 708 | Clone/content PR paths preserve existing or omit CNAME; current 706 integration does not create a new CNAME. |
| 721, 732, 746, fleet Actions deploy | Build/deploy existing binding or default GitHub preview; don't revoke merely for preview. 732 uses github-default. |
| Legacy branch publishing | Root CNAME may be effective on branch-based Pages; actual build type not verified for legacy helpers. |
| Manual Pages Settings/REST, direct scripts, manual DNS/registrar, external charity DNS | Can bypass 120 and concurrency locks. Must be included in owner-controlled procedure and drift audit. |

For the evidence behind the register, inspect the actual workflow and helper
code, not only the catalog title or comments. Existing documentation requiring
alignment includes `.claude/skills/ffc-cutover/SKILL.md`,
`.claude/skills/pages-custom-domain-https/SKILL.md`,
`.claude/skills/charity-onboarding/SKILL.md`,
`.claude/skills/wordpress-to-pages-migration/SKILL.md`,
`.claude/routines/onboarding-conductor.md`, and
`docs/charity-onboarding-lifecycle.md`. Audit linked admin-site instructions
and external template/legacy workflows too. For Actions-published sites, GitHub
[documents](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site)
that a source CNAME does not configure the domain; branch-published sites
differ. A CNAME marker nevertheless signals impending cutover and should
trigger the gate before merge. Never claim 120 alone protects all paths.

References:
[GitHub Teams API](https://docs.github.com/en/rest/teams/teams),
[team repository access](https://docs.github.com/en/organizations/managing-user-access-to-your-organizations-repositories/managing-repository-roles/managing-team-access-to-an-organization-repository),
[Actions security settings](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/enabling-features-for-your-repository/managing-github-actions-settings-for-a-repository).
