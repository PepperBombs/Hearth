// Login, my data, sharing, grants, requests and access records.
import { CODE, check, finish, fixture, launch, layoutFaults, open, section } from './lib.mjs';

const browser = await launch();
const wait = (page, ms = 250) => page.waitForTimeout(ms);
const doc = (page) => page.locator('.doc').innerText();
const sheet = (page) => page.locator('#sheet[open]').innerText();
const openRow = async (page, title) => { await page.locator('.row', { hasText: title }).first().click(); await page.waitForSelector('.doc'); await wait(page); };
const act = (page, name) => page.locator('.detail').getByRole('button', { name, exact: true }).first().click();
const inSheet = (page, name) => page.locator('#sheet').getByRole('button', { name, exact: true }).click();
const clean = async (t, name) => { const csp = await t.csp(); check(!t.problems.length && !csp.length, `${name}: no console errors or CSP violations`, [...t.problems, ...csp].join(' | ')); };
const main = await fixture();

await section('signing in', async () => {
  const t = await open(browser, main.url, { login: false });
  const { page } = t;
  await page.waitForSelector('#login-code');
  const policy = (await page.request.get(main.url)).headers()['content-security-policy'] || '';
  check(/frame-ancestors 'none'/.test(policy) && /trusted-types 'none'/.test(policy), 'the page is served with the full policy', policy);
  const text = await page.locator('.login-card').innerText();
  check(/Refreshing this page keeps you signed in/.test(text) && /new tab needs a new code/.test(text), 'the login page explains reloads and new tabs');
  check(await page.locator('#fixture').isVisible(), 'the fake-data mark shows before signing in');
  await page.fill('#login-code', 'WRONG-CODE'); await page.keyboard.press('Enter'); await wait(page);
  check(/code is wrong, expired or already used/.test(await page.locator('#login-error').innerText()), 'a wrong code is explained');
  check(await page.inputValue('#login-code') === '', 'the rejected code is not kept in the field');
  t.problems.length = 0; // the browser itself logs the expected 401
  await page.fill('#login-code', CODE.toLowerCase().replaceAll('-', ' ')); await page.keyboard.press('Enter');
  await page.waitForSelector('.row');
  check(page.url().endsWith('#/data'), 'the app opens on my data');
  const stored = await page.evaluate(() => ({ s: { ...sessionStorage }, l: { ...localStorage } }));
  check(Object.keys(stored.s).join() === 'hearth-csrf' && !Object.keys(stored.l).length, 'only the tab token is stored', JSON.stringify(stored));
  check(!JSON.stringify(stored).toUpperCase().includes('F1XT'), 'the login code is not stored');
  await page.reload(); await page.waitForSelector('.row');
  check(true, 'a reload stays signed in');
  const api = t.calls.filter((c) => !(c.path === '/api/v1/session'));
  check(api.length > 3 && api.every((c) => c.token), 'every other request carries the token', api.filter((c) => !c.token).map((c) => c.path).join());
  const other = await t.context.newPage(); await other.goto(main.url); await other.waitForSelector('#login-code');
  check(true, 'a new tab asks for a new code');
  await other.close();
  await clean(t, 'signing in');
  const before = t.calls.length;
  await page.evaluate(() => sessionStorage.setItem('hearth-csrf', 'x'.repeat(43)));
  await page.reload(); await page.waitForSelector('#login-code');
  check(/signed out/.test(await page.locator('.login-card').innerText()), 'a stale token leads back to the login page');
  check(await page.evaluate(() => sessionStorage.length) === 0, 'and is cleared');
  await wait(page, 500);
  check(t.calls.length - before === 1, 'without a retry', `${t.calls.length - before} calls`);
  await t.context.close();
});

