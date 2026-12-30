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
export async function open(browser, url, { size = [1440, 900], login = true, dark = false } = {}) {
  const context = await browser.newContext({ viewport: { width: size[0], height: size[1] }, hasTouch: size[0] < 760, colorScheme: dark ? 'dark' : 'light', locale: 'zh-CN', timezoneId: 'America/New_York' });
  const page = await context.newPage();
  const problems = [];
  const calls = [];
  page.on('console', (m) => { if (['error', 'warning'].includes(m.type())) problems.push(`${m.type()}: ${m.text()}`); });
  page.on('pageerror', (e) => problems.push(`exception: ${e.message}`));
  page.on('request', (r) => { if (r.url().includes('/api/')) calls.push({ method: r.method(), path: new URL(r.url()).pathname + new URL(r.url()).search, token: r.headers()['x-hearth-csrf'], body: r.postData() }); });
  await page.addInitScript(() => { window.cspHits = []; addEventListener('securitypolicyviolation', (e) => window.cspHits.push(`${e.violatedDirective} ${e.blockedURI}`)); });
  await page.goto(url);
  if (login) { await page.fill('#login-code', CODE); await page.keyboard.press('Enter'); await page.waitForSelector('.pill a, .side a', { state: 'attached' }); }
  const shot = (name) => SHOTS && page.screenshot({ path: `${SHOTS}/${name}.png`, animations: 'disabled' });
  return { page, context, problems, calls, shot, csp: () => page.evaluate(() => window.cspHits) };
}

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
