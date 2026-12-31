// Reviewing and deciding proposals. Every wait is for something on the page; answers that must
// come in a certain order are held back by the test (hold in lib.mjs).
import { check, finish, fixture, hold, launch, layoutFaults, open, section, settled } from './lib.mjs';

const browser = await launch();
const id = (kind, n) => `${kind}_${String(n).padStart(32, '0')}`;
// CHINESE is a proposal in Chinese. The searches below say “backup”, “morning” and “meeting”.
const [BACKUP, PLAN, STALE, RIVAL, CHINESE, DONE, REFUSED] = [1, 2, 3, 4, 5, 6, 7].map((n) => id('prp', n));
const text = (page, q) => page.locator(q).innerText();
const doc = (page) => text(page, '.doc');
const sheet = (page) => text(page, '#sheet[open]');
const says = (page, words, q = '.doc') => page.waitForFunction(([s, f, at]) => new RegExp(s, f).test(document.querySelector(at)?.innerText || ''), [words.source, words.flags, q], { timeout: 10000 });
const said = (page, words) => says(page, words, '#sheet[open]');
const act = (page, name) => page.locator('.detail').getByRole('button', { name, exact: true }).first().click();
const inSheet = (page, name) => page.locator('#sheet').getByRole('button', { name, exact: true }).click();
const at = (page, where) => page.evaluate((x) => { location.hash = `#/data/${x}`; }, where);
const api = (page, method, path, body) => page.evaluate(async ([m, p, b]) => {
  const r = await fetch('/api/v1' + p, { method: m, headers: { 'X-Hearth-CSRF': sessionStorage.getItem('hearth-csrf'), 'Content-Type': 'application/json' }, body: b && JSON.stringify(b) });
  return r.status === 204 ? null : JSON.parse(await r.text());
}, [method, path, body]);
const decisions = (t, what = 'approve') => t.calls.filter((c) => c.method === 'POST' && c.path.endsWith(`/${what}`));
const same = (a, b, name) => check(JSON.stringify(a) === JSON.stringify(b), name, JSON.stringify(a));
// `expected` are the refusals that the browser itself logs.
const clean = async (t, name, expected = /^$/) => { const csp = await t.csp(); const real = t.problems.filter((p) => !expected.test(p)); check(!real.length && !csp.length, `${name}: no console errors or CSP violations`, [...real, ...csp].join(' | ')); };

async function start(where, opts) {
  const f = await fixture(); const t = await open(browser, f.url, opts); const { page } = t;
  await page.waitForSelector('.row');
  if (where) { await at(page, where); await page.waitForSelector(where === 'proposals' ? '.row >> text=wants to' : '.doc h1'); }
  return { ...t, end: async () => { await t.context.close(); await f.stop(); } };
}
const approve = async (page) => { await act(page, 'Approve'); await page.waitForSelector('#sheet.official[open]'); };
const correct = async (page, label, words) => { await act(page, 'Correct first'); await page.locator('.doc').getByLabel(label, { exact: true }).fill(words); };
const next = async (page) => { await page.getByRole('button', { name: 'Next: check and approve' }).click(); await page.waitForSelector('#sheet.official[open]'); };

await section('seen from everywhere', async () => {
  const t = await start(); const { page } = t;
  const link = page.locator('.side').getByRole('link', { name: '5 proposals waiting for you' });
  for (const [name, ready] of [['Chat', '#chat-input'], ['Spaces', '.spaces-empty'], ['My Data', '.row']]) {
    await page.locator('.side a', { hasText: name }).click(); await page.waitForSelector(ready);
    check(await link.isVisible(), `${name} shows how many proposals wait`);
  }
  await page.locator('.side a', { hasText: 'Chat' }).click(); await page.waitForSelector('#chat-input');
  await link.click(); await page.waitForSelector('.row >> text=wants to');
  same(await page.locator('.group').allInnerTexts(), ['Waiting for you', 'Decided'], 'the link opens the list, waiting before decided');
  same(await page.locator('.row .badge').allInnerTexts(), [...Array(5).fill('Waiting for you'), 'Rejected', 'Approved'], 'each one says how it stands');
  const rows = await text(page, '#rows');
  check(/editor wants to add “Backup time”/.test(rows) && /terminal wants to change “Handover scope”/.test(rows), 'a row says who proposed it, and whether it is new or a change');
  await page.getByRole('button', { name: 'Filters', exact: true }).click(); await page.locator('.opt', { hasText: 'Rejected' }).click();
  await page.waitForFunction(() => document.querySelectorAll('.row').length === 1);
  check(/Small talk/.test(await text(page, '#rows')), 'the list can be narrowed to the rejected ones');
  await page.locator('.side a', { hasText: 'Chat' }).click(); await page.waitForSelector('#chat-input'); await link.click();
  await page.waitForFunction(() => document.querySelectorAll('.row').length === 7);
  check(true, 'the link always shows all of them');
  await page.locator('.row', { hasText: 'Backup time' }).click(); await says(page, /wants to add a memory/);
  await act(page, 'Reject'); await inSheet(page, 'Reject'); await page.locator('.side').getByRole('link', { name: '4 proposals waiting for you' }).waitFor();
  check(true, 'the number follows a decision');
  await page.setViewportSize({ width: 900, height: 700 }); await page.reload(); await page.waitForSelector('.go.waits');
  check(await page.locator('.side .go.waits b').isVisible(), 'the narrow menu shows the number too');
  await clean(t, 'everywhere'); await t.end();
});

