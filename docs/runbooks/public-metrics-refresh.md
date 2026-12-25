# Refresh the public impact numbers

How the figures on freeforcharity.org, in the annual report and on Candid are produced. Anyone who
follows these steps with the same inputs gets the same numbers. Nothing is typed in by hand.

## What each number means

| Public number               | Definition                                                                                                                               | Source               |
| --------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- | -------------------- |
| Nonprofits served in a year | Distinct nonprofits with a **delivered** charity service or registered domain in force during the year, or an application accepted in it | Workflow 220 (WHMCS) |
| New nonprofits in a year    | Nonprofits first served that year                                                                                                        | Workflow 220         |
| Charity domains in a year   | Distinct registered domains owned by those nonprofits and in force during the year                                                       | Workflow 220         |
| Charity domains active now  | The same domains whose registration is active on the day of the run                                                                      | Workflow 220         |
| Live charity websites       | A nonprofit's own site that answers as `Live` and that we keep a repo for, host, or have opened and confirmed                            | `sites-list/`        |

**Delivered** means the order was accepted and the service existed. Fraud and pending records never
count. A cancelled record counts only if its order was accepted. For-profit clients and FFC's own
domains (`config/metrics-internal-domains.json`) are excluded. The rule is `Get-DeliveryVerdict` in
`scripts/whmcs-metrics-common.ps1`, pinned by `tests/whmcs-served-metrics.Tests.ps1`.

**Who is a nonprofit.** A customer with a charity or onboarding product, or one whose domain has a
charity site repository in the inventory. The second test matters because many hosting customers
never filed an onboarding order.

**Charities with no customer record.** Some charities have a live site we host or build and nothing
active in WHMCS. The report matches live sites to customers by organization name and adds the
unmatched ones to today's count and this year's count. Nothing dates them, so past years are a
little low. Creating their WHMCS records is the lasting fix.

**Accepted is served, in the year of acceptance** (Clarke, 2026-12-24). Accepting an application
means FFC worked with the charity to form and formalize. It does not repeat in later years while the
record stays open. `onboardingOnly` is the part of the served count that rests on this alone.

Each WHMCS product is classified by id in `config/metrics-charity-products.json`. When someone adds
a product, the report stops with an error until it is classified there.

"In force during the year" is not a year-end count: a domain that lapsed in March still counts for
that year. Do not label it "at the end of".

## Refresh

1. Run the report. It is read-only and needs no approval:

   ```bash
   gh workflow run 220-whmcs-served-metrics.yml --ref main
   ```

2. Download its result, `whmcs_served_metrics.json`, from the run's artifact. Use the run id from
   `gh run list --workflow 220-whmcs-served-metrics.yml`:

   ```bash
   gh run download <run-id> --name whmcs_served_metrics
   ```

3. In `FFC-IN-freeforcharity.org`, run the refresh script. It rewrites every data file the pages
   read, including the Candid paste sheet:

   ```bash
   node scripts/refresh-impact.mjs --served whmcs_served_metrics.json \
     --sites sites_list.json --sites-date YYYY-MM-DD --internal metrics-internal-domains.json
   node scripts/candid-update.mjs
   node scripts/build-search-index.mjs
   ```

   `sites_list.json` is `sites-list/sites_list.json` here, and `--sites-date` is the date of its
   last commit. Copy the report into that repository as `docs/metrics/whmcs_served_metrics.json`
   first, so the numbers can be rebuilt from public files.

4. Open a pull request there. Its tests fail if any page, data file or paste sheet disagrees.
5. After the merge, paste the changed rows from `docs/candid-update.md` into Candid.

## When

- **Monthly**, for the year-to-date figures.
- **In the first week of January**, for the final figures of the year that just ended. Until then,
  call the current year "year to date".

## Reading a surprising result

The run also lists how many records were counted and how many were excluded, by reason. Check that
table first. `excluded-unknown-status` above zero means WHMCS returned a status the rule does not
know: classify it in `Get-DeliveryVerdict` before you publish anything.