await section('session expires while open', async () => {
  const f = await fixture('--session-seconds', '3');
  const t = await open(browser, f.url);
  await t.page.waitForSelector('.row'); await openRow(t.page, 'Library books'); await wait(t.page, 3000);
  const n = t.calls.length;
  await t.page.getByRole('button', { name: 'Reload' }).click();
  await t.page.waitForSelector('#login-code'); await wait(t.page, 500);
  check(!(await t.page.locator('body').innerText()).includes('January 12'), 'memory content leaves the screen');
  check(await t.page.evaluate(() => sessionStorage.length) === 0, 'the token is cleared');
  const paths = t.calls.slice(n).map((c) => c.path);
  check(new Set(paths).size === paths.length, 'nothing is retried', paths.join());
  await t.context.close(); await f.stop();
});

await section('list, search and filters', async () => {
  const t = await open(browser, main.url); const { page } = t;
  await page.waitForSelector('.row');
  const badges = await page.locator('.row .badge').evaluateAll((els) => [...new Set(els.map((e) => { const s = getComputedStyle(e); return `${e.textContent}|${s.color}|${s.backgroundColor}|${s.borderStyle}`; }))]);
  check(badges.length === 5 && new Set(badges.map((b) => b.split('|').slice(1).join())).size === 5, 'five statuses have five looks', badges.join('\n'));
  await page.fill('#q', 'camping lamp'); await wait(page, 600);
  check(await page.locator('.row').count() === 1 && await page.locator('.row mark').count() > 0, 'search finds and marks');
  // In Chinese: tea, camping, lakeside, Oolong, and fire, which no memory has.
  for (const [q, hits] of [['\u8336', 1], ['\u9732\u8425', 1], ['\u6e56\u8fb9 lamp', 1], ['\u4e4c\u9f99', 1], ['\u706b', 0]]) {
    await page.fill('#q', q); await wait(page, 600);
    check(await page.locator('.row').count() === hits && (await page.locator('.row mark').count() > 0) === hits > 0, `Chinese search “${q}” gives ${hits}`);
  }
  await page.fill('#q', 'no such words'); await wait(page, 600);
  check(/Nothing matches/.test(await page.locator('#rows').innerText()), 'an empty result is explained');
  await page.getByRole('button', { name: 'Clear search and filters' }).click(); await wait(page);
  await page.getByRole('button', { name: 'Filters', exact: true }).click();
  await page.locator('.opt', { hasText: 'Marked wrong by you' }).click(); await wait(page);
  check(await page.locator('.row').count() === 1 && /^1 memory$/.test(await page.locator('.meta').innerText()), 'the status filter works, and one is counted as one');
  await page.locator('.chip').click(); await wait(page);
  await page.getByLabel('Category').selectOption('personal'); await wait(page);
  check(await page.locator('.row').count() === 2, 'the scope filter works');
  await page.getByLabel('Type').selectOption('fact'); await wait(page);
  check(await page.locator('.row').count() === 1, 'filters combine');
  await clean(t, 'list'); await t.shot('filters-desktop'); await t.context.close();
});

await section('keyboard', async () => {
  const t = await open(browser, main.url); const { page } = t;
  await page.waitForSelector('.row'); await page.focus('#q');
  await page.keyboard.press('ArrowDown'); await page.keyboard.press('ArrowDown'); await page.waitForSelector('.doc'); await wait(page);
  check(await page.evaluate(() => document.activeElement.getAttribute('aria-current')) === 'true', 'arrows move and select in the list');
  await page.locator('.detail').getByRole('button', { name: 'Delete', exact: true }).focus(); await page.keyboard.press('Enter'); await page.waitForSelector('#sheet[open]');
  await page.keyboard.press('Escape'); await wait(page);
  check(!(await page.locator('#sheet[open]').count()), 'Escape closes a dialog');
  check(await page.evaluate(() => document.activeElement.textContent) === 'Delete', 'and focus returns to the opener');
  await clean(t, 'keyboard'); await t.context.close();
});

