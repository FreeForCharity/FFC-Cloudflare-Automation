---
name: public-metrics-refresh
description:
  Recount the charities, domains and live websites Free For Charity supports, and publish them on
  freeforcharity.org, in the annual report and on Candid. Use when someone asks how many charities,
  nonprofits, domains or sites FFC serves, wants numbers for a post, report or grant, says a count
  looks wrong or too low, or it is time for the monthly or January refresh.
---

# Refresh the public impact numbers

Never answer a count from memory, a page, or one system. No single system lists every charity.
Definitions and commands: `docs/runbooks/public-metrics-refresh.md`.

## 1. Know what each source misses

| Source                       | Proves                                 | Misses                                              |
| ---------------------------- | -------------------------------------- | --------------------------------------------------- |
| WHMCS charity products       | An approved charity service            | Hosting customers who never applied                 |
| WHMCS domains                | A registered domain                    | Charities that keep their domain elsewhere          |
| `sites-list/sites_list.json` | A site answers, and where it is hosted | Service with no website; parked pages can look live |
| `FFC-EX-*` repositories      | We build or keep the site              | Sites we only host                                  |
| WPMU DEV and hosting servers | We host the site                       | Who the customer is                                 |

## 2. Run and read

1. Refresh the inventory first if its last commit is over a week old (`sites-list-refresh`).
2. Run workflow 220 on `main`.
3. **Read every left-out group before the totals.** A group holding real charities means a rule is
   wrong. Fix the rule in `scripts/whmcs-served-metrics.ps1` with a test; never adjust the number.

| Left-out group                                       | Question to ask                                  |
| ---------------------------------------------------- | ------------------------------------------------ |
| Supporting product, not a known nonprofit            | Is it a charity we failed to recognize?          |
| Domain, owner not shown to be a nonprofit            | Same, most of all for active `.org` names        |
| Live site with no active customer record             | Counted this year. Should it get a WHMCS record? |
| Accepted, onboarding only                            | Did any receive a service we never recorded?     |
| `excluded-unknown-status` or an unclassified product | Stop. Classify it, then run again.               |

## 3. Compare before publishing

Compare each headline with the last published value. If one moves by more than 10%, name the group
that moved it. If nobody can, do not publish.

If Clarke says a number looks wrong, treat it as evidence: look for a missing source before
defending the count.

## 4. Publish

Follow the runbook: `refresh-impact.mjs`, the Candid sheet, tests, pull request. Sites on unknown
hosting count only after someone opens them and adds them to `verified-live-sites.json`.

## Do not

- Print customer names, client ids or domains to a workflow log. This repository is public.
- Count an accepted application in any year but the one it was accepted in.
- Compare two years without saying which one includes charities that have no dated record.
