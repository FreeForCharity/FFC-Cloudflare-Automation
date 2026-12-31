# Pre-deployment volunteer access: cutover gate

This is the **canonical workflow 120 gate**, part of
[the pre-deployment team design](https://github.com/FreeForCharity/FFC-Cloudflare-Automation/issues/2190).
It does not create a team, grant Write, invite volunteers, or decide that any
repository is eligible for Write. The proposed team slug is
`ffc-predeployment-volunteers`. Eligibility and reviewed grant are separate.

## Canonical sequence

- [120](../.github/workflows/120-bulk-cutover-to-github-pages.yml) already runs a
  public read-only readiness check. Its existing `github-prod` approval job now
  removes the selected repositories' association with the **one** training team
  before changing the domain file or CUSTOM_DOMAIN, and before the DNS job can
  proceed, including `skip_cname=true` DNS-only and `skip_dns=true` CNAME-only
  calls. The pre-approval summary names this access change. Both halves switched
  off still does nothing. Dry runs never invoke the removal helper.
- [The Python helper](../scripts/predeployment-cutover-gate.py) uses the same
  existing gated Key Vault writer identity, through `GH_TOKEN`; no new
  credential. It independently verifies that the authenticating user is an
  active FFC organization owner and enumerates organization teams with complete
  pagination. Before rollout a genuinely nonexistent team is a verified no-op
  only when the authorized inventory and a direct 404 agree. A denied lookup
  cannot count as absence.
- For an existing team, the helper requires the expected identity and no parent
  or child teams, fully enumerates the team's repositories, checks each target's
  repository identity/admin access and corroborates direct team access. Only the
  exact target association is deleted, using
  [GitHub's team repository endpoint](https://docs.github.com/en/rest/teams/teams#remove-a-repository-from-a-team),
  not the repository itself. The helper rechecks team identity, complete team
  repository inventory, and each target's direct status afterwards, failing
  closed on disagreement. It does not print credentials, API response bodies
  or member identities.
- The credential must actually have the requisite organization member-read and
  repository administration-write/metadata permissions. A successful
  authentication probe alone does not prove those scopes.
- If the helper fails, no CNAME/DNS switch runs on that invocation. If a batch
  experiences partial successful revocations, those stay removed; rerun after
  correcting the failure. Never automatically restore Write during a retry.
  If an operator declines a later DNS step or a later step fails, team access
  remains removed (safe hold). Resume the cutover or separately reconsider
  eligibility instead of silently regranting it.

## Limits and rollout prerequisites

This gate is not an organization-wide permission enforcement system.

- The managed grant/reconciliation workflow must use the **same entire-workflow**
  concurrency group as 120 (`bulk-cutover-github-pages`,
  `cancel-in-progress: false`). Do not manually restore team associations while
  a cutover is in progress. A shared concurrency group cannot intercept manual
  GitHub/Cloudflare changes or workflows outside that group.
- GitHub access is additive. Removal of this team's repository association does
  not remove independent direct grants (including workflow 729), organization
  owners/base roles, or other teams. Audit effective member permissions and
  distinguish pre-deployment-only volunteers from independently approved site
  maintainers. Do not silently revoke those other grants. Organization base
  Write would defeat this design. Keep the dedicated team unnested and limited
  to authorized volunteers.
- **Alternate activation paths remain a rollout blocker:** workflow
  [701](../.github/workflows/701-website-provision.yml) may write apex/www DNS for
  a controlled zone even when its repository already exists; workflow
  [103](../.github/workflows/103-enforce-domain-standard.yml) explicitly points
  apex/www at Pages; generic workflows 112 and 128 and manual Pages/CNAME/DNS
  changes can bypass 120. Before those pathways can activate a repository that
  is in this cohort, the same owner-reviewed revocation and absence check must
  be run first or those pathways must be guarded by equivalent logic. The
  review must classify out-of-band changes/drift and avoid regranting a site in
  a half-completed cutover. Existing workflow 720 can create a new custom-domain
  repo, which must never enter this team. Merely enabling the default github.io
  preview via 746/732, or normal repository deployment, is not a go-live event.
- Before granting Write: verify the pre-deployment classification, review
  existing maintainers and team hierarchy, require mandatory independent review
  and status checks, protect the default branch, and verify workflow/secret,
  runner, environment and production-deployment isolation with a non-maintainer
  account. The existing org-wide PR rules alone do not establish this.
- Test the complete contract on an approved safe repository: preview changes no
  team access; live 120 gate removes its exact association before activation;
  denied/missing/unknown API state prevents the switch; other teams/memberships
  remain intact. Check actual user Write access before and after, including
  independent rights separately. Until those tests and alternative-path guards
  are reviewed, do not grant the fleet-wide cohort Write access.

The tests in
[the workflow logic suite](../tests/workflow-logic/test_120_predeployment_access_gate.py)
exercise mocked REST behavior and the workflow dependency graph, not a live
grant, revocation or deployment.