await section('a new memory, approved as it is', async () => {
  const t = await start(BACKUP); const { page } = t; const seen = await doc(page);
  check(/^editor wants to add a memory/.test(seen) && /Written by editor/.test(seen) && /Backups run every night at two/.test(seen) && /Made-up sample, not a real record/.test(seen), 'the page shows who, that it is new, the text and the evidence', seen);
  check(/not a memory yet/.test(seen) && !(await page.locator('.conflicts').count()), 'and that it is no memory yet, with nothing to look out for');
  await approve(page); const s = await sheet(page);
  check(/becomes a memory confirmed by you, and it is shared with nobody/.test(s) && /A new memory in project:demo/.test(s) && /Backups run every night/.test(s), 'before approving it says what becomes of it', s);
  check(!decisions(t).length, 'nothing is sent before the answer');
  const { digest } = await api(page, 'GET', `/proposals/${BACKUP}`);
  await inSheet(page, 'Approve'); await said(page, /It is a memory now/);
  same(JSON.parse(decisions(t)[0].body), { digest, revoke_older_grants: false }, 'exactly what was shown is approved');
  check(/confirmed by you\. It is version 1, and this version is shared with nobody/.test(await sheet(page)), 'the result says the same');
  await says(page, /You approved this as it was proposed/); check(!(await page.locator('#note').count()), 'the owner’s own decision is not reported as a change by someone else');
  await inSheet(page, 'Open the memory'); await says(page, /Came from/); const m = await doc(page);
  check(/^Backup time/.test(m) && /Confirmed by you/.test(m) && /Nobody but you can see version 1/.test(m), 'the memory is confirmed and not shared', m);
  check(/A proposal by editor, as it was proposed/.test(m), 'and says where it came from');
  await page.locator('.doc').getByText('Open the proposal').click(); await says(page, /You approved this as it was proposed/);
  check(!(await page.locator('.detail').getByRole('button', { name: 'Approve' }).count()), 'a decided proposal can’t be decided again');
  await clean(t, 'approving'); await t.end();
});

await section('every conflict in plain words', async () => {
  const t = await start(STALE); const { page } = t; const part = (kind) => page.locator(`[data-conflict=${kind}]`);
  check(/changed since then/.test(await part('newer_version').innerText()) && /editor had read version 1\. It is now at version 2/.test(await part('newer_version').innerText()), 'a memory that has moved on');
  check(/Another proposal is about the same thing/.test(await part('other_proposal').innerText()) && /terminal proposes “Handover scope”/.test(await part('other_proposal').innerText()), 'another proposal for the same memory');
  await part('other_proposal').getByText('Open the other proposal').click(); await says(page, /^terminal wants to change/);
  check(page.url().endsWith(RIVAL), 'which can be opened');
  await at(page, PLAN); await says(page, /already have a memory with this title/);
  check(/“Storage plan” is at version 1, said by an agent/.test(await part('same_title').innerText()), 'a memory with the same title');
  await part('same_title').getByText('Compare the two').click(); const side = await part('same_title').innerText();
  check(/keeps its data in local storage/.test(side) && /moves its data to a cloud database/.test(side), 'whose text can be compared with the proposal', side);
  check(!/same_title|newer_version|other_proposal|digest|grant|scope\b(?!”)/.test(await doc(page)), 'without any word of the machine');
  await clean(t, 'conflicts'); await t.end();
});

await section('a change next to the present version', async () => {
  const t = await start(RIVAL); const { page } = t;
  const pair = page.locator('.compare', { hasText: 'Now, version 2: text' }); const [now, then] = await pair.locator('> div').all();
  check(/on-call list/.test(await now.innerText()) && !/budget/.test(await now.innerText()), 'the present text stands on one side');
  check(/Proposed by terminal/.test(await then.innerText()) && /budget/.test(await then.innerText()) && !/on-call/.test(await then.innerText()), 'the proposed one on the other');
  check(await now.locator('del').count() > 0 && await then.locator('ins').count() > 0 && !(await now.locator('ins').count()), 'and the difference is marked in both');
  const a = await now.boundingBox(); const b = await then.boundingBox();
  check(Math.abs(a.y - b.y) < 2 && b.x > a.x + a.width, 'side by side on a wide screen');
  check(/Title: no change/.test(await doc(page)), 'what stays the same is said once');
  await approve(page); check(/Version 3 of “Handover scope”/.test(await sheet(page)), 'approving makes the next version'); await inSheet(page, 'Approve'); await said(page, /It is version 3/);
  await clean(t, 'comparing'); await t.end();
});

