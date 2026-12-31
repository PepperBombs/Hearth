// Browser checks for web/ against tools/web_fixture.py. Nothing here talks to a real core or model.
//   HEARTH_FIXTURE  path of web_fixture.py       PLAYWRIGHT_CORE  folder of playwright-core
//   CHROME          headless Chrome executable   SHOTS            folder for screenshots (optional)
import { spawn } from 'node:child_process';
import { createRequire } from 'node:module';
import { createServer } from 'node:net';
import http from 'node:http';
import { mkdirSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
export const web = resolve(here, '../../web');
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE || 'playwright-core');
export const CODE = 'F1XT-F1XT-F1XT-F1XT-F1XT';
export const SHOTS = process.env.SHOTS;
if (SHOTS) mkdirSync(SHOTS, { recursive: true });

const freePort = () => new Promise((done) => {
  const s = createServer().listen(0, '127.0.0.1', () => { const { port } = s.address(); s.close(() => done(port)); });
});

const running = new Set();
process.on('exit', () => { for (const c of running) c.kill(); });
export async function fixture(...args) {
  const port = await freePort();
  const script = process.env.HEARTH_FIXTURE || resolve(here, '../../tools/web_fixture.py');
  const child = spawn('python3.11', ['-B', script, '--web', web, '--port', String(port), ...args], { stdio: ['ignore', 'pipe', 'inherit'] });
  running.add(child);
  child.once('exit', () => running.delete(child));
  await new Promise((ok, no) => { child.stdout.once('data', ok); child.once('exit', () => no(new Error('fixture did not start'))); });
  return { url: `http://127.0.0.1:${port}/`, stop: () => new Promise((done) => { if (!running.has(child)) return done(); child.once('exit', done); return child.kill(); }) };
}

// STUB, tests only: passes everything to the fixture except what `answer(req, res, body)` handles
// itself (returns true). It lets a test script the timing and shapes the fixture does not have.
export async function stubInFront(target, answer) {
  const to = new URL(target);
  const server = http.createServer((req, res) => {
    const parts = [];
    req.on('data', (d) => parts.push(d)).on('end', async () => {
      const body = Buffer.concat(parts);
      if (await answer(req, res, body.toString())) return;
      const headers = { ...req.headers, host: to.host };
      if (headers.origin) headers.origin = to.origin;
      http.request({ host: to.hostname, port: to.port, path: req.url, method: req.method, headers }, (r) => { res.writeHead(r.statusCode, r.headers); r.pipe(res); }).end(body);
    });
  });
  await new Promise((ok) => { server.listen(0, '127.0.0.1', ok); });
  return { url: `http://127.0.0.1:${server.address().port}/`, stop: () => new Promise((ok) => { server.close(ok); server.closeAllConnections(); }) };
}

export const launch = () => chromium.launch({ executablePath: process.env.CHROME, args: ['--no-sandbox'] });

// A page that records everything the CSP, the console and the network complain about.
// Its browser is set to Chinese on purpose: the interface must stay English anyway.
export async function open(browser, url, { size = [1440, 900], login = true, dark = false, hurry = 1 } = {}) {
  const context = await browser.newContext({ viewport: { width: size[0], height: size[1] }, hasTouch: size[0] < 760, colorScheme: dark ? 'dark' : 'light', locale: 'zh-CN', timezoneId: 'America/New_York' });
  const page = await context.newPage();
  const problems = [];
  const calls = [];
  page.on('console', (m) => { if (['error', 'warning'].includes(m.type())) problems.push(`${m.type()}: ${m.text()}`); });
  page.on('pageerror', (e) => problems.push(`exception: ${e.message}`));
  page.on('request', (r) => { if (r.url().includes('/api/')) calls.push({ method: r.method(), path: new URL(r.url()).pathname + new URL(r.url()).search, token: r.headers()['x-hearth-csrf'], body: r.postData() }); });
  await page.addInitScript(() => { window.cspHits = []; addEventListener('securitypolicyviolation', (e) => window.cspHits.push(`${e.violatedDirective} ${e.blockedURI}`)); });
  // The page's limits for a silent server are 15 to 65 s. `hurry` makes its long timers faster.
  if (hurry > 1) await page.addInitScript((n) => { const plain = window.setTimeout; window.setTimeout = (run, ms, ...more) => plain(run, ms >= 10000 ? ms / n : ms, ...more); }, hurry);
  await page.goto(url);
  if (login) { await page.fill('#login-code', CODE); await page.keyboard.press('Enter'); await page.waitForSelector('.pill a, .side a', { state: 'attached' }); }
  const shot = (name) => SHOTS && page.screenshot({ path: `${SHOTS}/${name}.png`, animations: 'disabled' });
  return { page, context, problems, calls, shot, csp: () => page.evaluate(() => window.cspHits) };
}

// STUB, tests only: holds the answers to one kind of request until the test lets them go, so the
// order of the answers is the test's choice and nothing depends on time. The fixture has done
// its work when `next()` resolves, unless `ask` is false: then the request never reaches it.
export async function hold(page, method, path, { times = Infinity, ask = true } = {}) {
  const ready = []; const wanted = []; let left = times; let seen = 0;
  await page.evaluate(() => {
    if (window.answers !== undefined) return;
    const plain = Response.prototype.json; window.answers = 0;
    Response.prototype.json = function json() { return plain.call(this).finally(() => setTimeout(() => { window.answers++; })); };
  });
  const matches = (url) => path.test(url.pathname + url.search);
  const handler = async (route) => {
    if (route.request().method() !== method || left <= 0) { await route.fallback(); return; }
    left--; seen++;
    const response = ask ? await route.fetch() : null;
    const item = {
      body: route.request().postDataJSON(),
      // Resolves when the page has read the answer, also if it then ignores it.
      async send(status, code) {
        const before = await page.evaluate(() => window.answers);
        await route.fulfill(status ? { status, json: { error: { code, message: 'x' } } } : { response }).catch(() => {});
        await page.waitForFunction((n) => window.answers > n, before);
      },
    };
    if (wanted.length) wanted.shift()(item); else ready.push(item);
  };
  await page.route(matches, handler);
  return { next: () => (ready.length ? Promise.resolve(ready.shift()) : new Promise((ok) => { wanted.push(ok); })), count: () => seen, stop: () => page.unroute(matches, handler) };
}

