// The Ember page. The fixture's answers are canned; the STUB sections script shapes it lacks.
import { check, finish, fixture, launch, open, section, stubInFront } from './lib.mjs';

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
  check(/已经收回/.test(await log(page)) && /撤销了分享/.test(await log(page)), 'a withdrawn answer says why');
  await page.locator('.ref').first().click(); await page.waitForSelector('.doc');
  check(/#\/data\/mem_0+1\/1$/.test(page.url()) && /存储方案/.test(await page.locator('.doc').innerText()), 'a source opens the memory at that version', page.url());
  await page.goBack(); await page.waitForSelector('#chat-input'); await wait(page, 400);
  await say(page, '第一问 <b>粗</b>'); await page.waitForSelector('.chat-progress');
  check(/停下/.test(await dock(page)), 'progress and a stop button show while waiting');
  await idle(page); await wait(page, 300);
  await say(page, '第二问'); await wait(page, 400); await idle(page); await wait(page, 400);
  const text = await log(page);
  check(text.includes('第一问 <b>粗</b>') && text.includes('第二问') && (text.match(/第二问/g) || []).length === 1, 'several turns, each shown once');
  check(await page.locator('.ref').count() >= 3 && !(await page.locator('#log b').filter({ hasText: '粗' }).count()), 'sources are listed and markup is text');
  await t.shot('chat-desktop');
  await say(page, '保密 /withheld'); await idle(page); await wait(page, 400);
  check(await page.locator('.withheld-card').count() === 2 && !/保密[\s\S]*这不是模型推理/.test(await log(page)), 'text shown so far is removed when the answer is withheld');
  await page.getByRole('button', { name: '新对话', exact: true }).first().click(); await wait(page);
  check(/问 Ember 一件事/.test(await log(page)), 'a new conversation starts empty');
  await say(page, '没有来源 /denied'); await idle(page); await wait(page, 500);
  check(await page.locator('.conv-item').count() === 2 && !(await page.locator('.ref').count()), 'it is created on the first message');
  await page.getByRole('button', { name: '删除这个对话' }).click(); await page.locator('#sheet').getByRole('button', { name: '永久删除' }).click(); await wait(page, 500);
  check(await page.locator('.conv-item').count() === 1, 'and can be deleted');
  const sent = t.calls.filter((c) => c.path.includes('/ember/'));
  check(sent.every((c) => c.token) && sent.filter((c) => c.path.endsWith('/messages')).every((c) => Object.keys(JSON.parse(c.body)).join() === 'text'), 'the stream carries the token and only the typed text');
  await clean(t, 'conversation'); await t.context.close(); await f.stop();
});

await section('stopping and failures', async () => {
  const f = await fixture(); const t = await start(f.url); const { page } = t;
  await say(page, '慢 /slow /denied'); await page.waitForSelector('.ember-text >> text=【假服务】', { timeout: 9000 }); await wait(page, 300);
  await page.locator('.side a', { hasText: '我的数据' }).click(); await page.waitForSelector('.row');
  await page.locator('.side a', { hasText: '聊天' }).click(); await wait(page, 500);
  check(await page.locator('.chat-progress').count() === 1, 'the turn keeps running while another page is open');
  await page.getByRole('button', { name: '停下' }).click(); await idle(page); await wait(page, 500);
  check(/停在了这里/.test(await log(page)) && t.calls.some((c) => c.path.endsWith('/cancel')), 'stopping keeps what the server kept');
  await say(page, '坏 /error'); await wait(page, 300); await idle(page); await wait(page, 500);
  check(/没有答完/.test(await dock(page)) && /模型现在用不了/.test(await dock(page)), 'a failed turn is explained'); await t.shot('chat-error-desktop');
  await say(page, '久 /slow'); await page.waitForFunction(() => /[2-9] 秒/.test(document.querySelector('.elapsed')?.textContent)); await page.getByRole('button', { name: '停下' }).click(); await idle(page); await wait(page, 500);
  check((await page.locator('#log .stop-note').count()) === 2 && !(await page.locator('#log .ember-text').last().innerText()).trim(), 'a held answer can be stopped and leaves no text');
  const n = t.calls.filter((c) => c.path.endsWith('/messages')).length;
  await say(page, '断 /drop'); await wait(page, 300); await idle(page); await wait(page, 1500);
  check(/联系不上 Ember/.test(await dock(page)) && !(await page.locator('.ember-text').last().innerText()).startsWith('【假服务】断'), 'a cut stream is explained');
  check(t.calls.filter((c) => c.path.endsWith('/messages')).length === n + 1, 'and nothing is sent again');
  await clean(t, 'failures'); await t.context.close(); await f.stop();
});

