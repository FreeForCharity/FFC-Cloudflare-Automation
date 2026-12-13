// Temp: compare the live WordPress site's own inventory (REST + sitemaps) with the copy's files.
import fs from 'node:fs'
import path from 'node:path'
const [, , live, out, outDir] = process.argv // live origin, copy out dir, output dir
fs.mkdirSync(outDir, { recursive: true })
const res = {}
async function j(u) {
  const r = await fetch(u, { headers: { 'user-agent': 'Mozilla/5.0 FFC-parity' } })
  return { status: r.status, total: r.headers.get('x-wp-total'), body: r.ok ? await r.json().catch(() => null) : null }
}
async function all(type) {
  const items = []
  for (let p = 1; p < 30; p++) {
    const r = await j(`${live}/wp-json/wp/v2/${type}?per_page=100&page=${p}&status=publish`)
    if (!Array.isArray(r.body)) { if (p === 1) res[type + '_status'] = r.status; break }
    items.push(...r.body)
    if (r.body.length < 100) break
  }
  return items
}
const has = (u) => {
  const p = decodeURIComponent(new URL(u).pathname)
  const f = path.join(out, p)
  return fs.existsSync(f) && fs.statSync(f).isFile() ? 'file' : fs.existsSync(path.join(f, 'index.html')) ? 'page' : null
}
const media = await all('media')
res.media = media.map((m) => ({ url: m.source_url, mime: m.mime_type, inCopy: has(m.source_url) }))
res.mediaMissing = res.media.filter((m) => !m.inCopy)
for (const t of ['pages', 'posts', 'categories', 'tags', 'users']) {
  const x = await all(t)
  res[t] = x.map((i) => ({ link: i.link, slug: i.slug, count: i.count, status: i.status, inCopy: i.link ? has(i.link) : null }))
}
// sitemaps
const sm = []
async function walk(u, d = 0) {
  const r = await fetch(u, { headers: { 'user-agent': 'Mozilla/5.0' } })
  const t = await r.text()
  sm.push({ u, status: r.status })
  for (const m of t.matchAll(/<loc>([^<]+)<\/loc>/g)) {
    const l = m[1].replace(/&amp;/g, '&')
    if (/sitemap.*\.xml/.test(l) && d < 3) await walk(l, d + 1)
    else sm.push({ u: l, inCopy: has(l) })
  }
}
for (const s of ['/sitemap.xml', '/wp-sitemap.xml', '/sitemap_index.xml']) await walk(live + s)
res.sitemaps = sm
// misc live endpoints
res.misc = {}
for (const p of ['/robots.txt', '/favicon.ico', '/ads.txt', '/.well-known/security.txt', '/humans.txt', '/feed/', '/wp-admin/', '/wp-login.php', '/?s=donate', '/apple-touch-icon.png']) {
  const r = await fetch(live + p, { redirect: 'manual', headers: { 'user-agent': 'Mozilla/5.0' } })
  const body = r.status === 200 && p.endsWith('.txt') ? (await r.text()).slice(0, 800) : ''
  res.misc[p] = { status: r.status, loc: r.headers.get('location'), body }
}
for (const u of ['http://www.state.nj.us/lps/ca/charfrm.htm', 'https://www.state.nj.us/lps/ca/charfrm.htm', 'https://www.njconsumeraffairs.gov/charities/']) {
  try { const r = await fetch(u, { redirect: 'follow', headers: { 'user-agent': 'Mozilla/5.0' } }); res.misc[u] = { status: r.status, final: r.url } } catch (e) { res.misc[u] = { err: String(e) } }
}
// live search works?
const s = await (await fetch(live + '/?s=donate', { headers: { 'user-agent': 'Mozilla/5.0' } })).text()
res.liveSearch = [...s.matchAll(/<h2 class="entry-title"><a href="([^"]+)"/g)].map((m) => m[1])
fs.writeFileSync(path.join(outDir, 'inventory.json'), JSON.stringify(res, null, 1))
console.log('media', res.media.length, 'missing', res.mediaMissing.length, 'pages', res.pages.length, 'posts', res.posts.length, 'sitemap urls', sm.length)