// Until everything that slides or fades in has arrived.
export const settled = (page) => page.evaluate(() => Promise.all(document.getAnimations().filter((a) => a.effect.getComputedTiming().endTime < Infinity).map((a) => a.finished.catch(() => {}))));

// What is cut off, wrapped, drawn over something else or too small to tap on the screen right now.
export const layoutFaults = (page) => page.evaluate(() => {
  const out = []; const root = document.querySelector('#sheet[open]') || document; const phone = innerWidth < 760;
  const box = (e) => e.getBoundingClientRect(); const name = (e) => `“${(e.textContent || e.getAttribute('aria-label') || e.id).trim().slice(0, 40)}”`;
  const seen = (e) => { const r = box(e); return r.width > 0 && r.height > 0 && !e.closest('[inert]') && getComputedStyle(e).visibility !== 'hidden' && !e.closest('details:not([open]) > :not(summary)'); };
  // Text that its own box scrolls, such as a long quote, is partly out of sight on purpose.
  const scrolled = (e) => { const q = e.closest('.confirm-quote, .clip'); return q && q.scrollHeight > q.clientHeight + 1; };
  const all = (q, from = root) => [...from.querySelectorAll(q)].filter(seen);
  for (const e of all('button, a, input, select, textarea, summary')) {
    const r = box(e);
    if (!e.closest('.tabs') && (r.right > innerWidth + 1 || r.left < -1)) out.push(`${name(e)} is cut off`);
    if (phone && r.height < 40 && e.type !== 'checkbox' && e.type !== 'radio' && !e.closest('.body')) out.push(`${name(e)} is ${Math.round(r.height)}px high`);
  }
  // Labels of the interface must be readable in full, on one line. Titles from the data may be shortened.
  for (const e of all('.btn, .tab, .opt, .badge, .chip, .pill a[aria-current] span, .fixture, .go .cut, .health .cut, .head h1, .head .kind .cut, .who-sub, .side-title, .facts dt, .props dt, .facet legend, .settings-row small')) {
    if (e.matches('.who h1') || e.closest('.chip .cut')) continue;
    if (e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).display !== 'inline') out.push(`${name(e)} is shortened`);
    const range = document.createRange(); range.selectNodeContents(e);
    if (e.matches('.btn, .tab, .badge, .pill a span') && new Set([...range.getClientRects()].filter((r) => r.width).map((r) => Math.round(r.top / 12))).size > 2) out.push(`${name(e)} wraps`);
  }
  for (const line of all('.head, .bottom, .ends, .tabs, .pill, .form-actions, .row, .chat-progress, .composer, .who-row, .ver-head, .settings-row, .seg, .notice, .kindline, .old-grant, .compare, .choice')) {
    const kids = [...line.children].filter(seen); const own = box(line);
    kids.forEach((a, i) => {
      const r = box(a);
      if (!line.matches('.tabs') && (r.right > own.right + 1 || r.left < own.left - 1)) out.push(`${name(a)} sticks out of its line`);
      for (const b of kids.slice(i + 1)) { const s = box(b); if (Math.min(r.right, s.right) - Math.max(r.left, s.left) > 1 && Math.min(r.bottom, s.bottom) - Math.max(r.top, s.top) > 1) out.push(`${name(a)} overlaps ${name(b)}`); }
    });
  }
  // Text must stay inside its own section, and nothing may be drawn over the page header.
  for (const p of all('.doc p, .sheet p')) {
    if (scrolled(p)) continue;
    const own = box(p.closest('section, .callout, .doc, .sheet')); const r = box(p);
    if (r.top < own.top - 1 || r.bottom > own.bottom + 1 || getComputedStyle(p).position === 'absolute') out.push(`${name(p)} is outside its section`);
  }
  const composer = document.querySelector('.composer'); const pill = document.querySelector('.pill');
  if (composer && pill && seen(pill) && box(composer).bottom > box(pill).top) out.push('the bottom bar covers the input');
  if (document.documentElement.scrollWidth > innerWidth) out.push('the page scrolls sideways');
  return [...new Set(out)];
});

let failed = 0;
export const check = (ok, text, detail = '') => { if (!ok) failed++; console.log(`${ok ? 'ok  ' : 'FAIL'} ${text}${ok || !detail ? '' : `\n       ${detail}`}`); };
// `node data.test.mjs sharing phones` runs only the sections whose name contains one of the words.
const only = process.argv.slice(2);
export async function section(name, run) {
  if (only.length && !only.some((w) => name.includes(w))) return;
  console.log(`\n# ${name}`);
  try { await run(); } catch (e) { check(false, `${name} stopped early`, String(e.message).split('\n').slice(0, 6).join('\n       ')); }
}
export const finish = () => { console.log(failed ? `\n${failed} failed` : '\nall passed'); process.exit(failed ? 1 : 0); };