await section('create, edit, confirm, dispute, delete', async () => {
  const t = await open(browser, main.url); const { page } = t;
  await page.waitForSelector('.row');
  await page.getByRole('button', { name: 'Add a memory' }).click();
  await inSheet(page, 'Save');
  check(/can’t be empty/.test(await sheet(page)), 'an empty memory is refused');
  const evil = '<img src=x onerror="window.pwned=1"><script>window.pwned=1</script>';
  await page.locator('#sheet').getByLabel('Title').fill(evil);
  await page.locator('#sheet').getByLabel('Text').fill(`Some text ${evil}`);
  await page.locator('#sheet').getByLabel(/^Category/).fill('personal');
  await inSheet(page, 'Save'); await page.waitForSelector('.doc'); await wait(page);
  check((await doc(page)).includes(evil) && !(await page.evaluate(() => window.pwned)) && !(await page.locator('.doc img, .row img').count()), 'markup is shown as text');
  await act(page, 'Edit');
  await page.locator('.doc').getByLabel('Text').fill('Changed text, now longer');
  await page.locator('.side a', { hasText: 'Spaces' }).click();
  check(/aren’t saved/.test(await sheet(page)), 'leaving with unsaved text asks first');
  await inSheet(page, 'Keep editing');
  await page.goBack().catch(() => {}); await wait(page);
  check(/aren’t saved/.test(await sheet(page)) && await page.locator('.doc').getByLabel('Text').inputValue() === 'Changed text, now longer', 'so does the back button');
  await inSheet(page, 'Keep editing');
  await page.getByRole('button', { name: 'Save as version 2' }).click(); await wait(page, 500);
  check(/Version 2/.test(await doc(page)) && await page.locator('.ver del').count() > 0, 'the edit adds a version and shows what changed');
  const patch = t.calls.find((c) => c.method === 'PATCH');
  check(patch.body === JSON.stringify({ expected_version: 1, body: 'Changed text, now longer' }), 'only the changed field is sent', patch.body);
  await page.getByRole('button', { name: 'Open version 1' }).click(); await wait(page, 400);
  check(/looking at old version 1/.test(await doc(page)), 'an old version can be opened');
  await page.getByRole('button', { name: 'See the latest' }).click(); await wait(page, 400);
  await page.locator('.doc').getByRole('button', { name: /Mark as wrong/ }).click(); await inSheet(page, 'Mark as wrong'); await wait(page, 400);
  check(/Marked wrong by you/.test(await doc(page)), 'disputing works');
  await act(page, 'Confirm'); await inSheet(page, 'Confirm'); await wait(page, 400);
  check(/Confirmed by you/.test(await doc(page)), 'confirming works');
  await act(page, 'Delete'); await wait(page, 400);
  check(/can’t be undone[\s\S]*all sharing of it stops/.test(await sheet(page)), 'deleting warns that it is final');
  await inSheet(page, 'Delete permanently'); await wait(page, 400);
  check(!(await page.locator('#rows').innerText()).includes('onerror'), 'the memory is gone');
  await openRow(page, 'Storage plan'); await act(page, 'Delete'); await wait(page, 400);
  check(/Sharing that will stop \(3\)/.test(await sheet(page)), 'deleting lists the affected grants');
  await t.shot('delete-desktop'); await inSheet(page, 'Keep it');
  await clean(t, 'editing'); await t.context.close();
});

const api = (page, method, path, body) => page.evaluate(async ([m, p, b]) => {
  const r = await fetch('/api/v1' + p, { method: m, headers: { 'X-Hearth-CSRF': sessionStorage.getItem('hearth-csrf'), 'Content-Type': 'application/json' }, body: b && JSON.stringify(b) });
  return r.json().catch(() => null);
}, [method, path, body]);
const idOf = async (page, title) => (await api(page, 'GET', `/memories?q=${encodeURIComponent(title)}`)).items[0].memory_id;

