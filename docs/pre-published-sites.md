# The pre-published sites group

New volunteers start in one GitHub team, `pre-published-sites`. It holds every FFC charity site that
is still on a GitHub Pages address and not live yet, and gives its members Write on them. Clarke
asked for it on 2026-12-29 ("because we're not changing the live site") and 2027-01-02 ("a new pre
published group that shows all the sites that are on a GitHub pages URL and not live yet").
Tracking: [issue 2190](https://github.com/FreeForCharity/FFC-Cloudflare-Automation/issues/2190).

The team's own Repositories page is the list. There is no second list to keep up to date.

## Which sites are in it

An `FFC-EX-*` repository is in the team when it is public, not archived, has GitHub Pages on, and
Pages has no address of its own for it, or only a `staging.` one. Such a site can only be seen at
`freeforcharity.github.io`.

`stay_out` in [config/pre-published-sites.json](../config/pre-published-sites.json) names the few
that fit the rule and are still left out: FFC's own test site, spare copies of a site that is
already live, wrong-name duplicates, and groups that left FFC or shut down. Each has its reason
beside it. To leave another one out, add it there in a pull request. That file is public, so it
names no people.

A repository with Pages off has nothing to show yet, so it comes in when Pages goes on.

## How it stays right

- **[Workflow 761](../.github/workflows/761-pre-published-sites-group.yml)** compares the team with
  the rule. Run it with `dry_run=true` to read the list, and `dry_run=false` to make the team match:
  one `github-prod` approval covers every site. The first live run makes the team.
- **Going live:** workflow 120 takes the site out of the team in the same job that connects the
  domain.
- **Every other route** (701, 103, or somebody in a repository's Pages settings) is caught by 761's
  daily check. It changes nothing and waits for no approval. When a site that went live is still in
  the team, or a new site is missing, the check goes red and 740 opens an issue.

## What members can and cannot do

| They can, on the sites in the team                                                                                                            | They cannot                                                   |
| --------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------- |
| Make branches, open and edit pull requests, label, assign and close issues                                                                    | Change a site that is live                                    |
| Merge a pull request, their own included, once **Test and Build** passes and every review thread is resolved. No second person has to approve | Push straight to `main`, or merge with a failing check        |
| Start and re-run a site's Actions workflows, which publishes to its preview                                                                   | Change settings, Pages, the domain, secrets or who has access |

Merging alone is how the organization's branch rule is set for every FFC-EX site today: it asks for
no approvals. On a site in this team a bad merge reaches only the preview.

Members can edit workflow files like any other file, so a repository's Actions secrets are within
their reach. Keep credentials that matter out of FFC-EX repositories; the ones that do work on live
sites stay in this repository, where the team has no access.

Leaving the team takes away only what the team gave. Access that a person or another team has on a
repository stays.

## Adding a volunteer

Workflow 754, which also sends the organization invitation when they are not a member yet:

```text
754  action=add  team=pre-published-sites  username=<login>  dry_run=true    # the plan
754  action=add  team=pre-published-sites  username=<login>  dry_run=false   # approve the gate
```

Charity-side site managers do not need this team. They get access to their own repository
through 729.
