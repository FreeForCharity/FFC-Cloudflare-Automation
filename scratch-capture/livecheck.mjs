import { chromium } from 'playwright';
import fs from 'fs';
const urls = [
  'https://www.zeffy.com/en-US/donation-form/da2dd4cf-1027-4444-b602-c8656398436e',
  'https://www.zeffy.com/donation-form/da2dd4cf-1027-4444-b602-c8656398436e',
  'https://www.zeffy.com/embed/donation-form/da2dd4cf-1027-4444-b602-c8656398436e',
];
const out = { fetch: [], browser: [] };
for (const u of urls) {
  for (const ua of [undefined, 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36']) {
    try { const r = await fetch(u, { redirect: 'follow', headers: ua ? { 'user-agent': ua } : {} }); out.fetch.push({ u, ua: !!ua, status: r.status, final: r.url, server: r.headers.get('server') }); }
    catch (e) { out.fetch.push({ u, ua: !!ua, error: String(e) }); }
  }
}
const b = await chromium.launch(); const p = await b.newPage();
for (const u of urls) {
  const resp = await p.goto(u, { waitUntil: 'domcontentloaded', timeout: 60000 }).catch((e) => null);
  await p.waitForTimeout(4000);
  out.browser.push({ u, status: resp?.status(), final: p.url(), title: await p.title(), text: (await p.evaluate(() => document.body.innerText)).slice(0, 200) });
}
await b.close();
fs.mkdirSync('live', { recursive: true });
fs.writeFileSync('live/zeffy.json', JSON.stringify(out, null, 2));
console.log(JSON.stringify(out, null, 2));