await section('version conflict', async () => {
  const f = await fixture(); const t = await open(browser, f.url); const { page } = t;
  await page.waitForSelector('.row'); const id = await idOf(page, 'Library books');
  await openRow(page, 'Library books'); await act(page, 'Edit'); await page.locator('.doc').getByLabel('Text').fill('My wording, kept');
  await api(page, 'PATCH', `/memories/${id}`, { expected_version: 1, body: 'Their wording', title: 'Library books, changed' });
  await page.getByRole('button', { name: 'Save as version 2' }).click(); await wait(page, 500);
  check(/just got a version 2/.test(await doc(page)) && /Their wording/.test(await doc(page)), 'the newer version is shown next to mine');
  check(await page.locator('.doc').getByLabel('Text').inputValue() === 'My wording, kept' && await page.locator('.doc').getByLabel('Title').inputValue() === 'Library books, changed', 'my text stays and untouched fields follow the newer version');
  await t.shot('conflict-desktop');
  check((await api(page, 'GET', `/memories/${id}`)).version === 2, 'nothing is overwritten by itself');
  await page.getByRole('button', { name: 'Save as version 3' }).click(); await wait(page, 500);
  const now = await api(page, 'GET', `/memories/${id}`);
  check(now.version === 3 && now.body === 'My wording, kept' && now.title === 'Library books, changed', 'saving again is my decision');
  t.problems.splice(0, t.problems.length, ...t.problems.filter((p) => !/409/.test(p)));
  await clean(t, 'conflict'); await t.context.close(); await f.stop();
});

await section('unknown outcome', async () => {
  const f = await fixture(); const t = await open(browser, f.url); const { page } = t;
  await page.waitForSelector('.row'); await openRow(page, 'Launch date');
  let hits = 0;
  await page.route('**/confirm', (r) => { hits++; r.fulfill({ status: 504, contentType: 'application/json', body: '{"error":{"code":"outcome_unknown","message":"x"}}' }); });
  await act(page, 'Confirm'); await inSheet(page, 'Confirm'); await wait(page, 1500);
  check(hits === 1 && /can’t tell if it was confirmed/.test(await sheet(page)), 'an unknown outcome is said and not retried');
  await inSheet(page, 'Reload'); await wait(page);
  await page.route('**/api/v1/memories/*', (r) => (r.request().method() === 'PATCH' ? (hits++, r.abort()) : r.continue()));
  await act(page, 'Edit'); await page.locator('.doc').getByLabel('Text').fill('New wording'); await page.getByRole('button', { name: 'Save as version 2' }).click(); await wait(page, 1000);
  check(hits === 2 && /that save didn’t go through/.test(await doc(page)) && await page.locator('.doc').getByLabel('Text').inputValue() === 'New wording', 'a lost connection while saving is re-read, my text stays');
  await t.context.close(); await f.stop();
});