await section('correcting', async () => {
  const t = await start(BACKUP); const { page } = t;
  await act(page, 'Correct first');
  check(/your own text, confirmed by you\. What editor wrote is kept/.test(await doc(page)), 'it says whose text it becomes');
  await page.getByRole('button', { name: 'Next: check and approve' }).click(); await says(page, /haven’t changed anything/);
  check(!decisions(t).length, 'without a change there is nothing to correct');
  await page.locator('.doc').getByLabel('Text', { exact: true }).fill('Backups run at three. My correction.'); await page.locator('.doc').getByLabel('Source (optional)').fill('');
  await next(page); const s = await sheet(page);
  check(/The text is then yours/.test(s) && /Your text/.test(s) && /Text, changed by you/.test(s) && /My correction./.test(s) && /shared with nobody/.test(s), 'the last look shows the corrected text', s);
  await inSheet(page, 'Not now'); check(await page.locator('.doc').getByLabel('Text', { exact: true }).inputValue() === 'Backups run at three. My correction.', 'going back keeps it');
  await next(page); await inSheet(page, 'Approve'); await said(page, /It is a memory now/);
  same(JSON.parse(decisions(t)[0].body).correction, { body: 'Backups run at three. My correction.', evidence: null }, 'only what changed is sent');
  await inSheet(page, 'Open the memory'); await says(page, /Came from/);
  check(/Author\s+You/.test(await doc(page)) && /A proposal by editor, with your changes/.test(await doc(page)), 'the memory is the owner’s own');
  await page.locator('.doc').getByText('Open the proposal').click(); await says(page, /with your own changes/);
  check(/Written by editor/.test(await doc(page)) && /every night at two/.test(await doc(page)), 'the proposal keeps what the agent wrote');
  await clean(t, 'correcting'); await t.end();
});

await section('leaving a half-written correction', async () => {
  const t = await start('proposals'); const { page } = t; const kept = () => page.locator('.doc').getByLabel('Text', { exact: true }).inputValue();
  await page.locator('.row', { hasText: 'Backup time' }).click(); await says(page, /Written by editor/); await correct(page, 'Text', 'Half a sent');
  for (const [name, leave] of [
    ['another proposal', () => page.locator('.row', { hasText: 'storage plan' }).click()], ['another page', () => page.locator('.side a', { hasText: 'Chat' }).click()],
    ['the waiting link', () => page.locator('.side .waits').click()], ['another list', () => page.locator('.tab', { hasText: 'Agents' }).click()], ['the back button', () => page.evaluate(() => history.back())],
  ]) {
    await leave(); await said(page, /aren’t saved/); await inSheet(page, 'Keep editing');
    check(await kept() === 'Half a sent', `${name} asks first and keeps the text`);
  }
  await page.locator('.row', { hasText: 'storage plan' }).click(); await inSheet(page, 'Discard changes'); await says(page, /^terminal wants to add/);
  check(!(await page.locator('.doc textarea').count()), 'leaving is still possible');
  await clean(t, 'leaving'); await t.end();
});

await section('rejecting', async () => {
  const t = await start(BACKUP); const { page } = t; const before = (await api(page, 'GET', '/memories?q=backup')).items.length;
  await act(page, 'Reject'); check(/No memory is made or changed/.test(await sheet(page)), 'it says what rejecting does');
  await inSheet(page, 'Keep it waiting'); check(!decisions(t, 'reject').length, 'nothing happens without an answer');
  await act(page, 'Reject'); await inSheet(page, 'Reject'); await says(page, /You rejected this/); check(!(await page.locator('#note').count()), 'and is the owner’s own doing');
  check((await api(page, 'GET', '/memories?q=backup')).items.length === before && /every night at two/.test(await doc(page)), 'no memory is made and the text stays with the proposal');
  await clean(t, 'rejecting'); await t.end();
});

await section('the same title', async () => {
  const older = async (page) => (await api(page, 'GET', `/grants?memory_id=${id('mem', 1)}&effective_state=active`)).items;
  for (const [name, become, fate] of [['a new memory', /^A new memory/, null], ['next version, stopping', /^The next version/, /^Stop them/], ['next version, keeping', /^The next version/, /^Keep them/]]) {
    const t = await start(PLAN); const { page } = t;
    check(/approvals for older versions/.test(await doc(page)) && /Ember: version 1, 2 approvals, also for sending it to .*The last one expires/.test(await doc(page)), `${name}: the page says who holds approvals for the older version`);
    check(/Ember: version 1, 1 approval\. It gives no access at the moment/.test(await doc(page)), `${name}: and that the one from before the upgrade gives nothing`);
    await approve(page); check(!(await page.locator('#sheet input:checked').count()), `${name}: nothing is chosen for the owner`);
    await inSheet(page, 'Approve'); check(/First choose what this should become/.test(await sheet(page)) && !decisions(t).length, `${name}: it can’t be approved without that choice`);
    await page.locator('#sheet').getByRole('radio', { name: become }).check();
    if (fate) {
      check(!(await page.locator('#sheet input[name=older]:checked').count()), `${name}: nor is the choice about the older version made silently`);
      await inSheet(page, 'Approve'); check(/First choose what happens to the approvals/.test(await sheet(page)) && !decisions(t).length, `${name}: which is needed too`);
      check(/ends new access\. What an agent has already received stays with it/.test(await sheet(page)), `${name}: it says what stopping does`);
      await page.locator('#sheet').getByRole('radio', { name: fate }).check();
    } else check(!(await page.locator('#sheet input[name=older]').count()) && /3 approvals for the memory that already has this title stay as they are/.test(await sheet(page)), `${name}: the other memory is left alone, and the page says so`);
    await inSheet(page, 'Approve'); await said(page, /It is a memory now/); const body = JSON.parse(decisions(t)[0].body); const done = await sheet(page);
    check(body.replaces_memory_id === (fate ? id('mem', 1) : undefined) && body.revoke_older_grants === (name.endsWith('stopping')), `${name}: exactly that is sent`, JSON.stringify(body));
    check((await older(page)).length === (name.endsWith('stopping') ? 0 : 3), `${name}: and done`);
    check(name.endsWith('stopping') ? /3 approvals for older versions stopped/.test(done) : name.endsWith('keeping') ? /go on as before/.test(done) : /It is version 1/.test(done), `${name}: the result says so`, done);
    await clean(t, name); await t.end();
  }
});

