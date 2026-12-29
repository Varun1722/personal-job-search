// Runs career-ops' job-board readers. Usage: node boards.mjs vendor/career-ops < request.json
// Request: { boards: [entry], companies: bool, fair: [{ name, careers_url }], cache: file }.
// Prints one JSON line per board: { name, group, jobs | error }.
import { readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const root = pathToFileURL(path.resolve(process.argv[2])).href;
const { loadProviders, resolveProvider } = await import(`${root}/providers/_registry.mjs`);
const { makeHttpCtx } = await import(`${root}/providers/_http.mjs`);
const { ATS_HOST_PATTERNS } = await import(`${root}/ats-vendor.mjs`);
const { boards, companies, fair, cache } = JSON.parse(readFileSync(0, 'utf8'));
const providers = await loadProviders(path.resolve(process.argv[2], 'providers'));

const print = (row) => new Promise((done) => process.stdout.write(`${JSON.stringify(row)}\n`, done));

async function read(entry, group, seconds) {
  const name = entry.name;
  let timer;
  try {
    const hit = resolveProvider(entry, providers, { skipIds: ['local-parser'] });
    if (!hit?.provider) return; // a company with no readable job board
    const late = new Promise((_, no) => { timer = setTimeout(() => no(new Error(`no answer in ${seconds}s`)), seconds * 1000); });
    const jobs = await Promise.race([hit.provider.fetch(entry, makeHttpCtx()), late]);
    await print({ name, group, jobs: jobs.map((j) => ({ ...j, description: (j.description || '').slice(0, 4000) })) });
  } catch (err) {
    await print({ name, group, error: String(err.message || err).slice(0, 200) });
  } finally {
    clearTimeout(timer);
  }
}

// The job board behind a link, as a career-ops entry. Only links on a known job-board host count.
function boardAt(link) {
  let url;
  try { url = new URL(link); } catch { return null; }
  const host = url.hostname, by = url.searchParams.get('utm_content');
  if (host === 'www.teamtailor.com' && by?.includes('.')) return { provider: 'teamtailor', careers_url: `https://${by}` }; // "powered by" link
  if (!ATS_HOST_PATTERNS.some((p) => p.test(host)) || /\.(js|css|png|jpe?g|svg|webp|ico|woff2?)$/i.test(url.pathname)) return null;
  const slug = url.searchParams.get('for') || url.pathname.match(/\/(?:v1\/boards|job-board|v0\/postings)\/([^/]+)/)?.[1];
  const home = slug && [['greenhouse.io', 'boards.greenhouse.io'], ['ashbyhq.com', 'jobs.ashbyhq.com'], ['lever.co', 'jobs.lever.co']].find(([h]) => host.endsWith(h));
  const entry = { careers_url: home ? `https://${home[1]}/${slug}` : link };
  try { return resolveProvider({ name: 'x', ...entry }, providers, { skipIds: ['local-parser'] })?.provider ? entry : null; } catch { return null; }
}

// Bought companies link to their buyer's board, and pages mention other firms: the board must carry the company's name or its site's.
function isTheirs(board, { name, careers_url }) {
  const address = decodeURIComponent(new URL(board.careers_url).host + new URL(board.careers_url).pathname).toLowerCase();
  const words = [...address.split(/[^a-z0-9]+/), ...address.split(/[/.]/).map((part) => part.replace(/[^a-z0-9]/g, ''))]; // "top-hat" is Top Hat
  const site = new URL(careers_url).hostname.split('.').slice(0, -1).filter((w) => !/^(www|careers?|jobs?|apply|boards|co|com)$/.test(w)).pop();
  const own = [name.replace(/\(.*?\)/g, '').toLowerCase().replace(/[^a-z0-9]/g, ''), site?.replace(/-/g, '')].filter((n) => n?.length > 1);
  return own.some((n) => words.some((w) => w === n || (n.length > 3 && w.startsWith(n)) || (w.length > 3 && n.startsWith(w))));
}

// A company's job board: its careers link, that page, or a jobs page one click further.
async function findBoard(company) {
  const link = company.careers_url;
  const open = async (u) => {
    const r = await fetch(u, { headers: { 'user-agent': 'Mozilla/5.0 (compatible; JobFinder/1.0; personal job search)' }, signal: AbortSignal.timeout(15000) });
    return { url: r.url, html: (await r.text()).replaceAll('\\/', '/').replace(/&(amp|#0?38);/g, '&').replaceAll('&#34;', '"') };
  };
  const onPage = ({ url, html }) => [url, ...(html.match(/https?:\/\/[^\s"'<>\\)]+/g) || [])].map(boardAt).find((b) => b && isTheirs(b, company));
  const direct = boardAt(link);
  if (direct) return direct;
  const page = await open(link).catch(() => null);
  if (!page) return null;
  const found = onPage(page);
  if (found) return found;
  const next = [...page.html.matchAll(/<a\b[^>]*href=["']([^"']+)["'][^>]*>([\s\S]{0,300}?)<\/a>/gi)]
    .filter((m) => /career|jobs?\b|opening|open (pos|role)|vacanc|positions|join us|hiring|work with us/i.test(`${m[1]} ${m[2].replace(/<[^>]+>/g, ' ')}`))
    .map((m) => URL.parse(m[1], page.url)?.href.split('#')[0]).filter((u) => u?.startsWith('http') && u !== page.url);
  for (const u of [...new Set(next)].slice(0, 2)) {
    const hit = await open(u).then(onPage, () => null);
    if (hit) return hit;
  }
  return null;
}

async function readFair(company) {
  const month = 30 * 24 * 3600 * 1000;
  let known = found[company.careers_url];
  if (!known || Date.now() - known.at > month) known = found[company.careers_url] = { at: Date.now(), board: await findBoard(company).catch(() => null) };
  if (known.board) await read({ name: company.name, ...known.board }, 'fair', 60);
}

// One request stream per site for boards; a small pool for company pages.
const lanes = Map.groupBy(boards, (b) => b.provider);
const work = [...lanes.values()].map(async (lane) => { for (const b of lane) await read(b, b.group, 240); });
if (companies) {
  const list = JSON.parse(readFileSync(new URL('companies.json', import.meta.url), 'utf8'));
  work.push(...Array.from({ length: 8 }, async () => { while (list.length) await read(list.shift(), 'companies', 60); }));
}
let found = {};
if (fair.length) {
  try { found = JSON.parse(readFileSync(cache, 'utf8')); } catch { /* first run */ }
  work.push(...Array.from({ length: 24 }, async () => { while (fair.length) await readFair(fair.shift()); })); // every company is its own site
}
await Promise.all(work);
if (Object.keys(found).length) writeFileSync(cache, JSON.stringify(found));
process.exit(0); // timed-out reads may still hold sockets open