await section('sharing with Ember', async () => {
  const f = await fixture(); const t = await open(browser, f.url); const { page } = t;
  await page.waitForSelector('.row'); const id = await idOf(page, 'Library books');
  await openRow(page, 'Library books'); await act(page, 'Share'); await wait(page);
  check(!(await page.locator('#sheet input[type=text]').count()) && /ember chat/.test(await sheet(page)), 'the purpose for Ember is shown and cannot be edited');
  await inSheet(page, 'Next: preview'); await page.waitForSelector('#sheet.official'); let s = await sheet(page);
  check(/number 1/.test(s) && /Ember/.test(s) && !/ember(?! chat)/.test(s) && /January 12/.test(s) && /Purpose/.test(s) && /Expires\s+Tomorrow at \d+:\d\d\s[AP]M/.test(s), 'the first preview shows content, receiver, purpose and expiry');
  await t.shot('share-1-desktop');
  await inSheet(page, 'Approve'); await page.waitForFunction(() => /number 2/.test(document.querySelector('#sheet').innerText)); s = await sheet(page);
  check(/fixture-model \(the model behind Ember\)/.test(s) && /January 12/.test(s), 'the second preview names the model');
  const order = t.calls.filter((c) => c.method === 'POST' && c.path.includes('/grants')).map((c) => c.path.slice(8) + (c.body.includes('"disclose"') ? ':disclose' : ':read'));
  check(order.join() === 'grants/preview:read,grants:read,grants/preview:disclose', 'the second preview is made after the first approval', order.join());
  await inSheet(page, 'Don’t approve'); await wait(page); s = await sheet(page);
  check(/Only one of the two approvals is done/.test(s) && /still can’t use it/.test(s), 'approving only one is explained'); await t.shot('share-half-desktop');
  await inSheet(page, 'Leave it for now'); await wait(page, 400);
  check(/Can’t use it yet/.test(await doc(page)), 'the memory page keeps saying so');
  await page.getByRole('button', { name: 'Add the other approval' }).click(); await page.waitForSelector('#sheet.official');
  await api(page, 'PATCH', `/memories/${id}`, { expected_version: 1, body: 'The books were renewed' });
  await inSheet(page, 'Approve'); await wait(page, 500);
  check(/nothing was approved/.test(await sheet(page)) && /isn’t the latest content/.test(await sheet(page)), 'a change after the preview needs a second look');
  await inSheet(page, 'Approve'); await wait(page, 500);
  await page.getByRole('button', { name: 'Reload' }).click(); await wait(page, 500);
  check(/An old version is still shared/.test(await doc(page)), 'grants on the older version are listed after an edit'); await t.shot('old-grants-desktop');
  await page.getByRole('button', { name: 'Share the new version instead' }).click(); await wait(page);
  await inSheet(page, 'Next: preview'); await page.waitForSelector('#sheet.official');
  check(/The books were renewed/.test(await sheet(page)), 'the new version is previewed');
  await inSheet(page, 'Approve'); await page.waitForFunction(() => /number 2/.test(document.querySelector('#sheet').innerText)); await inSheet(page, 'Approve'); await wait(page, 900);
  const g = (await api(page, 'GET', `/grants?memory_id=${id}&effective_state=active`)).items;
  check(g.length === 2 && g.every((x) => x.version === 2), 'only the new version stays shared', JSON.stringify(g.map((x) => [x.action, x.version])));
  check(!/An old version is still shared/.test(await doc(page)) && /Can see title, text, and status/.test(await doc(page)), 'and the page says so');
  t.problems.splice(0, t.problems.length, ...t.problems.filter((p) => !/409/.test(p)));
  await clean(t, 'sharing'); await t.context.close(); await f.stop();
});

await section('requests and grants', async () => {
  const f = await fixture(); const t = await open(browser, f.url); const { page } = t;
  await page.waitForSelector('.row'); await page.locator('.tab', { hasText: 'Requests' }).click(); await wait(page, 400);
  check(await page.locator('.row').count() === 4, 'four requests wait');
  await page.locator('.row').nth(0).click(); await page.waitForSelector('.doc'); await wait(page);
  check(/isn’t the latest content/.test(await doc(page)) && /The handover covers/.test(await doc(page)), 'a request for an old version says so and shows the content'); await t.shot('request-desktop');
  await act(page, 'Review and approve'); await page.waitForSelector('#sheet.official'); await inSheet(page, 'Approve'); await wait(page, 600);
  check(/one more is needed/.test(await sheet(page)), 'one approval is not enough and the page says why');
  await inSheet(page, 'See the other one'); await page.waitForSelector('#sheet.official'); await inSheet(page, 'Approve'); await wait(page, 700);
  check(await page.locator('.row').count() === 2, 'the matching request is used for the second approval');
  await page.locator('.row').first().click(); await page.waitForSelector('.doc'); await wait(page);
  check(/can’t approve this request. You can only deny it/.test(await doc(page)) && !(await page.locator('.detail').getByRole('button', { name: 'Review and approve' }).count()), 'a request without a preview can only be denied');
  await act(page, 'Deny'); await inSheet(page, 'Deny'); await wait(page, 500);
  check(await page.locator('.row').count() === 1, 'denying clears one');
  await page.locator('.row').first().click(); await page.waitForSelector('.doc'); await wait(page); await act(page, 'Deny'); await inSheet(page, 'Deny'); await wait(page, 500); // the one from before the upgrade
  check(/No requests waiting for you/.test(await page.locator('#rows').innerText()), 'denying clears it');
  await page.locator('.tab', { hasText: 'Sharing' }).click(); await wait(page, 400);
  const states = await page.locator('.row .badge').allInnerTexts();
  check(['Active', 'Expired', 'Stopped', 'Imported, not active'].every((s) => states.includes(s)), 'grants show their effective state', states.join());
  await page.locator('.row', { has: page.getByText('Active', { exact: true }) }).first().click(); await page.waitForSelector('.doc'); await wait(page); await act(page, 'Stop sharing');
  check(/can’t be taken back/.test(await sheet(page)), 'revoking says what it cannot undo'); await inSheet(page, 'Stop sharing'); await wait(page, 600);
  check(/You stopped this today/.test(await doc(page)), 'and works');
  await clean(t, 'requests'); await t.context.close(); await f.stop();
});