const sse = (event, data) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
const message = (n, more) => ({ message_id: `msg_${n}`, role: 'assistant', created_at: '2026-12-30T20:00:00.000000Z', withheld: false, text: `第 ${n} 条`, stop_reason: 'complete', sources: [], ...more });
const pause = (ms) => new Promise((ok) => { setTimeout(ok, ms); });

await section('STUB: an answer held until permissions are checked', async () => {
  const f = await fixture(); let hidden = false; let kept = [];
  const src = { memory_id: `mem_${'0'.repeat(31)}1`, title: null, version: 1, status: null, scope: 'project:demo' };
  const s = await stubInFront(f.url, async (req, res) => {
    if (/\/messages$/.test(req.url)) {
      res.writeHead(200, { 'Content-Type': 'text/event-stream; charset=utf-8' });
      res.write(': alive\r\n\r\n'); res.write(sse('status', { status: 'searching' })); res.write(sse('tool_call', { call_id: 'c1', tool: 'memory_search', state: 'finished', result_count: null, error: null })); res.write(sse('status', { status: 'generating' }));
      await pause(1200); res.write(sse('status', { status: 'checking' })); await pause(1200);
      kept = [{ message_id: 'u', role: 'user', created_at: '', withheld: false, text: '问' }, message(9, { text: '整段到达的回答', sources: [src] })];
      res.write(sse('sources', { sources: [src] })); const done = Buffer.from(sse('done', { message: kept[1] })); // split inside a character
      res.write(done.subarray(0, 95)); await pause(50); res.end(done.subarray(95)); return true;
    }
    if (req.method === 'GET' && /conversations\/conv_[^/?]+(\?|$)/.test(req.url)) {
      const older = req.url.includes('before=');
      res.writeHead(200, { 'Content-Type': 'application/json' });
      const messages = older ? [message(1), message(2)] : [message(3), message(4), ...(hidden ? [kept[0], { message_id: 'msg_9', role: 'assistant', withheld: true, reason: 'core_unavailable', created_at: '' }] : kept)];
      res.end(JSON.stringify({ conversation_id: req.url.match(/conv_\w+/)[0], title: '桩', created_at: '', updated_at: '2026-12-30T20:00:00Z', busy: false, messages, before: older ? null : 'c1' })); return true;
    }
    return false;
  });
  const t = await start(s.url); const { page } = t;
  await page.getByRole('button', { name: '看更早的消息' }).click(); await wait(page, 300);
  const text = await log(page);
  check(text.indexOf('第 1 条') >= 0 && text.indexOf('第 1 条') < text.indexOf('第 3 条') && !(await page.getByRole('button', { name: '看更早的消息' }).count()), 'earlier messages go in front');
  await say(page, '问'); await page.waitForFunction(() => /要先核对权限/.test(document.querySelector('.chat-dock').innerText));
  check(/仍然允许它看/.test(await dock(page)) && !/没有找到/.test(await dock(page)), 'waiting without text says what is happening'); await t.shot('chat-held-desktop');
  await page.waitForFunction(() => /正在核对权限/.test(document.querySelector('.chat-dock').innerText)); await idle(page); await wait(page, 300);
  check(/整段到达的回答/.test(await log(page)) && /没有分享标题给 Ember/.test(await log(page)), 'an answer without any delta appears whole, a hidden title says so');
  hidden = true;
  await page.locator('.side a', { hasText: '我的数据' }).click(); await page.waitForSelector('.row'); await page.locator('.side a', { hasText: '聊天' }).click(); await wait(page, 500);
  check(!/整段到达的回答/.test(await log(page)) && /没法核对/.test(await page.locator('[data-reason=core_unavailable]').innerText()), 'text that cannot be checked now is gone, with its own explanation'); await t.shot('chat-core-unavailable-desktop');
  await clean(t, 'held answer'); await t.context.close(); await s.stop(); await f.stop();
});