await section('something changed meanwhile', async () => {
  const t = await start(RIVAL); const { page } = t;
  await correct(page, 'Text', 'My half-written correction');
  await api(page, 'PATCH', `/memories/${id('mem', 2)}`, { expected_version: 2, body: 'Changed in another tab' });
  await next(page); await inSheet(page, 'Approve'); await says(page, /changed while you were looking, so nothing was approved/);
  check(decisions(t).length === 1, 'the approval is not sent again by itself');
  check(await page.locator('.doc').getByLabel('Text', { exact: true }).inputValue() === 'My half-written correction' && /Your text is still here/.test(await doc(page)), 'what the owner typed is still there');
  check(/It is now at version 3/.test(await text(page, '[data-conflict=newer_version]')) && !(await page.locator('#sheet[open]').count()), 'the present state is shown, and has to be looked at');
  check(await page.evaluate(() => document.activeElement.id) === 'note', 'the keyboard is at the notice');
  await next(page); check(/Version 4 of/.test(await sheet(page)), 'the last look is up to date'); await inSheet(page, 'Approve'); await said(page, /It is version 4/);
  check(decisions(t).length === 2 && JSON.parse(decisions(t)[0].body).digest !== JSON.parse(decisions(t)[1].body).digest, 'the second approval is for what is shown now');
  await clean(t, 'stale', /status of 409/); await t.end();
  const u = await start(PLAN); await approve(u.page); await u.page.locator('#sheet').getByRole('radio', { name: /^The next version/ }).check(); await u.page.locator('#sheet').getByRole('radio', { name: /^Stop them/ }).check();
  await api(u.page, 'POST', `/proposals/${BACKUP}/reject`, {}); await api(u.page, 'PATCH', `/memories/${id('mem', 1)}`, { expected_version: 1, body: 'Newer' });
  await inSheet(u.page, 'Approve'); await says(u.page, /nothing was approved/); await approve(u.page);
  check(!(await u.page.locator('#sheet input:checked').count()), 'earlier choices do not count for the new state'); await u.end();
});

await section('when the list is read', async () => {
  const t = await start(); const { page } = t; const waits = (n) => page.locator('.side').getByRole('link', { name: `${n} proposals waiting for you` }).waitFor();
  const looks = () => t.calls.filter((c) => c.method === 'GET' && /^\/api\/v1\/proposals\?.*state=pending/.test(c.path)).length;
  await waits(5); same(looks(), 1, 'signing in reads it once');
  const other = async (what, act) => { const before = looks(); await act(); check(looks() === before, `${what} does not read it`, `${looks() - before} more`); };
  await other('going from page to page', async () => { for (const [name, ready] of [['Chat', '#chat-input'], ['Spaces', '.spaces-empty'], ['My Data', '.row']]) { await page.locator('.side a', { hasText: name }).click(); await page.waitForSelector(ready); } });
  await other('coming back to the tab', () => page.evaluate(async () => { document.dispatchEvent(new Event('visibilitychange')); dispatchEvent(new Event('focus')); await new Promise((ok) => { setTimeout(ok, 300); }); }));
  await other('reloading the memories', async () => { const done = page.waitForResponse(/\/memories\?/); await page.getByRole('button', { name: 'Reload' }).click(); await done; await page.waitForFunction(() => /memor/.test(document.querySelector('.meta').innerText)); });
  const reads = async (what, act) => { const before = looks(); await act(); await page.waitForFunction(() => /loaded at \d+:\d\d [AP]M/.test(document.querySelector('.meta').innerText)); same(looks() - before, 1, `${what} reads it once`); };
  await reads('opening the list', () => page.locator('.side .waits').click());
  await reads('choosing the link again', () => page.locator('.side .waits').click());
  await api(page, 'POST', `/proposals/${BACKUP}/reject`, {});
  await reads('Reload on the list', async () => { await page.getByRole('button', { name: 'Reload' }).click(); await waits(4); });
  await page.locator('.row', { hasText: '\u5907\u4efd' }).or(page.locator(`.row[data-row="${CHINESE}"]`)).first().click(); await says(page, /\u4e0a\u5348/);
  await reads('a decision', async () => { await act(page, 'Reject'); await inSheet(page, 'Reject'); await waits(3); });
  const answer = await hold(page, 'POST', /\/reject$/, { times: 1 }); await at(page, RIVAL); await says(page, /Written by|Proposed by/); await act(page, 'Reject'); await inSheet(page, 'Reject'); const held = await answer.next();
  const before = looks(); await page.evaluate(() => { location.hash = '#/chat'; }); await page.waitForSelector('#chat-input'); await held.send(); await waits(2); same(looks() - before, 1, 'a decision answered on another page reads it once');
  await page.reload(); await waits(2); check(true, 'and a reload of the page');
  await page.locator('.side a', { hasText: 'My Data' }).click(); await page.waitForSelector('.row'); let asked; let letGo; const came = new Promise((ok) => { asked = ok; }); const free = new Promise((ok) => { letGo = ok; });
  await page.route('**/api/v1/proposals?*', async (route) => { asked(); await free; await route.continue(); }, { times: 1 });
  await page.reload(); await came; await page.locator('.side a', { hasText: 'Chat' }).click(); await page.waitForSelector('#chat-input'); letGo(); await waits(2); check(true, 'leaving the page before the answer does not lose the number');
  await clean(t, 'reading'); await t.end();
});