await section('a time the browser cannot read', async () => {
  const f = await fixture(); const t = await open(browser, f.url); const { page } = t;
  await page.waitForSelector('.row');
  await page.route('**/api/v1/memories/mem_*', async (route) => { const res = await route.fetch(); const j = await res.json(); if ('occurred_at' in j) j.occurred_at = '2026-W53-1T10:00:00+08:00'; await route.fulfill({ response: res, json: j }); });
  await openRow(page, 'Storage plan');
  check(/2026-W53-1T10/.test(await doc(page)) && await page.locator('.who-row').getByRole('button', { name: 'Stop sharing' }).isEnabled() && await page.locator('.detail').getByRole('button', { name: 'Delete', exact: true }).isEnabled(), 'it is shown as it is and the page keeps all its controls');
  await clean(t, 'odd time'); await t.context.close(); await f.stop();
});

await section('a request to disclose to someone else', async () => {
  const f = await fixture(); const t = await open(browser, f.url); const { page } = t;
  await page.waitForSelector('.row');
  const change = (r) => { if (r.recipient?.startsWith('provider:')) { r.recipient = 'provider:other-cloud'; r.recipient_name = null; } return r; };
  await page.route('**/api/v1/grant-requests*', async (route) => { const res = await route.fetch(); const j = await res.json(); j.items.forEach(change); await route.fulfill({ response: res, json: j }); });
  await page.route('**/api/v1/grant-requests/acc_*', async (route) => { const res = await route.fetch(); const j = change(await res.json()); if (j.preview) { change(j.preview.proposal); j.preview.recipient_chain.forEach(change); } await route.fulfill({ response: res, json: j }); });
  await page.locator('.tab', { hasText: 'Requests' }).click(); await wait(page, 400);
  await page.locator('.row', { hasText: 'other-cloud' }).click(); await page.waitForSelector('.doc'); await wait(page);
  await act(page, 'Review and approve'); await page.waitForSelector('#sheet.official'); const s = await sheet(page);
  check(!/the model behind/.test(s) && /other-cloud \(a model service, not the one registered for Ember\)/.test(s) && /don’t approve/.test(s), 'an unregistered receiver is never called the model behind the agent', s);
  await t.context.close(); await f.stop();
});

await section('an extra receiver of a shared memory', async () => {
  const f = await fixture(); const t = await open(browser, f.url); const { page } = t;
  await page.waitForSelector('.row');
  await page.route('**/api/v1/grants?*', async (route) => { const res = await route.fetch(); const j = await res.json(); const g = j.items.find((x) => x.action === 'disclose'); if (g) j.items.push({ ...g, grant_id: 'grt_extra', recipient: 'provider:other-cloud', recipient_name: 'other-cloud' }); await route.fulfill({ response: res, json: j }); });
  await openRow(page, 'Storage plan');
  check(/Can also send title and text to other-cloud \(a model service, not the one registered for Ember\)/.test(await doc(page)), 'every active receiver is listed on the memory');
  await t.context.close(); await f.stop();
});

