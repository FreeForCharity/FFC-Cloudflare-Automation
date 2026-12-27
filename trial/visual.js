const { chromium } = require('playwright');
(async () => {
  const url = process.env.URL;
  const placeholder = String(process.env.SMOKE_PLACEHOLDER || '').toLowerCase() === 'true';
  // Preview = no custom domain yet. The rules a live site must pass are
  // checked here as warnings. Skipping them meant that a site first heard
  // of them after its domain had moved (Dec 23-26 2026: 9 of 26 switches).
  // A staging.<domain> address is the same thing under a nicer name.
  const preview = String(process.env.SMOKE_MODE || '') === 'default' || /^https?:\/\/staging\./i.test(url);
  // Each comma-separated entry may list '|'-separated alternatives
  // (the footer standard moved /tos -> /terms-of-service; accept both).
  const requiredLinks = (process.env.SMOKE_REQUIRED_FOOTER_LINKS || '/privacy-policy,/terms-of-service|/tos')
    .split(',').map(s => s.trim()).filter(Boolean);
  const requireCookieConsent = String(process.env.SMOKE_REQUIRE_COOKIE_CONSENT || 'true').toLowerCase() !== 'false';

  const browser = await chromium.launch();
  const ctx = await browser.newContext({
    viewport: { width: 1366, height: 900 },
    userAgent: 'FFC-Smoke/1.0 (Playwright; +gh-actions)',
    ignoreHTTPSErrors: false,
  });
  const page = await ctx.newPage();
  page.setDefaultTimeout(45000);
  let resp = null;
  try {
    // 'load', not 'networkidle': pages with live payment/analytics
    // widgets (Stripe, Google Pay, Amplitude) beacon continuously and
    // never reach network silence (found on freedomrisingusa.org).
    resp = await page.goto(url, { waitUntil: 'load' });
    await page.waitForTimeout(1500); // let client-side UI (cookie banner) mount
  } catch (e) {
    console.error('navigation error:', e.message);
  }
  const status = resp ? resp.status() : 0;
  const title = await page.title().catch(() => '');
  const bodyText = await page.evaluate(() => document.body && document.body.innerText || '').catch(() => '');

  // ----- Compliance probes (DOM inspection) -----
  // 1) Footer present: any <footer> or [role="contentinfo"] with non-trivial text.
  //    Read EVERY footer, not only the first: faithful WordPress/Divi copies
  //    carry the theme's own <footer> first and the FFC standard footer after
  //    it. Each href is kept as written AND resolved to its path, so a
  //    relative `privacy-policy/` matches the required `/privacy-policy`.
  const footer = await page.evaluate(() => {
    const els = Array.from(document.querySelectorAll('footer, [role="contentinfo"]'));
    if (els.length === 0) return null;
    const hrefs = [];
    for (const el of els) {
      for (const a of el.querySelectorAll('a[href]')) {
        const raw = a.getAttribute('href') || '';
        hrefs.push(raw);
        try { const u = new URL(raw, location.href); if (u.origin === location.origin) hrefs.push(u.pathname); } catch (e) {}
      }
    }
    return {
      tag: els.map(el => el.tagName.toLowerCase()).join(','),
      text: els.map(el => el.innerText || '').join('\n').slice(0, 4000),
      hrefs: Array.from(new Set(hrefs)),
    };
  }).catch(() => null);

  // 2) Cookie-consent UI visible on first load. Multiple selectors because
  //    different libraries use different markup. We treat a visible banner OR
  //    a fixed-position element whose text mentions cookies as a hit.
  const cookieConsent = await page.evaluate(() => {
    const selectors = [
      '[id*="cookie" i]', '[class*="cookie-consent" i]', '[class*="CookieConsent" i]',
      '[aria-label*="cookie" i]', '[role="dialog"]',
      '#cookie-banner', '#cookieConsent', '.cookie-banner', '.cc-window',
    ];
    for (const sel of selectors) {
      const el = document.querySelector(sel);
      if (!el) continue;
      const rect = el.getBoundingClientRect();
      if (rect.width < 50 || rect.height < 30) continue;
      const txt = (el.innerText || '').toLowerCase();
      if (txt.includes('cookie') || txt.includes('consent') || txt.includes('privacy')) {
        return { selector: sel, text: txt.slice(0, 400) };
      }
    }
    return null;
  }).catch(() => null);

  // Donation surfaces across providers. Zeffy is FFC's PREFERRED
  // provider (0% fees; runs on Stripe under the hood — hence the
  // stripe/googlepay/amplitude beacons and the waitUntil note above).
  // Other providers (PayPal etc.) count as working-but-non-preferred:
  // real charity money flows through them, so they are never treated
  // as "no donations", but a standing migration issue tracks the move
  // to Zeffy.
  const PROVIDERS = [
    { name: 'zeffy', hosts: ['zeffy.com'] },
    { name: 'paypal', hosts: ['paypal.com', 'paypalobjects.com'] },
    { name: 'gofundme', hosts: ['gofundme.com'] },
    { name: 'givebutter', hosts: ['givebutter.com'] },
    { name: 'donorbox', hosts: ['donorbox.org'] },
    { name: 'givingfuel', hosts: ['givingfuel.com'] },
    { name: 'venmo', hosts: ['venmo.com'] },
  ];
  // A provider's address counts only where a gift can be made. Its help and
  // privacy pages, and its bare home page, take none: the cookie policy every
  // site ships links support.zeffy.com, and that alone passed 33 previews that
  // had no way to give (Dec 26 2026).
  const takesGifts = (u) => {
    try {
      const x = new URL(u, url);
      if (/^(support|help|developer)\./.test(x.hostname)) return false;
      if (x.pathname === '/' && !x.search) return false;
      return !/\/(legalhub|legal|privacy|privacy-full|privacy-policy|terms|terms-of-service|cookie-policy)(\/|$)/i.test(x.pathname);
    } catch (e) { return true; }
  };
  const donationSurfaces = (await page.evaluate((providers) => {
    const out = [];
    const provOf = (u) => {
      for (const p of providers) if (p.hosts.some(h => (u || '').includes(h))) return p.name;
      return null;
    };
    for (const f of document.querySelectorAll('iframe[src]')) {
      const p = provOf(f.getAttribute('src'));
      if (p) out.push({ provider: p, kind: 'embed', url: f.getAttribute('src') });
    }
    for (const a of document.querySelectorAll('a[href]')) {
      const p = provOf(a.getAttribute('href'));
      if (p) out.push({ provider: p, kind: 'link', url: a.getAttribute('href'), text: (a.innerText || '').slice(0, 60) });
    }
    for (const fm of document.querySelectorAll('form[action]')) {
      const p = provOf(fm.getAttribute('action'));
      if (!p) continue;
      // A donate button is a form: its address alone names no button, and
      // PayPal answers that with 404. Ask with the button's own hidden
      // fields, which is what a visitor's click sends.
      let probe = fm.getAttribute('action');
      try {
        const u = new URL(probe, location.href);
        for (const i of fm.querySelectorAll('input[type="hidden"][name]')) u.searchParams.set(i.getAttribute('name'), i.getAttribute('value') || '');
        probe = u.href;
      } catch (e) {}
      out.push({ provider: p, kind: 'form', url: fm.getAttribute('action'), probe });
    }
    return out;
  }, PROVIDERS).catch(() => [])).filter(s => takesGifts(s.url));
  // Donation surfaces often live on subpages (/membership, /donate)
  // rather than the homepage (first case: MCHS's PayPal membership
  // page). When the homepage shows nothing, sweep the sitemap routes'
  // served HTML (bounded) for provider hosts — a link, form or embed
  // anywhere on the site counts. <link> and <meta> do not: the
  // layout preconnects to Zeffy on every page.
  const sitewideProviders = new Set(donationSurfaces.map(s => s.provider));
  if (donationSurfaces.length === 0) {
    try {
      const base = url.replace(/\/$/, '');
      // On a preview the site sits under /<repo>/, and a sitemap may or
      // may not already say so. Never put that folder in twice.
      const folder = new URL(base).pathname.replace(/\/$/, '');
      let routes = [];
      try {
        const sm = await (await fetch(base + '/sitemap.xml')).text();
        routes = [...sm.matchAll(/<loc>([^<]+)<\/loc>/g)]
          .map(m => new URL(m[1]).pathname)
          .map(p => (folder && p.startsWith(folder + '/') ? p.slice(folder.length) : p));
        // Forty routes at most, those named for giving first: a large
        // site lists its donate page long after its fortieth.
        const giving = (p) => /donat|giv(e|ing)|support|member|contribut/i.test(p);
        routes = [...routes.filter(giving), ...routes.filter(p => !giving(p))].slice(0, 40);
      } catch { /* no sitemap */ }
      if (routes.length === 0) routes = ['/donate/', '/donations/', '/membership/', '/support/', '/give/'];
      for (const path of routes) {
        try {
          const html = await (await fetch(base + path)).text();
          const addresses = (html.match(/<(?!link\b|meta\b)[a-z][^<>]*>/gi) || [])
            .flatMap(tag => tag.match(/(?:https?:)?\/\/[^\s"'<>]+/gi) || [])
            .map(u => u.replace(/&amp;/g, '&')).filter(takesGifts);
          for (const p of PROVIDERS) {
            if (addresses.some(u => p.hosts.some(h => u.includes(h)))) {
              sitewideProviders.add(p.name);
              donationSurfaces.push({ provider: p.name, kind: 'page', url: base + path });
            }
          }
        } catch { /* route fetch failed; sitemap check covers that */ }
        if (sitewideProviders.size > 0) break;
      }
    } catch (e) { console.log('site-wide donation sweep skipped:', e.message); }
  }
  const zeffySurfaces = donationSurfaces.filter(s => s.provider === 'zeffy');
  const otherProviders = [...new Set(donationSurfaces.filter(s => s.provider !== 'zeffy').map(s => s.provider))];
  const donationEmbeds = zeffySurfaces.filter(s => s.kind === 'embed').map(s => s.url);

  // Known-bad markers that a 200 HTTP check would miss.
  const allowTemplateDefault = String(process.env.SMOKE_ALLOW_TEMPLATE_DEFAULT || '').toLowerCase() === 'true';
  const failureMarkers = [
    "There isn't a GitHub Pages site here", // GH Pages "site not found" page
    "Site not found",
    "404 Not Found",
    "This page could not be found",
    "Free For Charity | Reduce Costs, Increase Impact", // FFC template default
    "Reduce Costs, Increase Impact",
    "Apache",                                // unlikely in body, kept off
  ].filter(m => m !== "Apache")
    .filter(m => !(allowTemplateDefault && m.includes('Reduce Costs, Increase Impact')));
  const matches = failureMarkers.filter(m => bodyText.includes(m) || title.includes(m));

  const artifactsDir = process.env.GITHUB_WORKSPACE + '/artifacts';
  await page.screenshot({ path: artifactsDir + '/live-fullpage.png', fullPage: true });
  await page.screenshot({ path: artifactsDir + '/live-viewport.png', fullPage: false });

  // Evaluate compliance failures (unless placeholder mode).
  const complianceFailures = [];
  // What would fail this site once its own domain points here. Only a
  // preview collects these; on a live site the same findings are failures.
  const beforeSwitch = [];
  const liveRule = (text) => (preview ? beforeSwitch : complianceFailures).push(text);
  if (!placeholder) {
    if (!footer) {
      liveRule('No <footer> or [role="contentinfo"] element found in rendered page');
    } else {
      // Check each required policy link is present in the footer.
      const missing = requiredLinks.filter(needed =>
        !needed.split('|').some(alt => footer.hrefs.some(h => h.includes(alt)))
      );
      if (missing.length > 0) {
        liveRule(`Footer missing required policy links: ${missing.join(', ')}`);
      }
    }
    if (requireCookieConsent && !cookieConsent) {
      liveRule('No cookie-consent UI visible on first load (required because site likely uses analytics/cookies; set SMOKE_REQUIRE_COOKIE_CONSENT=false to skip)');
    }
  } else {
    console.log('Placeholder mode (SMOKE_PLACEHOLDER=true) — skipping compliance assertions.');
  }

  // Donation assertions — first-class: a charity site must never
  // silently lose its donation capability.
  const donationScope = String(process.env.SMOKE_DONATION_SCOPE || '');
  const requireDonation = String(process.env.SMOKE_REQUIRE_DONATION_EMBED || '').toLowerCase() === 'true';
  const donationChecks = [];
  if (requireDonation && donationEmbeds.length === 0) {
    complianceFailures.push('SMOKE_REQUIRE_DONATION_EMBED=true but no Zeffy iframe found on the page');
  }
  // Tri-state donation posture:
  //   no surfaces at all           -> HARD FAILURE (unless scope 'none')
  //   non-Zeffy provider(s) only   -> PASS + standing donation-migration issue
  //   Zeffy present                -> PASS (charity or ffc-interim per scope)
  //   manual                       -> the page that says how to give must answer
  if (!placeholder && donationSurfaces.length === 0 && donationScope === 'manual') {
    const givePage = url.replace(/\/$/, '') + (process.env.SMOKE_DONATION_PAGE || '/donate/');
    let giveStatus = 0;
    try { giveStatus = (await fetch(givePage, { redirect: 'follow' })).status; } catch (e) { console.log('donation page fetch failed:', e.message); }
    if (giveStatus === 200) console.warn(`::warning::Donations are declared "manual": this test cannot follow how this charity takes gifts. It only checked that ${givePage} answers.`);
    else liveRule(`Donations are declared "manual", but the page that says how to give answers ${giveStatus}: ${givePage}`);
  } else if (!placeholder && donationSurfaces.length === 0 && donationScope !== 'none') {
    liveRule('No donation capability detected (no Zeffy, PayPal, or other donation provider found). Wire a Zeffy campaign, or say in .github/smoke.config.json what this site does: {"donationScope": "manual"} if gifts come another way (a bank app code, a phone call, a cheque), {"donationScope": "none"} only if it intentionally takes no donations.');
  }
  // Every surface must be reachable, whatever the provider.
  for (const s of donationSurfaces) {
    if (s.kind === 'page') { donationChecks.push({ ...s, status: 200 }); continue; }
    try {
      const r = await fetch(s.probe || (s.url.startsWith('http') ? s.url : 'https:' + s.url), { method: 'GET', redirect: 'follow' });
      const { classifyDonationResponse } = require(process.env.GITHUB_WORKSPACE + '/scripts/classify-donation-response.cjs');
      const providerBody = r.status === 403 ? await r.text() : '';
      const verification = classifyDonationResponse({ provider: s.provider, status: r.status, server: r.headers.get('server') || '', body: providerBody, mitigated: r.headers.get('cf-mitigated') || '' });
      if (verification === 'unreachable' && r.status === 403) {
        // Record the block's shape so an unrecognised bot wall can be told apart from a dead form.
        const title = (providerBody.match(/<title>([^<]{0,80})<\/title>/i) || [])[1] || '';
        console.log(`${s.provider} 403 shape: server="${r.headers.get('server') || ''}" cf-mitigated="${r.headers.get('cf-mitigated') || ''}" title="${title.trim()}"`);
      }
      donationChecks.push({ ...s, status: r.status, verification });
      if (verification === 'automation-blocked') {
        console.warn(`::warning::${s.provider} blocked the automated donation probe with a bot challenge. Donation availability is UNVERIFIED by this run: ${s.url}`);
      } else if (verification === 'unreachable') {
        complianceFailures.push(`${s.provider} donation ${s.kind} unreachable (${r.status}): ${s.url}`);
      }
    } catch (e) {
      donationChecks.push({ ...s, status: 0 });
      complianceFailures.push(`${s.provider} donation ${s.kind} fetch failed: ${s.url} (${e.message})`);
    }
  }
  const donationInterim = donationScope === 'ffc-interim' && zeffySurfaces.length > 0;
  // Working-but-non-preferred: real donations flow via PayPal etc.,
  // no Zeffy yet -> tracked for migration, never failed.
  const nonpreferredOnly = zeffySurfaces.length === 0 && otherProviders.length > 0 && donationScope !== 'none';
  require('fs').writeFileSync(process.env.GITHUB_WORKSPACE + '/artifacts/donation-status.json',
    JSON.stringify({ scope: donationScope || 'undeclared', interim: donationInterim, nonpreferredOnly, providers: otherProviders, surfaces: donationChecks }, null, 2));

  const summary = {
    url, status, title,
    bodyLength: bodyText.length,
    failureMarkers: matches,
    placeholder,
    preview,
    beforeSwitch,
    footer: footer ? { tag: footer.tag, hrefCount: footer.hrefs.length, hrefs: footer.hrefs } : null,
    cookieConsent: cookieConsent ? { selector: cookieConsent.selector, textSnippet: cookieConsent.text } : null,
    donations: { scope: donationScope || 'undeclared', surfaces: donationChecks, verification: donationChecks.some(s => s.verification === 'automation-blocked') ? 'automation-blocked' : 'checked' },
    complianceFailures,
  };
  require('fs').writeFileSync(artifactsDir + '/visual-summary.json', JSON.stringify(summary, null, 2));
  console.log(JSON.stringify(summary, null, 2));

  await browser.close();

  if (status !== 200) {
    console.error(`::error::Visual: page status ${status} (expected 200)`);
    process.exit(1);
  }
  if (matches.length > 0) {
    console.error(`::error::Visual: failure markers found in rendered page: ${matches.join(' | ')}`);
    process.exit(1);
  }
  if (bodyText.trim().length < 50) {
    console.error(`::error::Visual: body text is only ${bodyText.length} chars — likely blank page`);
    process.exit(1);
  }
  // Said only once the page itself has proved good: a blank or missing page
  // breaks every rule at once, and is reported above. Workflow 120 in
  // FFC-Cloudflare-Automation reads these lines by their first words.
  for (const f of beforeSwitch) console.warn(`::warning::Before the switch: ${f}`);
  if (process.env.GITHUB_STEP_SUMMARY && preview && !placeholder) {
    const esc = (t) => String(t).replace(/</g, '&lt;');
    require('fs').appendFileSync(process.env.GITHUB_STEP_SUMMARY, ['## Before this site gets its own domain', '',
      ...(beforeSwitch.length
        ? ['After the switch these would fail the site, so settle them first:', '', ...beforeSwitch.map(f => `- ${esc(f)}`)]
        : complianceFailures.length
          ? ['This run found a fault, below. Nothing else stands in the way.']
          : ['Footer, cookie notice and donations all pass the rules for a live site.']), '', ''].join('\n'));
  }
  if (complianceFailures.length > 0) {
    for (const f of complianceFailures) {
      console.error(`::error::Compliance: ${f}`);
    }
    process.exit(1);
  }
  console.log('Visual + compliance checks passed.');
})();