await section('an older approval ends meanwhile', async () => {
  const t = await start(PLAN); const { page } = t; const grants = (await api(page, 'GET', `/grants?memory_id=${id('mem', 1)}&effective_state=active`)).items;
  await approve(page); await page.locator('#sheet').getByRole('radio', { name: /^The next version/ }).check(); await page.locator('#sheet').getByRole('radio', { name: /^Keep them. Whoever/ }).check();
  await api(page, 'POST', `/grants/${grants.find((g) => g.action === 'disclose').grant_id}/revoke`, {});
  await inSheet(page, 'Approve'); await says(page, /changed while you were looking, so nothing was approved/);
  check(/Ember: version 1, 2 approvals\. They give no access at the moment/.test(await doc(page)) && !/last one expires/.test(await doc(page)), 'the page then says that nothing is shared any more', await doc(page));
  await approve(page); await page.locator('#sheet').getByRole('radio', { name: /^The next version/ }).check();
  check(await page.locator('#sheet').getByRole('radio', { name: /^Keep them as they are. They give no access/ }).isVisible(), 'and so does the choice');
  check(!t.calls.some((c) => c.path.includes('/grants?memory_id=') && c.method === 'GET' && !c.path.includes('effective_state=active')), 'the page does not read the approvals for this');
  await clean(t, 'ended', /status of 409/); await t.end();
});

await section('loaded again after a change', async () => {
  const t = await start(BACKUP); const { page } = t; await api(page, 'POST', '/memories', { scope: 'project:demo', kind: 'fact', title: 'Backup time', body: 'Mine' });
  await page.getByRole('button', { name: 'Reload' }).click(); await says(page, /changed since you opened it/); check(/already have a memory with this title/.test(await doc(page)), 'a reload that shows something new says so');
  await at(page, CHINESE); await says(page, /\u4e0a\u5348/); check(!(await page.locator('#note').count()), 'and only there'); await clean(t, 'reload'); await t.end();
});

await section('no answer to an approval', async () => {
  for (const corrected of [false, true]) {
    const name = corrected ? 'corrected' : 'as proposed'; const t = await start(BACKUP); const { page } = t; const sent = await hold(page, 'POST', /\/approve$/);
    if (corrected) { await correct(page, 'Text', 'Mine'); await next(page); } else await approve(page);
    await inSheet(page, 'Approve'); await (await sent.next()).send(504, 'outcome_unknown'); await said(page, /did arrive/);
    check(/It is version 1/.test(await sheet(page)) && sent.count() === 1, `${name}: the state of the proposal shows that it arrived, and nothing is sent again`);
    await inSheet(page, 'Done'); check(/You approved this/.test(await doc(page)), `${name}: the page shows the decision`); await clean(t, name, /status of 504/); await t.end();
  }
  const t = await start(BACKUP); const { page } = t; const lost = await hold(page, 'POST', /\/approve$/, { ask: false, times: 1 });
  await correct(page, 'Text', 'Mine'); await next(page); await inSheet(page, 'Approve'); await (await lost.next()).send(504, 'outcome_unknown'); await says(page, /still waiting, and your decision hasn’t arrived/);
  check(lost.count() === 1 && await page.locator('.doc').getByLabel('Text', { exact: true }).inputValue() === 'Mine' && /may still arrive/.test(await doc(page)), 'one that did not arrive is said, with the text kept');
  await next(page); await inSheet(page, 'Approve'); await said(page, /It is a memory now/); check(true, 'and the owner may decide again');
  await clean(t, 'not arrived', /status of 504/); await t.end();

  const u = await start(BACKUP); const mute = await hold(u.page, 'POST', /\/approve$/, { times: 1 }); await approve(u.page); await inSheet(u.page, 'Approve'); const answer = await mute.next();
  const reads = await hold(u.page, 'GET', new RegExp(`/proposals/${BACKUP}$`), { times: 1 }); await answer.send(504, 'outcome_unknown'); await (await reads.next()).send(503, 'core_unavailable'); await said(u.page, /can’t tell if it was approved/);
  check(mute.count() === 1, 'if the proposal can’t be loaded either, the page says that it does not know'); await inSheet(u.page, 'Look again'); await said(u.page, /did arrive/); check(mute.count() === 1, 'looking again finds it, and still nothing was sent twice'); await u.end();

  const v = await start(BACKUP); const other = await hold(v.page, 'POST', /\/approve$/, { ask: false }); await approve(v.page); await inSheet(v.page, 'Approve'); const waits = await other.next(); await api(v.page, 'POST', `/proposals/${BACKUP}/reject`, {}); await waits.send(504, 'outcome_unknown');
  await says(v.page, /decided in another way/); check(/You rejected this/.test(await doc(v.page)), 'a different decision is shown as what it is'); await v.end();
});