await section('access records', async () => {
  const f = await fixture(); const t = await open(browser, f.url); const { page } = t;
  await page.waitForSelector('.row'); await page.locator('.tab', { hasText: 'Activity' }).click(); await wait(page, 400);
  const text = await page.locator('#rows').innerText();
  check(!/memory\.|grant_|no_read/.test(text) && /Ember read a memory/.test(text) && /Not approved to read/.test(text), 'records read as sentences');
  await page.getByRole('button', { name: 'Filters', exact: true }).click(); await page.locator('.opt', { hasText: 'Unidentified' }).click(); await wait(page, 400);
  await page.locator('.row').first().click(); await page.waitForSelector('.doc'); await wait(page);
  check(/posing as an agent/.test(await doc(page)), 'a claimed identity is a warning'); await t.shot('audit-desktop');
  check(t.calls.some((c) => c.path.includes('actor=unknown')), 'filters are applied by the server');
  await clean(t, 'audit'); await t.context.close(); await f.stop();
});

await section('core down', async () => {
  const f = await fixture('--core', 'down'); const t = await open(browser, f.url); await wait(t.page, 700);
  check(/data service isn’t responding/.test(await t.page.locator('#rows').innerText()) && await t.page.getByRole('button', { name: 'Add a memory' }).isDisabled(), 'a stopped core is explained and writing is off');
  await t.shot('core-down-desktop'); await t.context.close(); await f.stop();
});

const openAgain = async (page, size) => { if (size[0] < 760) { await page.getByRole('button', { name: 'Back to the list' }).click(); await wait(page); } await openRow(page, 'Library books'); };

for (const size of [[1440, 900], [390, 844], [360, 640], [320, 568]]) {
  await section(`size ${size.join('x')}`, async () => {
    const t = await open(browser, main.url, { size }); const { page } = t; const name = size.join('x');
    const fits = async (what) => { const bad = await layoutFaults(page); check(!bad.length, `${name} ${what} fits`, bad.join(' | ')); };
    await page.waitForSelector('.row'); await fits('list'); await t.shot(`list-${name}`);
    await openRow(page, 'Storage plan'); await fits('memory'); await t.shot(`memory-${name}`);
    await act(page, 'Share'); await wait(page); await fits('share form'); await t.shot(`share-${name}`);
    await inSheet(page, 'Next: preview'); await wait(page, 500); if (await page.locator('#sheet.official').count()) { await fits('approval'); await t.shot(`approval-${name}`); if (/number 1/.test(await sheet(page))) { await inSheet(page, 'Approve'); await wait(page, 500); await fits('second approval'); } await inSheet(page, 'Don’t approve'); await wait(page); await fits('one of two'); await inSheet(page, 'Leave it for now'); await wait(page, 500); } else await wait(page, 500);
    await act(page, 'Delete'); await wait(page, 400); await fits('delete'); await t.shot(`delete-${name}`); await inSheet(page, 'Keep it');
    await act(page, 'Edit'); await fits('edit form'); await t.shot(`edit-${name}`); await page.getByRole('button', { name: 'Cancel' }).click();
    await openAgain(page, size); await fits('unshared memory');
    for (const tab of ['Requests', 'Sharing', 'Activity']) {
      if (size[0] < 760) { await page.getByRole('button', { name: 'Back to the list' }).click(); await wait(page); }
      await page.locator('.tab', { hasText: tab }).click(); await wait(page, 400); await fits(tab); await t.shot(`${tab.toLowerCase()}-${name}`);
      await page.locator('.row').first().click(); await page.waitForSelector('.doc'); await wait(page); await fits(`${tab} details`); await t.shot(`${tab.toLowerCase()}-item-${name}`);
    }
    if (size[0] > 760) { await clean(t, name); await t.context.close(); return; }
    await page.getByRole('button', { name: 'Back to the list' }).click(); await wait(page);
    check(await page.locator('.view.open').count() === 0, `${name} back returns to the list`);
    await page.getByRole('button', { name: 'Open menu' }).click(); await wait(page, 400); await fits('drawer'); await page.keyboard.press('Escape');
    await clean(t, name); await t.context.close();
  });
}

await section('dark', async () => {
  const t = await open(browser, main.url, { dark: true }); await t.page.waitForSelector('.row'); await openRow(t.page, 'Handover scope'); await t.shot('memory-dark-desktop'); await t.context.close();
});

await main.stop(); await browser.close(); finish();
