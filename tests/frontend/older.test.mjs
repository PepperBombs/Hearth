// "Show earlier messages" while the chat is read again. STUB: chats, core state and the order of
// the answers are scripted here. Every read waits until the test lets it go, so nothing depends on time.
import { check, finish, fixture, launch, open, section, stubInFront } from './lib.mjs';

const browser = await launch();
const [A, B] = [`conv_${'a'.repeat(32)}`, `conv_${'b'.repeat(32)}`];
const SECRET = 'The hidden code is Falcon';
const TITLE = 'A shared note';
const user = (name) => ({ message_id: `msg_${name}`, role: 'user', created_at: '2026-12-30T20:00:00Z', withheld: false, text: `${name}.` });
const answer = (name) => ({ ...user(name), role: 'assistant', text: SECRET, stop_reason: 'complete', sources: [{ memory_id: `mem_${'0'.repeat(31)}1`, title: TITLE, version: 1, status: 'agent_claim', scope: 'project:demo' }] });
const withdrawn = (name) => ({ message_id: `msg_${name}`, role: 'assistant', created_at: '2026-12-30T20:00:00Z', withheld: true, reason: 'sources_withdrawn' });
const names = (chat, from, to) => Array.from({ length: to - from + 1 }, (_, i) => `${chat}${from + i}`);

// Two messages a page, as the server would have answered when the request arrived.
function pageOf(chat, all, before) {
  const end = before ? all.findIndex((m) => m.message_id === before) : all.length;
  const start = Math.max(0, end - 2);
  return { conversation_id: chat, title: chat === A ? 'Chat A' : 'Chat B', created_at: '2026-12-30T20:00:00Z', updated_at: '2026-12-30T20:00:00Z', busy: false, messages: all.slice(start, end), before: start ? all[start].message_id : null };
}

async function setup() {
  const f = await fixture();
  const chats = { [A]: names('A', 1, 6).map(user), [B]: names('B', 1, 4).map(user) };
  const waiting = []; const wanted = []; let core = true; let hold = false;
  const json = (res, status, body) => { res.writeHead(status, { 'Content-Type': 'application/json' }); res.end(JSON.stringify(body)); };
  const s = await stubInFront(f.url, async (req, res) => {
    const url = new URL(req.url, 'http://stub');
    if (url.pathname === '/api/v1/status') {
      json(res, 200, { dev_fixture: true, core: { state: core ? 'ok' : 'unavailable', mode: 'separated', agents_isolated_from_each_other: true }, ember: { state: 'ok' }, model: { state: 'ok', name: 'fixture-model' } });
      return true;
    }
    if (req.method !== 'GET' || !url.pathname.startsWith('/api/v1/ember/conversations')) return false;
    const chat = url.pathname.split('/')[5];
    if (!chat) { json(res, 200, { items: [A, B].map((id) => ({ ...pageOf(id, chats[id]), messages: undefined, before: undefined })), next_cursor: null }); return true; }
    const before = url.searchParams.get('before');
    const body = pageOf(chat, chats[chat], before);
    if (!hold) { json(res, 200, body); return true; }
    const read = { chat, older: Boolean(before), send: (status = 200, other = body) => json(res, status, other) };
    const at = wanted.findIndex((w) => w.chat === read.chat && w.older === read.older);
    if (at >= 0) wanted.splice(at, 1)[0].take(read); else waiting.push(read);
    return true;
  });
  const t = await open(browser, s.url); const { page } = t;
  // Counts the answers that the page has read to the end, also those that it then ignores.
  await page.evaluate(() => { const plain = Response.prototype.json; window.answers = 0; Response.prototype.json = function json() { return plain.call(this).finally(() => { if (this.url.includes('/conversations/')) setTimeout(() => { window.answers++; }); }); }; });
  const show = (chat, name) => page.evaluate((id) => { location.hash = `#/chat/${id}`; }, chat).then(() => page.waitForFunction((n) => document.querySelector('#log')?.innerText.includes(n), name));
  await show(A, 'A6.');
  hold = true;
  return {
    ...t, chats, show, waiting,
    // The next read of this chat that reaches the server.
    read: (chat, older) => new Promise((take, no) => {
      const at = waiting.findIndex((r) => r.chat === chat && r.older === older);
      if (at >= 0) { take(waiting.splice(at, 1)[0]); return; }
      wanted.push({ chat, older, take }); setTimeout(() => no(new Error(`no ${older ? 'older page' : 'read'} of ${chat}`)), 10000).unref();
    }),
    deliver: async (read, ...how) => { const n = await page.evaluate(() => window.answers); read.send(...how); await page.waitForFunction((k) => window.answers > k, n); },
    // The core stops or comes back, which makes the page read the chat again.
    refresh: () => { core = !core; return page.evaluate(() => { dispatchEvent(new Event('online')); }); },
    click: () => page.getByRole('button', { name: 'Show earlier messages' }).click({ timeout: 5000 }),
    shown: () => page.evaluate(() => [...document.querySelector('#log').innerText.matchAll(/\b([AB]\d+)\./g)].map((m) => m[1]).join(' ')),
    more: () => page.evaluate(() => { const b = document.querySelector('#log .more-row button'); return b ? `${b.innerText}${b.disabled ? ' (off)' : ''}` : 'none'; }),
    end: async (name) => {
      const csp = await t.csp(); const real = t.problems.filter((p) => !/status of 503/.test(p));
      check(!real.length && !csp.length && !waiting.length, `${name}: no console errors, CSP violations or unexpected reads`, [...real, ...csp, ...waiting.map((r) => JSON.stringify(r))].join(' | '));
      await t.context.close(); await s.stop(); await f.stop();
    },
  };
}
const READY = 'Show earlier messages';
const BUSY = 'Loading… (off)';