await section('states', async () => {
  for (const [args, words, name] of [[['--ember', 'down'], /Ember 没有在运行/, 'ember-down'], [['--model', 'missing'], /还没有放入模型文件/, 'model-missing'], [['--model', 'loading'], /模型正在加载/, 'model-loading']]) {
    const f = await fixture(...args); const t = await start(f.url); const { page } = t;
    check(words.test(await page.locator('.view').innerText()), `${name} is explained`); await t.shot(name);
    if (name !== 'model-loading') { await page.fill('#chat-input', '问').catch(() => {}); check(await page.locator('.send').isDisabled(), `${name}: asking is off`); }
    await page.locator('.side a', { hasText: '我的数据' }).click(); await page.waitForSelector('.row'); check(true, `${name}: my data still works`);
    await t.context.close(); await f.stop();
  }
});

await section('sizes', async () => {
  const f = await fixture();
  for (const size of [[390, 844], [360, 640], [320, 568]]) {
    const t = await start(f.url, { size }); const { page } = t; const name = size.join('x');
    await say(page, '手机上的问题'); await wait(page, 500); await t.shot(`chat-wait-${name}`); await idle(page); await page.evaluate(() => document.activeElement.blur()); await wait(page, 400); await t.shot(`chat-${name}`);
    const bad = await page.evaluate(() => {
      const out = []; for (const e of document.querySelectorAll('button, a, textarea')) { const r = e.getBoundingClientRect(); if (!r.width || e.closest('[inert]') || getComputedStyle(e).visibility === 'hidden') continue; if (r.right > innerWidth + 1 || r.left < -1) out.push(`${e.textContent} cut off`); if (r.height < 40) out.push(`${e.textContent || e.id} ${r.height}px`); }
      const c = document.querySelector('.composer').getBoundingClientRect(); const p = document.querySelector('.pill').getBoundingClientRect(); if (p.height && c.bottom > p.top) out.push('the bottom bar covers the input'); return out;
    });
    check(!bad.length, `${name} fits`, bad.join(' | '));
    await page.getByRole('button', { name: '所有对话' }).click(); check(await page.locator('#sheet .conv-item').count() >= 1, `${name}: conversations are reachable`);
    await clean(t, name); await t.context.close();
  }
  await f.stop();
});

await section('spaces', async () => {
  const f = await fixture(); const t = await open(browser, f.url); const { page } = t;
  await page.locator('.side a', { hasText: 'Spaces' }).click(); await wait(page);
  check(/还不能用/.test(await page.locator('.view').innerText()) && !(await page.locator('.row').count()), 'spaces says it is not available and shows no data'); await t.shot('spaces-desktop');
  await clean(t, 'spaces'); await t.context.close(); await f.stop();
});

await section('session ends during a turn', async () => {
  const f = await fixture('--session-seconds', '4'); const t = await start(f.url); const { page } = t;
  await say(page, '慢 /slow'); await page.waitForSelector('#login-code', { timeout: 20000 });
  check(!(await page.locator('body').innerText()).includes('慢 /slow') && !(await page.locator('.composer').count()), 'the conversation leaves the screen');
  await wait(page, 800); check(t.calls.filter((c) => c.path.endsWith('/messages')).length === 1, 'and the message is not sent again');
  await t.context.close(); await f.stop();
});

await browser.close(); finish();
