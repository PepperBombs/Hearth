// The Ember page. The fixture's answers are canned; the STUB sections script shapes it lacks.
import { check, finish, fixture, launch, layoutFaults, open, section, stubInFront } from './lib.mjs';

const browser = await launch();
const wait = (page, ms = 250) => page.waitForTimeout(ms);
const log = (page) => page.locator('#log').innerText();
const dock = (page) => page.locator('.chat-dock').innerText();
const say = async (page, text) => { await page.fill('#chat-input', text); await page.keyboard.press('Enter'); };
const start = async (url, opts) => { const t = await open(browser, url, opts); await t.page.evaluate(() => { location.hash = '#/chat'; }); await t.page.waitForSelector('#chat-input'); await wait(t.page, 500); return t; };
const clean = async (t, name) => { const csp = await t.csp(); check(!t.problems.length && !csp.length, `${name}: no console errors or CSP violations`, [...t.problems, ...csp].join(' | ')); };
const idle = (page) => page.waitForFunction(() => !document.querySelector('.chat-progress'), null, { timeout: 20000 });

await section('a conversation', async () => {
  const f = await fixture(); const t = await start(f.url); const { page } = t;
  check(/was withdrawn/.test(await log(page)) && /no longer shared/.test(await log(page)), 'a withdrawn answer says why');
  await page.locator('.ref').first().click(); await page.waitForSelector('.doc');
  check(/#\/data\/mem_0+1\/1$/.test(page.url()) && /Storage plan/.test(await page.locator('.doc').innerText()), 'a source opens the memory at that version', page.url());
  await page.goBack(); await page.waitForSelector('#chat-input'); await wait(page, 400);
  await say(page, 'First question <b>bold</b>'); await page.waitForSelector('.chat-progress');
  check(/Stop/.test(await dock(page)), 'progress and a stop button show while waiting');
  await idle(page); await wait(page, 300);
  await say(page, 'A second question'); await wait(page, 400); await idle(page); await wait(page, 400);
  const text = await log(page);
  check(text.includes('First question <b>bold</b>') && text.includes('A second question') && (text.match(/A second question/g) || []).length === 1, 'several turns, each shown once');
  check(await page.locator('.ref').count() >= 3 && !(await page.locator('#log b').filter({ hasText: 'bold' }).count()), 'sources are listed and markup is text');
  await t.shot('chat-desktop');
  await say(page, 'Secret /withheld'); await idle(page); await wait(page, 400);
  check(await page.locator('.withheld-card').count() === 2 && !/Secret[\s\S]*No model wrote this/.test(await log(page)), 'text shown so far is removed when the answer is withheld');
  await page.getByRole('button', { name: 'New chat', exact: true }).first().click(); await wait(page);
  check(/Ask Ember something/.test(await log(page)), 'a new conversation starts empty');
  await say(page, 'No sources /denied'); await idle(page); await wait(page, 500);
  check(await page.locator('.conv-item').count() === 3 && !(await page.locator('.ref').count()), 'it is created on the first message');
  await page.getByRole('button', { name: 'Delete this chat' }).click(); await page.locator('#sheet').getByRole('button', { name: 'Delete permanently' }).click(); await wait(page, 500);
  check(await page.locator('.conv-item').count() === 2, 'and can be deleted');
  const sent = t.calls.filter((c) => c.path.includes('/ember/'));
  check(sent.every((c) => c.token) && sent.filter((c) => c.path.endsWith('/messages')).every((c) => Object.keys(JSON.parse(c.body)).join() === 'text'), 'the stream carries the token and only the typed text');
  await clean(t, 'conversation'); await t.context.close(); await f.stop();
});

await section('stopping and failures', async () => {
  const f = await fixture(); const t = await start(f.url); const { page } = t;
  await say(page, 'Slow /slow /denied'); await page.waitForSelector('.ember-text >> text=[FAKE SERVICE]', { timeout: 9000 }); await wait(page, 300);
  await page.locator('.side a', { hasText: 'My Data' }).click(); await page.waitForSelector('.row');
  await page.locator('.side a', { hasText: 'Chat' }).click(); await wait(page, 500);
  check(await page.locator('.chat-progress').count() === 1, 'the turn keeps running while another page is open');
  await page.getByRole('button', { name: 'Stop', exact: true }).click(); await idle(page); await wait(page, 500);
  check(/You stopped it here/.test(await log(page)) && t.calls.some((c) => c.path.endsWith('/cancel')), 'stopping keeps what the server kept');
  await say(page, 'Bad /error'); await wait(page, 300); await idle(page); await wait(page, 500);
  check(/didn’t finish/.test(await dock(page)) && /model on this computer isn’t available/.test(await dock(page)), 'a failed turn is explained'); await t.shot('chat-error-desktop');
  await say(page, 'Long /slow'); await page.waitForFunction(() => /[2-9] s/.test(document.querySelector('.elapsed')?.textContent)); await page.getByRole('button', { name: 'Stop', exact: true }).click(); await idle(page); await wait(page, 500);
  check((await page.locator('#log .stop-note').count()) === 2 && !(await page.locator('#log .ember-text').last().innerText()).trim(), 'a held answer can be stopped and leaves no text');
  const n = t.calls.filter((c) => c.path.endsWith('/messages')).length;
  await say(page, 'Cut /drop'); await wait(page, 300); await idle(page); await wait(page, 1500);
  check(/Can’t reach Ember/.test(await dock(page)) && !(await page.locator('.ember-text').last().innerText()).startsWith('[FAKE SERVICE] Cut'), 'a cut stream is explained');
  check(t.calls.filter((c) => c.path.endsWith('/messages')).length === n + 1, 'and nothing is sent again');
  await clean(t, 'failures'); await t.context.close(); await f.stop();
});

const sse = (event, data) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
const message = (n, more) => ({ message_id: `msg_${n}`, role: 'assistant', created_at: '2026-12-30T20:00:00.000000Z', withheld: false, text: `Message ${n}`, stop_reason: 'complete', sources: [], ...more });
const pause = (ms) => new Promise((ok) => { setTimeout(ok, ms); });

await section('STUB: an answer held until permissions are checked', async () => {
  const f = await fixture(); let hidden = false; let kept = [];
  const src = { memory_id: `mem_${'0'.repeat(31)}1`, title: null, version: 1, status: null, scope: 'project:demo' };
  const s = await stubInFront(f.url, async (req, res) => {
    if (/\/messages$/.test(req.url)) {
      res.writeHead(200, { 'Content-Type': 'text/event-stream; charset=utf-8' });
      res.write(': alive\r\n\r\n'); res.write(sse('status', { status: 'searching' })); res.write(sse('tool_call', { call_id: 'c1', tool: 'memory_search', state: 'finished', result_count: null, error: null })); res.write(sse('status', { status: 'generating' }));
      await pause(1200); res.write(sse('status', { status: 'checking' })); await pause(1200);
      kept = [{ message_id: 'u', role: 'user', created_at: '', withheld: false, text: 'A question' }, message(9, { text: 'An answer that came whole', sources: [src] })];
      res.write(sse('sources', { sources: [src] })); const done = Buffer.from(sse('done', { message: kept[1] })); // split inside a character
      res.write(done.subarray(0, 95)); await pause(50); res.end(done.subarray(95)); return true;
    }
    if (req.method === 'GET' && /conversations\/conv_[^/?]+(\?|$)/.test(req.url)) {
      const older = req.url.includes('before=');
      res.writeHead(200, { 'Content-Type': 'application/json' });
      const messages = older ? [message(1), message(2)] : [message(3), message(4), ...(hidden ? [kept[0], { message_id: 'msg_9', role: 'assistant', withheld: true, reason: 'core_unavailable', created_at: '' }] : kept)];
      res.end(JSON.stringify({ conversation_id: req.url.match(/conv_\w+/)[0], title: 'STUB', created_at: '', updated_at: '2026-12-30T20:00:00Z', busy: false, messages, before: older ? null : 'c1' })); return true;
    }
    return false;
  });
  const t = await start(s.url); const { page } = t;
  await page.getByRole('button', { name: 'Show earlier messages' }).click(); await wait(page, 300);
  const text = await log(page);
  check(text.indexOf('Message 1') >= 0 && text.indexOf('Message 1') < text.indexOf('Message 3') && !(await page.getByRole('button', { name: 'Show earlier messages' }).count()), 'earlier messages go in front');
  await say(page, 'A question'); await page.waitForFunction(() => /then checking permissions/.test(document.querySelector('.chat-dock').innerText));
  check(/appears all at once/.test(await dock(page)) && !/nothing|not found|no memories/i.test(await dock(page)), 'waiting without text says what is happening'); await t.shot('chat-held-desktop');
  await page.waitForFunction(() => /^Checking permissions/.test(document.querySelector('.chat-dock').innerText)); await idle(page); await wait(page, 300);
  check(/An answer that came whole/.test(await log(page)) && /its title isn’t shared with Ember/.test(await log(page)), 'an answer without any delta appears whole, a hidden title says so');
  hidden = true;
  await page.locator('.side a', { hasText: 'My Data' }).click(); await page.waitForSelector('.row'); await page.locator('.side a', { hasText: 'Chat' }).click(); await wait(page, 500);
  check(!/An answer that came whole/.test(await log(page)) && /can’t check whether/.test(await page.locator('[data-reason=core_unavailable]').innerText()), 'text that cannot be checked now is gone, with its own explanation'); await t.shot('chat-core-unavailable-desktop');
  await clean(t, 'held answer'); await t.context.close(); await s.stop(); await f.stop();
});

await section('STUB: a wait of more than 30 seconds', async () => {
  const f = await fixture(); let stopped = false;
  const s = await stubInFront(f.url, async (req, res) => {
    if (/\/cancel$/.test(req.url)) { stopped = true; res.writeHead(200, { 'Content-Type': 'application/json' }); res.end('{"cancelled":true}'); return true; }
    if (!/\/messages$/.test(req.url)) return false;
    res.writeHead(200, { 'Content-Type': 'text/event-stream; charset=utf-8' });
    res.write(sse('status', { status: 'searching' })); res.write(sse('tool_call', { call_id: 'c1', tool: 'memory_search', state: 'finished', result_count: null, error: null })); res.write(sse('status', { status: 'generating' }));
    for (let n = 0; !stopped && n < 600; n++) { await pause(100); if (n % 100 === 0) res.write(': alive\n\n'); }
    res.end(sse('done', { message: message(7, { text: '', stop_reason: 'cancelled' }) })); return true;
  });
  const t = await start(s.url, { size: [320, 568] }); const { page } = t;
  await say(page, 'A long one that takes a while'); await wait(page, 31000);
  const text = await dock(page);
  check(/\b3\d s\b/.test(text) && /then checking permissions/.test(text) && /appears all at once/.test(text) && await page.locator('.chat-progress .chat-tool').count() === 1, 'after 30 s the wait is still explained, with the time', text);
  const bad = await layoutFaults(page); check(!bad.length, 'and fits the smallest phone', bad.join(' | ')); await t.shot('chat-long-wait-320x568');
  await page.evaluate(() => { const now = Date.now; Date.now = () => now() + 60000; }); await wait(page, 1200);
  check(/1 min 3\d s/.test(await dock(page)), 'minutes are counted too', await dock(page));
  await page.getByRole('button', { name: 'Stop', exact: true }).click(); await idle(page); await wait(page);
  check(stopped, 'Stop ends it');
  await clean(t, 'long wait'); await t.context.close(); await s.stop(); await f.stop();
});

await section('STUB: a chat list that arrives late', async () => {
  const f = await fixture(); let lists = 0;
  const s = await stubInFront(f.url, async (req, res) => {
    if (req.method !== 'GET' || !/\/ember\/conversations\?/.test(req.url) || lists++) return false;
    await pause(1500); res.writeHead(200, { 'Content-Type': 'application/json' }); res.end('{"items":[],"next_cursor":null}'); return true;
  });
  const t = await open(browser, s.url); const { page } = t;
  await page.evaluate(() => { location.hash = '#/chat/new'; }); await page.waitForSelector('#chat-input');
  await say(page, 'First message /slow /denied'); await wait(page, 2500);
  check(await page.locator('.chat-progress').count() === 1 && lists >= 2 && await page.locator('.conv-item[aria-current]').count() === 1 && !/No chats yet/.test(await page.locator('.chat-side').innerText()), 'an older, late list does not remove the new chat', await page.locator('.chat-side').innerText());
  await page.getByRole('button', { name: 'Stop', exact: true }).click(); await idle(page);
  await clean(t, 'late list'); await t.context.close(); await s.stop(); await f.stop();
});

await section('states', async () => {
  for (const [args, words, name] of [[['--ember', 'down'], /Ember isn’t running/, 'ember-down'], [['--model', 'missing'], /There is no model file yet/, 'model-missing'], [['--model', 'loading'], /The model is loading/, 'model-loading']]) {
    const f = await fixture(...args); const t = await start(f.url); const { page } = t;
    check(words.test(await page.locator('.view').innerText()), `${name} is explained`); await t.shot(name);
    if (name !== 'model-loading') { await page.fill('#chat-input', 'A question').catch(() => {}); check(await page.locator('.send').isDisabled(), `${name}: asking is off`); }
    await page.locator('.side a', { hasText: 'My Data' }).click(); await page.waitForSelector('.row'); check(true, `${name}: my data still works`);
    await t.context.close(); await f.stop();
  }
});

for (const size of [[1440, 900], [390, 844], [360, 640], [320, 568]]) {
  await section(`size ${size.join('x')}`, async () => {
    const f = await fixture();
    const t = await start(f.url, { size }); const { page } = t; const name = size.join('x');
    await say(page, 'A question from a phone'); await wait(page, 500); await t.shot(`chat-wait-${name}`); const early = await layoutFaults(page); check(!early.length, `${name} fits while waiting`, early.join(' | ')); await idle(page); await page.evaluate(() => document.activeElement.blur()); await wait(page, 400); await t.shot(`chat-${name}`);
    const bad = await layoutFaults(page);
    check(!bad.length, `${name} fits`, bad.join(' | '));
    if (size[0] > 760) { await clean(t, name); await t.context.close(); await f.stop(); return; }
    await page.getByRole('button', { name: 'All chats' }).click(); check(await page.locator('#sheet .conv-item').count() >= 1, `${name}: conversations are reachable`);
    await clean(t, name); await t.context.close(); await f.stop();
  });
}

await section('STUB: a silent stream and results that come too late', async () => {
  const f = await fixture(); let alive = true; let late = null; const ended = [];
  const s = await stubInFront(f.url, async (req, res) => {
    if (/\/messages$/.test(req.url)) {
      res.on('close', () => ended.push(Date.now()));
      res.writeHead(200, { 'Content-Type': 'text/event-stream; charset=utf-8' }); res.write(sse('status', { status: 'generating' }));
      const beat = setInterval(() => { if (alive) res.write(': still working\n\n'); }, 1000); res.on('close', () => clearInterval(beat));
      return true;
    }
    if (late && /\/memories\?/.test(req.url) && /q=slow/.test(req.url)) { late.push(res); return true; }
    return false;
  });
  const t = await start(s.url, { hurry: 15 }); const { page } = t; // silence counts after 3 s instead of 45
  await say(page, 'A long question'); await wait(page, 6000);
  check(/Writing the answer/.test(await dock(page)) && !/responding|in time/.test(await dock(page)), 'a model that writes for long is not cut off while the stream lives');
  alive = false; await idle(page); await wait(page, 300);
  check(/didn’t answer in time/.test(await dock(page)), 'a silent stream ends with a reason', await dock(page));
  check(ended.length === 1 && t.calls.filter((c) => c.path.endsWith('/messages')).length === 1, 'its connection is closed and nothing is sent again');
  late = []; await page.locator('.side a', { hasText: 'My Data' }).click(); await page.waitForSelector('.row');
  await page.fill('#q', 'slow'); await page.waitForFunction(() => /Loading/.test(document.querySelector('.meta').textContent)); await wait(page, 400);
  await page.fill('#q', 'storage'); await page.waitForFunction(() => /memor/.test(document.querySelector('.meta').textContent)); const now = await page.locator('#rows').innerText();
  for (const res of late) { res.writeHead(200, { 'Content-Type': 'application/json' }); res.end(JSON.stringify({ items: [], next_cursor: null })); }
  await wait(page, 500); check(late.length === 1 && await page.locator('#rows').innerText() === now && /Storage/i.test(now), 'a late list does not replace a newer one', now);
  await page.fill('#q', 'slow again'); await page.waitForFunction(() => /didn’t answer in time/.test(document.querySelector('#rows').textContent), null, { timeout: 9000 });
  check(await page.locator('#rows').getByRole('button', { name: 'Try again' }).count() === 1, 'a list without an answer can be asked for again');
  await t.context.close(); await s.stop(); await f.stop();
});

await section('spaces', async () => {
  const f = await fixture(); const t = await open(browser, f.url); const { page } = t;
  await page.locator('.side a', { hasText: 'Spaces' }).click(); await wait(page);
  check(/isn’t available yet/.test(await page.locator('.view').innerText()) && !(await page.locator('.row').count()), 'spaces says it is not available and shows no data'); await t.shot('spaces-desktop');
  await clean(t, 'spaces'); await t.context.close(); await f.stop();
});

await section('session ends during a turn', async () => {
  const f = await fixture('--session-seconds', '4'); const t = await start(f.url); const { page } = t;
  await say(page, 'Slow /slow'); await page.waitForSelector('#login-code', { timeout: 20000 });
  check(!(await page.locator('body').innerText()).includes('Slow /slow') && !(await page.locator('.composer').count()), 'the conversation leaves the screen');
  await wait(page, 800); check(t.calls.filter((c) => c.path.endsWith('/messages')).length === 1, 'and the message is not sent again');
  await t.context.close(); await f.stop();
});

await browser.close(); finish();
