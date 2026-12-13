# FFC-EX static-clone runbook (WordPress → Next.js static export)

The FFC-EX sites must be **faithful static clones of the live WordPress sites** (exact visuals, all
assets localized) served by each repo's **Next.js `output: 'export'`** build after WordPress is
decommissioned. The current staging builds are unfinished template scaffolds (see
[`ffc-ex-clone-fidelity-audit.md`](./ffc-ex-clone-fidelity-audit.md)). This runbook regenerates them
from the live sites.

## Pipeline

Four scripts in `scripts/`, plus the repo's own `next build`:

1. **`clone-site-static.mjs`** — mirrors the live site with `httrack` (strict containment: only the
   target domain's HTML, but pulls page assets/images even when CDN/S3-hosted, and Google Fonts),
   localizes links, repairs `srcset` (below), and writes `clone-report.json` (page count, localized
   image count, remaining external hosts, srcset counters). Read-only against the live site.

   **The `srcset` repair pass** — a third blind spot alongside the two in #902. httrack does not
   understand `srcset`: it treats the whole comma-separated attribute as one opaque URL,
   percent-encodes the separators, fetches that pseudo-URL, saves the 404 body under a filename
   built from the string, and points the attribute at that stub. Every responsive image then
   resolves to an HTML error page wearing an image extension, and the fabricated files are committed
   as assets. `localizeLegacyUrls` cannot repair it — the mangled reference is already relative and
   carries httrack's `https_/` form, not `https://` — and the mangling truncates the attribute's
   tail, so the real candidates are unrecoverable from the mirror. The pass therefore **re-fetches
   each page from the live site**, rebuilds its `srcset` from the real markup into `_ffc-assets/`
   (root-relative, as `localizeLegacyUrls` emits), and deletes httrack's fabricated files. Pages
   whose live and mirrored attribute counts disagree are reported and their collapsed attributes
   dropped, so the plain `src` still renders.

   This shipped broken once: FFC-EX-canadatokeywestcoastalrun.org#68 went green with 167 collapsed
   attributes and 37 fabricated files, because `next build` succeeds either way.

2. **`integrate-clone-into-nextjs.mjs`** — drops the clone into the repo's `public/` and moves the
   template's `src/app/**/page.*` routes aside (to a `_disabled_template_routes/` backup) so they
   don't collide with the clone's pages. With `output: 'export'`, `next build` copies `public/`
   verbatim into `out/`, so the export ships the exact clone. Writes `public/CNAME` (apex).

   The end state is a repo with **zero app routes**, and that is correct — `next build` succeeds
   with `src/app` holding only `layout.tsx` (verified on Next 16.2.12; the route table is just the
   framework's `/404`). Any surviving route would risk colliding with a cloned path and would export
   a stray page into the published site. The script used to write a `_clone-host/page.tsx` sentinel
   claiming to guarantee a route; underscore-prefixed folders are private in the App Router, so it
   never was one, and it was removed in #905.

   On an httrack clone it also (2026-12-13, from the veterans.onlineimpacts.org copy): deletes
   httrack's "Page has moved" redirect stubs that nothing links to and the 404 pages httrack saved
   under `wp-content/`; strips WordPress head plumbing (EditURI/xmlrpc, oEmbed and feed alternates,
   `wp-json`, shortlink, generator, wp-emoji, Forminator's `admin-ajax.php` nonce request at load,
   httrack's "Mirrored from" comments); wires every message form (Forminator, Divi contact, …) to
   open the visitor's mail app addressed to the charity — the address is written into one inline
   script; search, sign-in and off-site forms (PayPal, Stripe, Zeffy) are untouched; and rewrites
   root-relative URLs (`srcset="/_ffc-assets/…"`, the FFC footer's `/privacy-policy/`) to
   page-relative ones so the copy also works under the github.io base path. The form address is
   `--contact-email` when given, otherwise the `mailto:` the copy publishes on the most pages; with
   forms and neither, the forms are left alone and the run prints a `::warning::`.

3. **`sync-runtime-assets.mjs`** — mirrors the assets that only appear at runtime. httrack fetches
   what it can see in markup; Elementor / Essential Addons / ElementsKit assemble content-hashed
   webpack chunk URLs in JavaScript, so those are absent from the mirror and every widget depending
   on them dies silently. This drives each page in a browser, fetches whatever 404s, and repeats
   until a round finds nothing new (a fresh chunk routinely requests further chunks). Run it between
   steps 1 and 2.

   Its static pass also self-hosts fonts: Divi's inline `@font-face` URLs on fonts.gstatic.com,
   httrack's relative `../fonts.gstatic.com/…` references it never downloaded, and font stylesheets
   linked from fonts.bunny.net (Forminator) or fonts.googleapis.com. A font it cannot fetch keeps
   its live URL and is reported, not fatal. It also repairs httrack's mangling of `new URL(e)` into
   `new URL(/e)`, which leaves the script unparseable.

4. **`next build`** in the FFC-EX repo → `out/` is the deployable static clone.

5. **`verify-no-legacy.mjs`** — the cutover gate. Loads every exported page with all requests to the
   live host aborted, and fails on a surviving legacy dependency **or** a missing local asset.

Steps 3 and 5 need a browser. This repo is deliberately dependency-free, so install Playwright just
for the run:

```bash
npm i --no-save playwright && npx playwright install --with-deps chromium
```

## Steps (per domain)

```bash
# 1. Clone the live site (run from this automation repo; httrack required)
node scripts/clone-site-static.mjs \
  --domain browncanyonranch.org --out /tmp/clone/bcr --depth 8 --exclude /beta

# 2. Mirror the assets only requested at runtime
node scripts/sync-runtime-assets.mjs \
  --domain browncanyonranch.org --dir /tmp/clone/bcr/browncanyonranch.org

# 3. Integrate into a checkout of the matching FFC-EX repo
node scripts/integrate-clone-into-nextjs.mjs \
  --clone /tmp/clone/bcr/browncanyonranch.org \
  --repo  ../FFC-EX-browncanyonranch.org \
  --domain browncanyonranch.org   # [--contact-email info@<domain>]

# 4. Build in the FFC-EX repo
cd ../FFC-EX-browncanyonranch.org
npm ci && npm run build      # produces out/ (the static clone)

# 5. Gate: prove the clone no longer needs the live host at all
node ../FFC-Cloudflare-Automation/scripts/verify-no-legacy.mjs \
  --domain browncanyonranch.org --dir out

npx serve out                # spot-check vs the live site, then commit + PR
```

## Verification gate (before any cutover)

- **`verify-no-legacy.mjs` exits 0.** This is the authoritative gate. `clone-report.json` and a
  visual diff both miss two whole classes of dependency (#902): URLs inside entity-escaped Elementor
  JSON, and URLs JavaScript assembles at runtime. The second is why slopestohope.org shipped with
  its counter frozen at `0` for months — the page _looked_ right, it just showed the wrong number.
- `clone-report.json` `localizedImages` ≈ live image count (not 0).
- **`srcsetPagesUnalignable` is 0.** Non-zero means the live page and the mirror disagreed on
  attribute count, so those responsive images were dropped rather than repaired — re-clone before
  accepting. `srcsetArtifactsRemoved` records how many fabricated files were purged.
- Visual diff of the built `out/` homepage + key inner pages vs the live site.
- `remainingExternalHosts` reviewed: outbound `<a>` links are fine; asset hosts (fonts/CDN images)
  should be localized or consciously accepted. Note this field is a static scan of `src`/`href` only
  — treat a clean value as necessary, not sufficient.
- Only then run the cutover (workflow 120). **Do not bulk-cut-over** until each domain passes this
  gate.

## Running it as workflow 702 (what the gate approver sees)

`702. Domain - Deploy Static Clone to FFC-EX Repo` runs the pipeline above on a runner. It has one
human stop, the `github-prod` environment gate, and the reviewer sees nothing but the run name and
the run summary before clicking **Approve**. So the ungated `preflight` job, once every check has
passed, writes the whole plan into that summary under **"what approving the `github-prod` gate will
run"**: the resolved target repo, the credential the gate releases, every dispatch input, the steps
in order, and one unmissable line saying whether the run writes. The same verdict is posted as a
notice annotation beside the **Review deployments** button.

Read that line before approving:

- **`dry_run=true`** — nothing is written and there is **no gate**. The clone, the integration and
  the build all run in the ungated `build` job, and its last step only lists the files it _would_
  have committed. The gated `publish` job is skipped.
- **`dry_run=false`** — the run commits the clone to a **new** branch
  `clone/static-from-live-<timestamp>`, pushes it to the target repo, and opens a **draft** PR
  against `main`. Nothing is merged. The clone, integration, build and self-contained gate run in
  the ungated `build` job first; the `github-prod` gate appears only after they pass, and approving
  it runs only the `publish` job, whose summary records the branch and the PR URL.

A refused preflight (target missing, archived, already live, sibling repo, probe failure) prints no
plan, so a summary without that section is a run that never reached the gate. The plan calls out
each bypass flag separately, and they are **not** interchangeable: `force=true` is reported as
having skipped the live-site and probe-failure guards, and `force_sibling=true` as having skipped
the sibling-repo guard. `force` alone does not skip the sibling-domain scan — it is a read-only org
listing, and a deliberate re-clone is no reason to stop asking whether the org already hosts another
repo for this domain, one of which may be the charity's real site.

## Validation status

Proven end-to-end on **browncanyonranch.org**: clone = 55 pages / 87 images / 12.5 MB; the Next.js
`output: 'export'` build serves the exact live visuals (byte-identical render to the clone). The
integration script correctly disables colliding template routes (`contact`, `donate`, root) and the
build stays green.

## Known blocker (registrar track, separate)

WHMCS API calls from GitHub Actions runners are intermittently blocked by **Imunify360
bot-protection** (`Access denied … IPs should be whitelisted`) on `freeforcharity.org/hub`. EPP/lock
workflows may need retries or the Actions IP ranges whitelisted in Imunify360.