await section('older page first, then the refresh', async () => {
  const t = await setup();
  await t.click(); const older = await t.read(A, true);
  check(await t.more() === BUSY, 'the button says that it is loading', await t.more());
  await t.refresh(); const again = await t.read(A, false);
  await t.deliver(older);
  check(await t.more() === READY, 'loading ends with the older page, although the refresh is still on its way', await t.more());
  await t.deliver(again);
  check(await t.more() === READY && await t.shown() === 'A5 A6', 'the refresh shows the newest page', `${await t.more()}: ${await t.shown()}`);
  await t.click(); await t.deliver(await t.read(A, true));
  check(await t.more() === READY && await t.shown() === 'A3 A4 A5 A6', 'and earlier messages can be loaded', `${await t.more()}: ${await t.shown()}`);
  await t.end('older first');
});

await section('refresh first, then the older page', async () => {
  const t = await setup();
  await t.click(); const older = await t.read(A, true);
  await t.refresh(); await t.deliver(await t.read(A, false));
  check(await t.more() === READY, 'the chat as read again is not loading', await t.more());
  await t.deliver(older);
  check(await t.more() === READY && await t.shown() === 'A5 A6', 'the late page is dropped', `${await t.more()}: ${await t.shown()}`);
  await t.click(); await t.deliver(await t.read(A, true));
  check(await t.more() === READY && await t.shown() === 'A3 A4 A5 A6', 'and can be asked for again', `${await t.more()}: ${await t.shown()}`);
  await t.end('refresh first');
});

await section('a late older page does not end the loading of a newer request', async () => {
  const t = await setup();
  await t.click(); const first = await t.read(A, true);
  await t.refresh(); await t.deliver(await t.read(A, false));
  await t.click(); const second = await t.read(A, true);
  await t.deliver(first);
  check(await t.more() === BUSY && await t.shown() === 'A5 A6', 'the newer request is still loading', `${await t.more()}: ${await t.shown()}`);
  await t.deliver(second);
  check(await t.more() === READY && await t.shown() === 'A3 A4 A5 A6', 'its page is added once', `${await t.more()}: ${await t.shown()}`);
  await t.end('two requests');
});

await section('an older page that fails', async () => {
  const t = await setup(); const bad = [503, { error: { code: 'ember_unavailable' } }];
  await t.click(); await t.deliver(await t.read(A, true), ...bad);
  check(await t.more() === READY && /Can’t reach Ember/.test(await t.page.locator('.toast').innerText()), 'loading ends and the reason is told', await t.more());
  await t.click(); await t.deliver(await t.read(A, true));
  check(await t.more() === READY && await t.shown() === 'A3 A4 A5 A6', 'trying again works', `${await t.more()}: ${await t.shown()}`);
  await t.click(); const older = await t.read(A, true);
  await t.refresh(); const again = await t.read(A, false);
  await t.deliver(older, ...bad); check(await t.more() === READY, 'also while the chat is read again', await t.more());
  await t.deliver(again); await t.click(); const late = await t.read(A, true);
  await t.refresh(); await t.deliver(await t.read(A, false)); await t.deliver(late, ...bad);
  check(await t.more() === READY && await t.shown() === 'A5 A6', 'and after it', `${await t.more()}: ${await t.shown()}`);
  await t.click(); await t.deliver(await t.read(A, true));
  check(await t.shown() === 'A3 A4 A5 A6', 'and works again then', await t.shown());
  await t.end('failure');
});

await section('another chat opened meanwhile', async () => {
  for (const fails of [false, true]) {
    const name = fails ? 'late failure' : 'late page'; const t = await setup();
    await t.click(); const older = await t.read(A, true);
    const shown = t.show(B, 'B4.'); await t.deliver(await t.read(B, false)); await shown;
    check(await t.more() === READY, `${name}: the other chat is not loading`, await t.more());
    await t.click(); const own = await t.read(B, true);
    check(await t.more() === BUSY, `${name}: until its own earlier messages are asked for`, await t.more());
    await t.deliver(older, ...(fails ? [503, { error: { code: 'ember_unavailable' } }] : []));
    check(await t.more() === BUSY && await t.shown() === 'B3 B4' && !(await t.page.locator('.toast').count()), `${name}: nothing of the first chat shows in the other`, `${await t.more()}: ${await t.shown()}`);
    await t.deliver(own);
    check(await t.more() === 'none' && await t.shown() === 'B1 B2 B3 B4', `${name}: its own page arrives`, `${await t.more()}: ${await t.shown()}`);
    const back = t.show(A, 'A6.'); await t.deliver(await t.read(A, false)); await back;
    check(await t.more() === READY && await t.shown() === 'A5 A6', `${name}: the first chat is not loading either`, `${await t.more()}: ${await t.shown()}`);
    await t.end(name);
  }
});

