import fs from 'node:fs';
const G = JSON.parse(fs.readFileSync('grab.json', 'utf8')); fs.mkdirSync('out/grab', { recursive: true });
const UA = { 'user-agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0 Safari/537.36' };
const get = async (u) => { try { return await fetch(u, { headers: UA, signal: AbortSignal.timeout(30000) }); } catch (e) { return { status: 'ERR ' + e.message, url: u, text: async () => '' }; } };
const log = [];
await Promise.all([(async () => { for (const [n, u] of G.pages) { const r = await get(u); fs.writeFileSync('out/grab/' + n, r.arrayBuffer ? Buffer.from(await r.arrayBuffer()) : ''); log.push(['page', n, r.status, r.url]); if (String(r.status).startsWith('5')) break; await new Promise((x) => setTimeout(x, n.startsWith('img_') ? 1500 : 5000)); } })(),
 ...G.links.map(async (u) => { const r = await get(u); const t = await r.text(); log.push(['link', u, r.status, r.url, (/<title[^>]*>([^<]*)/i.exec(t) || [])[1]?.trim()]); })]);
fs.writeFileSync('out/grab/log.json', JSON.stringify(log, null, 1)); console.log(log);