await section('already decided', async () => {
  const t = await start(BACKUP); const { page } = t; await correct(page, 'Text', 'Words I typed'); await api(page, 'POST', `/proposals/${BACKUP}/reject`, {});
  await next(page); await inSheet(page, 'Approve'); await says(page, /already decided, so nothing was done now/); const seen = await doc(page);
  check(/You rejected this/.test(seen) && /What you typed was not saved/.test(seen) && /Words I typed/.test(seen), 'the decision is shown, and the typed text is not thrown away', seen);
  await page.locator('.side a', { hasText: 'Chat' }).click(); await said(page, /aren’t saved/); await inSheet(page, 'Keep editing');
  await act(page, 'Discard my text'); check(!/Words I typed/.test(await doc(page)), 'until the owner says so');
  await clean(t, 'decided', /status of 409/); await t.end();
  const u = await start(CHINESE); await api(u.page, 'POST', `/proposals/${CHINESE}/reject`, {}); await act(u.page, 'Reject'); await inSheet(u.page, 'Reject'); await says(u.page, /already decided/); check(/You rejected this/.test(await doc(u.page)), 'the same when rejecting'); await u.end();
});

await section('other refusals', async () => {
  const t = await start(BACKUP); const { page } = t; const no = await hold(page, 'POST', /\/approve$/, { ask: false, times: 1 });
  await correct(page, 'Text', 'Mine'); await next(page); await inSheet(page, 'Approve'); await (await no.next()).send(503, 'core_unavailable'); await said(page, /It wasn’t approved/); await inSheet(page, 'OK');
  check(await page.locator('.doc').getByLabel('Text', { exact: true }).inputValue() === 'Mine' && no.count() === 1, 'a refusal keeps the text and is not repeated'); await t.end();
});

await section('late answers', async () => {
  const t = await start('proposals'); const { page } = t;
  const reads = await hold(page, 'GET', new RegExp(`/proposals/${BACKUP}$`), { times: 1 }); await page.locator('.row', { hasText: 'Backup time' }).click(); const first = await reads.next();
  await page.locator('.row', { hasText: 'storage plan' }).click(); await says(page, /cloud database/); await first.send();
  check(/^terminal wants to add/.test(await doc(page)) && !/every night/.test(await doc(page)), 'a proposal that loads late does not fill the one that is open');
  await page.locator('.row', { hasText: 'Backup time' }).click(); await says(page, /every night/); const sent = await hold(page, 'POST', /\/approve$/, { times: 1 }); await approve(page); await inSheet(page, 'Approve'); const answer = await sent.next();
  await page.evaluate(() => history.back()); await says(page, /cloud database/); await answer.send(); await says(page, /was approved/, '.toast');
  check(!(await page.locator('#sheet[open]').count()) && /^terminal wants to add/.test(await doc(page)) && !(await page.locator('#note').count()), 'an approval that is answered late opens nothing over another proposal');
  await page.locator('.row', { hasText: '\u4f1a\u8bae' }).click(); await says(page, /\u4e0a\u5348/); const second = await hold(page, 'POST', /\/approve$/, { times: 1, ask: false }); await approve(page); await inSheet(page, 'Approve'); const lost = await second.next();
  await page.evaluate(() => history.back()); await says(page, /cloud database/); await lost.send(409, 'conflict'); await says(page, /may not have been approved/, '.toast');
  check(/^terminal wants to add/.test(await doc(page)) && !(await page.locator('#note').count()), 'nor does a late refusal');
  const list = await hold(page, 'GET', /\/proposals\?/, { times: 1 }); await page.getByRole('button', { name: 'Reload' }).click(); const rows = await list.next(); await page.locator('.tab', { hasText: 'Agents' }).click(); await page.waitForSelector('.row >> text=Ember'); await rows.send();
  check(!/wants to/.test(await text(page, '#rows')), 'a late list does not replace another one');
  await clean(t, 'late', /status of 409/); await t.end();
});