await section('a new chat opened meanwhile', async () => {
  for (const fails of [false, true]) {
    const name = fails ? 'late failures' : 'late results'; const how = fails ? [503, { error: { code: 'ember_unavailable' } }] : [];
    const t = await setup();
    await t.click(); const older = await t.read(A, true);
    await t.refresh(); const again = await t.read(A, false);
    await t.show('new', 'Ask Ember something');
    for (const read of [older, again]) {
      await t.deliver(read, ...how);
      check(/Ask Ember something/.test(await t.page.locator('#log').innerText()) && await t.shown() === '' && await t.more() === 'none' && !(await t.page.locator('.toast').count()), `${name}: the new chat stays empty`, `${await t.more()}: ${await t.shown()}`);
    }
    const back = t.show(A, 'A6.'); await t.deliver(await t.read(A, false)); await back;
    check(await t.more() === READY, `${name}: the first chat is not loading`, await t.more());
    await t.end(name);
  }
});

await section('an answer withdrawn meanwhile', async () => {
  const hidden = async (t) => { const html = await t.page.locator('#log').innerHTML(); return !html.includes(SECRET) && !html.includes(TITLE) && !(await t.page.locator('#log .ref').count()); };
  const revoke = (t) => { t.chats[A] = t.chats[A].map((m) => (m.text === SECRET ? withdrawn(m.message_id.slice(4)) : m)); };
  for (const order of ['older first', 'refresh first']) {
    const t = await setup(); t.chats[A][3] = answer('A4'); // on the older page
    await t.click(); const older = await t.read(A, true); // read by the server before the revocation
    revoke(t); await t.refresh(); const again = await t.read(A, false);
    for (const read of order === 'older first' ? [older, again] : [again, older]) {
      await t.deliver(read); check(await hidden(t), `${order}: neither its text nor its source shows`);
    }
    check(await t.more() === READY, `${order}: loading ends`, await t.more());
    await t.click(); await t.deliver(await t.read(A, true));
    check(await hidden(t) && /was withdrawn/.test(await t.page.locator('#log').innerText()) && await t.more() === READY, `${order}: asked again, it is withdrawn`);
    await t.end(order);
  }
  const t = await setup(); t.chats[A][5] = answer('A6'); // on the newest page
  await t.refresh(); const before = await t.read(A, false);
  await t.click(); const older = await t.read(A, true);
  revoke(t); await t.refresh(); await t.deliver(await t.read(A, false));
  check(await hidden(t) && await t.page.locator('.withheld-card').count() === 1, 'the newest refresh shows it as withdrawn');
  await t.deliver(before); check(await hidden(t) && await t.page.locator('.withheld-card').count() === 1, 'a late refresh from before does not bring it back');
  await t.deliver(older); check(await hidden(t) && await t.more() === READY, 'nor does a late older page, and loading ends', await t.more());
  await t.end('late refresh');
});

await section('several pages with refreshes in between', async () => {
  const t = await setup(); t.chats[A] = names('A', 1, 9).map(user);
  await t.refresh(); await t.deliver(await t.read(A, false));
  await t.click(); await t.deliver(await t.read(A, true));
  check(await t.shown() === 'A6 A7 A8 A9', 'the first older page', await t.shown());
  await t.click(); const lost = await t.read(A, true);
  t.chats[A].push(user('A10'), user('A11')); // the pages now begin elsewhere
  await t.refresh(); await t.deliver(await t.read(A, false)); await t.deliver(lost);
  check(await t.shown() === 'A10 A11' && await t.more() === READY, 'a refresh starts over with the newest page', `${await t.more()}: ${await t.shown()}`);
  for (const from of [8, 6]) { await t.click(); await t.deliver(await t.read(A, true)); check(await t.shown() === names('A', from, 11).join(' ') && await t.more() === READY, `back to A${from}, in order`, await t.shown()); }
  await t.click(); const older = await t.read(A, true); await t.refresh(); const again = await t.read(A, false);
  await t.deliver(older); await t.deliver(again);
  for (const from of [8, 6, 4, 2, 1]) { await t.click(); await t.deliver(await t.read(A, true)); }
  check(await t.shown() === names('A', 1, 11).join(' ') && await t.more() === 'none', 'in the end every message is there once and in order', `${await t.more()}: ${await t.shown()}`);
  await t.end('several pages');
});

await browser.close(); finish();
