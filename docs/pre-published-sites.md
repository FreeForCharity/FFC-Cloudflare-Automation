# The pre-published sites group

New volunteers start in one GitHub team, `pre-published-sites`. It holds every FFC charity site that
is still on a GitHub Pages address and not live yet, and its members can edit them. An approver
approves every change before it is merged. Clarke asked for it on 2026-12-29 ("because we're not
changing the live site") and 2027-01-02 ("a new pre published group that shows all the sites that
are on a GitHub pages URL and not live yet", and "Get the group ready and safe"). Tracking:
[issue 2190](https://github.com/FreeForCharity/FFC-Cloudflare-Automation/issues/2190).

The team's own Repositories page is the list. There is no second list to keep up to date.

## Which sites are in it

An `FFC-EX-*` repository is in the team when it is public, not archived, has GitHub Pages on, and
Pages has no address of its own for it, or only a `staging.` one. Such a site can only be seen at
`freeforcharity.github.io`. Two kinds stay out:

- **The stay-out list.** `stay_out` in
  [config/pre-published-sites.json](../config/pre-published-sites.json): FFC's own test site, spare
  copies of a site that is already live, wrong-name duplicates, and groups that left FFC or shut
  down. Each has its reason beside it. To leave another one out, add it there in a pull request.
  That file is public, so it names no people.
- **Sites with a saved key a volunteer could reach.** See below.

A repository with Pages off has nothing to show yet, so it comes in when Pages goes on.

## What keeps it safe

**No saved key within reach.** Anybody who can push to a repository can read the Actions keys its
workflows can read, before any review. So the run lists, by name only, the repository's own keys,
the organization's keys that are shared with it, and the keys of an environment that waits for no
reviewer. A site with one is not added, or is taken out, and the run says which key. A site whose
keys cannot be listed is not added either. Dependabot's and Codespaces' separate key lists are not
read.

To let such a site in: delete the key if nothing uses it, or move it to an environment that waits
for a named reviewer. For an organization key, an organization owner opens **Settings**, **Secrets
and variables**, **Actions**, the key, **Repository access**, picks **Selected repositories**, and
leaves only the repositories whose workflows use it. Then run 761 again.

**An approver approves.** Each site in the team carries one more branch rule. A pull request needs
an approval from the `site-approvers` team, and a change pushed afterwards needs a new one. GitHub
never lets an author approve their own pull request. The rule applies to everybody with Write on
that site, so also to a volunteer who was given Write on it by name. It is not run for the Maintain
and Admin roles, so a charity's site manager and FFC's admins merge as before.

## What members can and cannot do

| They can, on the sites in the team                                              | They cannot                                                |
| ------------------------------------------------------------------------------- | ---------------------------------------------------------- |
| Make branches, open and edit pull requests, label, assign and close issues      | Change a site that is live                                 |
| Merge a pull request once an approver approved it and **Test and Build** passes | Merge without an approver, push straight to `main`         |
| Start and re-run a site's Actions workflows                                     | Change settings, Pages, the domain, keys or who has access |

Leaving the team takes away only what the team gave. Access that a person or another team has on a
repository stays.

## Setting it up, in order

Each run shows its plan on the run page first. Nothing changes without a `github-prod` approval. Do
not start a step until the one before it has been checked.

| Step | Run                                                                                                                                                                                            | What it changes                                                                                                            | Undo                                                  |
| ---- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------- |
| 1    | Merge the two pull requests, [#2192](https://github.com/FreeForCharity/FFC-Cloudflare-Automation/pull/2192) and [#2191](https://github.com/FreeForCharity/FFC-Cloudflare-Automation/pull/2191) | Nobody's access                                                                                                            | Revert them                                           |
| 2    | 761, `dry_run=true`                                                                                                                                                                            | Nothing. Lists the sites                                                                                                   |                                                       |
| 3    | 754, `action=add team=site-approvers username=<both approvers> create_team=true dry_run=false`                                                                                                 | Makes the approvers team, with no site                                                                                     | Delete the team                                       |
| 4    | 761, `only=<one site> dry_run=false`                                                                                                                                                           | On that site only: checks keys, writes the rule, gives both teams Write. Makes the volunteers' team, with nobody new in it | 761, `action=take out only=<that site> dry_run=false` |
| 5    | 754, `action=add team=pre-published-sites username=<one volunteer> dry_run=false`                                                                                                              | That person can edit that one site                                                                                         | 754, `action=remove`                                  |
| 6    | The trial below, on that site                                                                                                                                                                  | One small change on a preview                                                                                              | Revert the change                                     |
| 7    | 761, `dry_run=false`                                                                                                                                                                           | The same as step 4 for every site                                                                                          | 761, `action=take out dry_run=false`                  |
| 8    | 754, for each volunteer                                                                                                                                                                        | Each person can edit every site in the team                                                                                | 754, `action=remove`                                  |

`action=take out` removes both teams from the site and then deletes the rule, so a site is back to
what it was. It does not remove people from the teams or anybody's own access.

**The trial.** It is passed when all five are seen on the one site:

1. The volunteer opens a pull request that changes a page and a file under `.github/`, and GitHub
   does not let them merge it.
2. A second volunteer's approval, if there is one, does not open the merge.
3. An approver's approval does, and a push after it closes it again.
4. A merge by FFC's own account goes through the merge queue as before, with no approval.
5. After `action=take out`, the volunteer can no longer push, and the rule is gone.

If 4 waits for an approval, stop: the rule would hold up every other change FFC makes to these
sites.

## How it stays right

- **[Workflow 761](../.github/workflows/761-pre-published-sites-group.yml)** with `dry_run=false`
  makes the teams and the rule match again: new sites in, live sites out, one approval for all.
- **Going live:** workflow 120 takes the site out of the volunteers' team in the same job that
  connects the domain. The approver rule stays until the next 761 run removes it.
- **Every other route** (701, 103, or somebody in a repository's Pages settings) is caught by 761's
  daily check. It changes nothing and waits for no approval. It goes red, and 740 opens an issue,
  when a live site is still in the team, a new site is missing, a key turned up where the check may
  list keys, or a site has lost its approver rule. Between steps 4 and 7 it is red because the other
  sites are missing.

## Adding a volunteer

Workflow 754, which also sends the organization invitation when they are not a member yet:

```text
754  action=add  team=pre-published-sites  username=<login>  dry_run=true    # the plan
754  action=add  team=pre-published-sites  username=<login>  dry_run=false   # approve the gate
```

Charity-side site managers do not need this team. They get access to their own repository
through 729.