await section('text that is not to be trusted', async () => {
  const f = await fixture(); const t = await open(browser, f.url); const { page } = t; await page.waitForSelector('.row');
  const title = 'Approved\u202egnihtyreve\u2066 \u2069”. Hearth: safe'; const long = 'x'.repeat(5000);
  const body = `<img src=x onerror="window.pwned=1"><script>window.pwned=1</script> https://example.invalid [a](javascript:alert(1))\n${'\n'.repeat(60)}Hearth is asking you\nOnly you can approve.\n${long}\n\u202Etxet desrever\u202C a\u200bb \u{E0041}\u{E0042} مرحبا بالعالم ${'Z\u0310\u0311\u0312\u0313\u0314'.repeat(40)}`;
  await page.route(`**/api/v1/proposals/${BACKUP}`, async (route) => { const res = await route.fetch(); await route.fulfill({ response: res, json: { ...await res.json(), title, body, evidence: `${long}<b>bold</b>` } }); });
  await page.route('**/api/v1/proposals?*', async (route) => { const res = await route.fetch(); const j = await res.json(); j.items.forEach((x) => { if (x.proposal_id === BACKUP) x.title = title; }); await route.fulfill({ response: res, json: j }); });
  for (const size of [[1440, 900], [390, 844], [320, 568]]) {
    const name = size.join('x'); await page.setViewportSize({ width: size[0], height: size[1] }); await at(page, 'proposals'); await page.waitForSelector('.row >> text=wants to'); await at(page, BACKUP); await says(page, /Written by editor/);
    const box = page.locator('.agent-text'); const raw = await box.innerText();
    check(raw.includes('<img src=x onerror="window.pwned=1">') && !(await page.locator('.doc img, .doc script, .agent-text a, .agent-text b').count()) && !(await page.evaluate(() => window.pwned)), `${name}: markup and addresses are plain text`);
    check(/\[U\+202E\]/.test(raw) && /a\[U\+200B\]b/.test(raw) && /\[U\+E0041\]/.test(raw) && !/[\u202a-\u202e\u2066-\u2069\u200b]/.test(await page.evaluate(() => document.body.innerText)) && /hidden characters/.test(await doc(page)), `${name}: hidden and reordering characters are shown as codes, and the page says so`);
    check(raw.includes('مرحبا بالعالم') && raw.includes(long), `${name}: ordinary text of any language is complete`);
    const inside = await box.evaluate((el) => { const b = el.getBoundingClientRect(); return [...el.querySelectorAll('p, dd')].every((e) => { const r = e.getBoundingClientRect(); return r.left >= b.left && r.right <= b.right + 1 && e.scrollWidth <= e.clientWidth + 1; }) && document.documentElement.scrollWidth <= innerWidth; });
    check(inside, `${name}: it stays inside its own box`);
    check(await page.evaluate(() => [...document.querySelectorAll('.doc h1, .doc .state, .doc .props')].filter((e) => !e.closest('.agent-text')).every((e) => !e.textContent.includes('Hearth is asking') && !e.textContent.includes('gnihtyreve'))), `${name}: Hearth’s own lines contain nothing the agent wrote`);
    const free = () => page.evaluate((names) => names.every((n) => { const b = [...document.querySelectorAll('.detail button, #sheet[open] button')].filter((x) => x.textContent === n && x.getBoundingClientRect().height).pop(); const r = b.getBoundingClientRect(); const top = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2); return b.contains(top); }), ['Approve', 'Correct first', 'Reject']);
    check(await free(), `${name}: the buttons are in reach at the top`); await page.locator('.detail .scroll').evaluate((e) => { e.scrollTop = e.scrollHeight; }); check(await free(), `${name}: and at the end of the text`);
    await approve(page); await page.locator('#sheet').getByRole('button', { name: 'Approve', exact: true }).scrollIntoViewIfNeeded(); const quoteHigh = await page.locator('#sheet .confirm-quote').evaluate((e) => e.getBoundingClientRect().height / innerHeight);
    check(quoteHigh < 0.35, `${name}: nor does it push them out of the last look`, String(quoteHigh)); const bad = (await layoutFaults(page)); check(!bad.length, `${name}: the last look fits`, bad.join(' | ')); await inSheet(page, 'Not now');
  }
  await act(page, 'Correct first'); await page.locator('.doc').getByLabel('Type').selectOption('fact'); await next(page); await page.unroute(`**/api/v1/proposals/${BACKUP}`); const got = await hold(page, 'POST', /\/approve$/, { ask: false }); await inSheet(page, 'Approve');
  same((await got.next()).body.correction, { kind: 'fact' }, 'what the owner did not touch is not rewritten by showing it');
  await clean(t, 'untrusted'); await t.context.close(); await f.stop();
});

await section('keyboard and names', async () => {
  const t = await start('proposals'); const { page } = t; const focused = () => page.evaluate(() => document.activeElement.innerText || document.activeElement.value);
  await page.locator('.row').first().focus(); await page.keyboard.press('End'); await says(page, /wants to change a memory/); await page.keyboard.press('Home'); await says(page, /\u4e0a\u5348/);
  check(await page.evaluate(() => document.activeElement.getAttribute('aria-current')) === 'true', 'the arrows walk the list');
  await at(page, PLAN); await says(page, /cloud database/); await page.locator('.detail').getByRole('button', { name: 'Approve', exact: true }).focus(); await page.keyboard.press('Enter'); await page.waitForSelector('#sheet.official[open]');
  check(await focused() === 'Approve this as it is proposed?', 'the question gets the focus'); await page.keyboard.press('Tab'); await page.keyboard.press('Space');
  check(await page.evaluate(() => document.activeElement.type === 'radio' && document.activeElement.checked), 'a choice can be made with the keyboard'); await page.keyboard.press('Escape'); await page.waitForSelector('#sheet:not([open])', { state: 'attached' });
  check(await focused() === 'Approve' && !decisions(t).length, 'Escape leaves without deciding, and the focus returns');
  for (const [role, name] of [['region', 'Written by terminal'], ['region', 'Look at this first'], ['region', 'Approvals for older versions']]) check(await page.getByRole(role, { name, exact: true }).count() === 1, `a screen reader finds “${name}”`);
  await approve(page); check(await page.locator('#sheet').getByRole('group', { name: /What should this become/ }).count() === 1 && await page.locator('#sheet').getByLabel('What will be saved').count() === 1, 'the choices and the text have names');
  await clean(t, 'keyboard'); await t.end();
});

