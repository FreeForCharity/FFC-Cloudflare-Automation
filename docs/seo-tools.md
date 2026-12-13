# SEO tools for FFC sites

Free, read-only SEO checks for every FFC website. Chosen by Clarke on 2026-12-13 ("Free stack
only"): first-party data from Google and Bing plus our own on-page audit, no paid SEO subscription.

| Workflow | What it answers                                                                                                            | Credential                                  | Schedule          |
| -------- | -------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------- | ----------------- |
| **758**  | Is each site readable by search engines? Titles, descriptions, headings, canonical, alt text, robots.txt, sitemap, https.  | none (public fetches)                       | weekly, Mon 07:45 |
| **507**  | How does Google see each site? Clicks, impressions, position, top pages, sitemap status, and which sites have no property. | Workspace SA (DWD, `webmasters`), Key Vault | monthly, 3rd      |

Both write only a job summary and an artifact. This repository is public, so its run summaries and
artifacts are too: 507 leaves search queries out unless dispatched with `include_queries=true`.

## Reading the 758 report

Errors stop a page from being found (noindex, robots.txt blocking the site, no sitemap, a sitemap
page that does not load, no title, site unreachable). Warnings make results worse (missing
description, no h1, no canonical, images without alt text, duplicate titles). Notices are nice to
have (structured data, og:image). An unreachable site is listed separately and never counted clean.

Most fixes belong in the site's FFC-EX repo, and many come from the templates, so a problem that
shows on many sites is usually one template fix.

## Planned next (not built yet)

- **Bing Webmaster Tools**: same report for Bing, which also feeds ChatGPT search and Copilot. Needs
  an API key generated in Bing Webmaster Tools by an FFC admin and stored in Key Vault. Bing can
  import every verified site straight from Search Console.
- **PageSpeed Insights**: speed and Lighthouse SEO scores per home page. Free, but needs an API key
  on the `ffc-api-prod` Google Cloud project stored in Key Vault.
- **Search Console onboarding**: add and verify missing sites (Site Verification API with a DNS TXT
  record through Cloudflare) and submit sitemaps. This is a write, so it gets a gated workflow.
- **IndexNow on deploy**: tell Bing about changed pages when a site deploys.
