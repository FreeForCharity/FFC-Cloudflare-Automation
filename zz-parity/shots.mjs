// Temporary parity capture: screenshot each page of the live site and of the local copy build.
import { chromium } from 'playwright';
import { readdirSync, statSync, existsSync, mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
const [domain, outDir, dest] = process.argv.slice(2);
const skip = /^(_next|_ffc-assets|wp-|feed|comments|category|author|tag|page|\d{4}|privacy-policy|cookie-policy|terms-of-service|donation-policy|free-for-charity-donation-policy|vulnerability-disclosure-policy|security-acknowledgements|accessibility|fonts\.|index\.php$)/i;
const pages = ['/'];
for (const n of readdirSync(outDir)) {
  const p = join(outDir, n);
  if (statSync(p).isDirectory() && !skip.test(n) && existsSync(join(p, 'index.html'))) pages.push(`/${n}/`);
}
const ip = join(outDir, 'index.php');
if (existsSync(ip) && statSync(ip).isDirectory())
  for (const n of readdirSync(ip)) if (existsSync(join(ip, n, 'index.html'))) pages.push(`/index.php/${n}/`);
const list = pages.slice(0, 12);
mkdirSync(dest, { recursive: true });
const browser = await chromium.launch();
const report = [];
for (const [side, base] of [['live', `https://${domain}`], ['copy', 'http://127.0.0.1:4173']]) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 }, userAgent: 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/130 Safari/537.36' });
  for (const p of list) {
    const page = await ctx.newPage();
    const slug = p === '/' ? 'home' : p.replace(/^\/|\/$/g, '').replace(/[^a-z0-9]+/gi, '-');
    let status = null, err = null;
    try {
      const r = await page.goto(base + p, { waitUntil: 'networkidle', timeout: 45000 });
      status = r ? r.status() : null;
      await page.waitForTimeout(1500);
      await page.evaluate(async () => { for (let y = 0; y < document.body.scrollHeight; y += 700) { window.scrollTo(0, y); await new Promise((r) => setTimeout(r, 120)); } window.scrollTo(0, 0); });
      await page.waitForTimeout(800);
      await page.screenshot({ path: join(dest, `${slug}--${side}.jpg`), fullPage: true, type: 'jpeg', quality: 45 });
    } catch (e) { err = String(e).slice(0, 200); }
    report.push({ page: p, side, slug, status, err });
    await page.close();
  }
  await ctx.close();
}
await browser.close();
writeFileSync(join(dest, 'report.json'), JSON.stringify({ domain, pages: list, report }, null, 2));
console.log(JSON.stringify(report));