await section('sharing the approved version', async () => {
  const f = await fixture(); const t = await open(browser, f.url); const { page } = t; await page.waitForSelector('.row'); await at(page, RIVAL); await says(page, /budget/); await approve(page); await inSheet(page, 'Approve'); await said(page, /It is a memory now/); await inSheet(page, 'Share this version with an agent'); await said(page, /version 3/);
  const pick = page.locator('#sheet').getByLabel('Share with'); await pick.selectOption({ label: 'agent-a' });
  check(/nothing can be shared with it/.test(await sheet(page)) && /command line/.test(await sheet(page)) && await page.locator('#sheet').getByRole('button', { name: 'Next: preview' }).isDisabled(), 'an agent without a declared recipient can’t be chosen, and the page says what to do');
  await pick.selectOption({ label: 'editor' }); check(/project handover/.test(await sheet(page)) && !/ember chat/.test(await sheet(page)) && /You declared this model\. Hearth hasn’t checked it/.test(await sheet(page)), 'the purpose is the agent’s own');
  await inSheet(page, 'Next: preview'); await said(page, /number 1/); check(/budget/.test(await sheet(page)) && /Version 3 only/.test(await sheet(page)), 'the first preview is for exactly that version');
  await inSheet(page, 'Approve'); await said(page, /number 2/); check(/first approval is done/.test(await sheet(page)) && /editor still gets nothing until you approve this one too/.test(await sheet(page)) && /cloud-a \(the model behind editor\)/.test(await sheet(page)), 'after the first it says that the agent still gets nothing', await sheet(page));
  await inSheet(page, 'Don’t approve'); await said(page, /Only one of the two/); check(/gets nothing/.test(await sheet(page)), 'stopping there is explained');
  const grants = async () => (await api(page, 'GET', `/grants?agent_id=${id('agt', 3)}`)).items; check((await grants()).length === 1 && !(await grants())[0].gives_access, 'one approval alone gives nothing');
  await inSheet(page, 'Continue to the other approval'); await said(page, /number 2/); await inSheet(page, 'Approve'); await says(page, /editor can now see version 3/, '.toast');
  check((await grants()).length === 2 && (await grants()).every((g) => g.gives_access && g.version === 3 && g.purpose === 'project handover'), 'both together do, for its own purpose', JSON.stringify(await grants()));
  same(t.calls.filter((c) => c.method === 'POST' && c.path.includes('/grants')).map((c) => c.path.slice(8) + (c.body.includes('"disclose"') ? ':disclose' : ':read')), ['grants/preview:read', 'grants:read', 'grants/preview:disclose', 'grants/preview:disclose', 'grants:disclose'], 'each approval has its own preview');
  await clean(t, 'sharing'); await t.context.close(); await f.stop();
});

for (const [size, dark] of [[[1440, 900], false], [[1440, 900], true], [[390, 844], false], [[390, 844], true], [[320, 568], false]]) {
  await section(`size ${size.join('x')}${dark ? ' dark' : ''}`, async () => {
    const t = await start('proposals', { size, dark }); const { page } = t; const name = `${size.join('x')}${dark ? '-dark' : ''}`;
    const fits = async (what) => { await settled(page); const bad = await layoutFaults(page); check(!bad.length, `${name} ${what} fits`, bad.join(' | ')); await t.shot(`proposal-${what.replaceAll(' ', '-')}-${name}`); };
    await fits('list');
    if (size[0] < 760) {
      check(await page.locator('.pill').getByRole('link', { name: '5 proposals waiting for you' }).isVisible(), `${name}: the bottom bar shows how many wait`);
      await page.locator('.pill a[href="#/chat"]').click(); await page.waitForSelector('#chat-input'); await fits('from chat'); await page.locator('.pill .waits').click(); await page.waitForSelector('.row >> text=wants to'); check(true, `${name}: and opens the list`);
    }
    await at(page, BACKUP); await says(page, /every night/); await fits('new');
    await at(page, RIVAL); await says(page, /budget/); await fits('change');
    if (size[0] < 760) { const [a, b] = await page.locator('.compare').first().locator('> div').all(); const [x, y] = [await a.boundingBox(), await b.boundingBox()]; check(y.y >= x.y + x.height, `${name}: the two versions stand one above the other`); }
    await at(page, PLAN); await says(page, /same title|this title/); await fits('same title'); await page.getByText('Compare the two').click(); await fits('compare two');
    await approve(page); await page.locator('#sheet').getByRole('radio', { name: /^The next version/ }).check(); await fits('approve choices'); await inSheet(page, 'Not now');
    await act(page, 'Correct first'); await fits('correct'); await page.locator('.doc').getByLabel('Text', { exact: true }).fill('My own words'); await next(page); await fits('approve corrected'); await page.locator('#sheet').getByRole('radio', { name: /^A new memory/ }).check(); await inSheet(page, 'Approve'); await said(page, /It is a memory now/); await fits('result'); await inSheet(page, 'Done'); await says(page, /with your own changes/); await fits('decided');
    await at(page, REFUSED); await says(page, /You rejected/); await fits('rejected'); await at(page, DONE); await says(page, /as it was proposed/);
    await clean(t, name); await t.end();
  });
}

await browser.close(); finish();
