// What agents may do and really see, approvals and requests that no longer count, where a memory
// came from, and what the activity says about proposals. No sleeps: see proposals.test.mjs.
import { check, finish, fixture, hold, launch, layoutFaults, open, section, settled } from './lib.mjs';

const browser = await launch();
const id = (kind, n) => `${kind}_${String(n).padStart(32, '0')}`;
const [EMBER, OLD, EDITOR, TERMINAL] = [1, 2, 3, 4].map((n) => id('agt', n));
const doc = (page) => page.locator('.doc').innerText();
const sheet = (page) => page.locator('#sheet[open]').innerText();
const says = (page, words, q = '.doc') => page.waitForFunction(([s, f, at]) => new RegExp(s, f).test(document.querySelector(at)?.innerText || ''), [words.source, words.flags, q], { timeout: 10000 });
const said = (page, words) => says(page, words, '#sheet[open]');
const act = (page, name) => page.locator('.detail').getByRole('button', { name, exact: true }).first().click();
const inSheet = (page, name) => page.locator('#sheet').getByRole('button', { name, exact: true }).click();
const at = (page, where) => page.evaluate((x) => { location.hash = `#/data/${x}`; }, where);
const tab = async (page, name) => { await page.locator('.tab', { hasText: name }).click(); await page.waitForFunction(() => document.querySelector('#rows').getAttribute('aria-busy') === 'false' && document.querySelector('.row')); };
const api = (page, method, path, body) => page.evaluate(async ([m, p, b]) => {
  const r = await fetch('/api/v1' + p, { method: m, headers: { 'X-Hearth-CSRF': sessionStorage.getItem('hearth-csrf'), 'Content-Type': 'application/json' }, body: b && JSON.stringify(b) });
  return JSON.parse(await r.text());
}, [method, path, body]);
const agent = async (page, which) => (await api(page, 'GET', '/agents')).items.find((a) => a.agent_id === which);
const posts = (t, what) => t.calls.filter((c) => c.method === 'POST' && c.path.includes(what)).map((c) => JSON.parse(c.body));
const change = (page, url, edit) => page.route(url, async (route) => { const res = await route.fetch(); const j = await res.json(); edit(j); await route.fulfill({ response: res, json: j }); });
const clean = async (t, name, expected = /^$/) => { const csp = await t.csp(); const real = t.problems.filter((p) => !expected.test(p)); check(!real.length && !csp.length, `${name}: no console errors or CSP violations`, [...real, ...csp].join(' | ')); };
async function start(where, opts) {
  const f = await fixture(); const t = await open(browser, f.url, opts); await t.page.waitForSelector('.row');
  if (where) { await at(t.page, where); await t.page.waitForSelector('.doc h1'); }
  return { ...t, end: async () => { await t.context.close(); await f.stop(); } };
}

await section('list of agents', async () => {
  const t = await start(); const { page } = t; await tab(page, 'Agents'); const rows = await page.locator('#rows').innerText();
  check(await page.locator('.row').count() === 4 && /editor\s+Recipient: cloud-a, declared by you, not checked/.test(rows), 'each agent says who receives its content, and that nobody checked it', rows);
  check(/agent-a\s+No recipient declared, so it gets nothing/.test(rows), 'or that nobody is declared');
  check(/registered in the command line, with hearth-owner agent-add/.test(rows) && !(await page.locator('#rows').getByRole('button').count()), 'the end of the list says how to register another');
  await page.locator('.row', { hasText: 'editor' }).click(); await says(page, /^editor/);
  check(page.url().endsWith(EDITOR), 'an agent opens'); await clean(t, 'list'); await t.end();
});

await section('recipient', async () => {
  const t = await start(EDITOR); const { page } = t;
  check(/cloud-a\. Declared by you, not checked/.test(await doc(page)) && /hearth-owner agent-provider agt_0+3 provider:<name>/.test(await doc(page)) && /Every approval for this agent then ends/.test(await doc(page)), 'a declared one, how to change it and what that does');
  await at(page, OLD); await says(page, /^agent-a/); const seen = await doc(page);
  check(/No recipient is declared\. Nothing can be approved for agent-a, and it receives nothing/.test(seen) && /To declare one, use the command line: hearth-owner agent-provider/.test(seen), 'a missing one', seen);
  check(/could write memories itself in project:demo\. That has no effect any more/.test(seen), 'what it could do before the upgrade is history');
  await clean(t, 'recipient'); await t.end();
});

await section('the two permissions', async () => {
  const t = await start(EDITOR); const { page } = t;
  check(/May propose in project:demo/.test(await doc(page)) && /May not ask for access/.test(await doc(page)), 'the page says what it may do');
  await act(page, 'Let it propose in another category'); await inSheet(page, 'Next'); await said(page, /can only use lowercase/);
  await page.locator('#sheet').getByLabel(/^Category/).fill('personal'); await inSheet(page, 'Next'); await said(page, /Let editor propose in personal\?/);
  check(/Nothing becomes a memory until you approve it/.test(await sheet(page)) && !posts(t, '/proposing').length, 'giving one is confirmed'); await inSheet(page, 'Allow'); await says(page, /May propose in personal/);
  await act(page, 'Withdraw: propose in project:demo'); check(/already waits for you stays waiting/.test(await sheet(page)), 'withdrawing says what happens to what waits'); await inSheet(page, 'Withdraw'); await page.waitForFunction(() => !/May propose in project:demo/.test(document.querySelector('.doc').innerText));
  check((await agent(page, EDITOR)).propose_scopes.join() === 'personal' && JSON.stringify(posts(t, '/proposing')) === JSON.stringify([{ scope: 'personal', allowed: true }, { scope: 'project:demo', allowed: false }]), 'both are done as said');
  await act(page, 'Let it ask'); await inSheet(page, 'Allow'); await says(page, /May ask you for access/); check((await agent(page, EDITOR)).may_request_access, 'it may ask');
  await act(page, 'Withdraw: ask for access'); await inSheet(page, 'Withdraw'); await says(page, /May not ask for access/); check(!(await agent(page, EDITOR)).may_request_access, 'and no longer');
  const lost = await hold(page, 'POST', /\/requesting$/, { times: 1 }); await act(page, 'Let it ask'); await inSheet(page, 'Allow'); await (await lost.next()).send(504, 'outcome_unknown'); await said(page, /can’t tell if it was changed/); check(lost.count() === 1, 'a lost answer is said and not sent again'); await inSheet(page, 'Reload'); await says(page, /May ask you for access/);
  await clean(t, 'permissions', /status of 504/); await t.end();
});

await section('turning an agent off', async () => {
  const t = await start(EMBER); const { page } = t; await act(page, 'Turn off Ember'); const s = await sheet(page);
  check(/for good\?/.test(s) && /can’t be undone/.test(s) && /5 approvals/.test(s) && /ends new access\. What an agent has already received stays with it/.test(s), 'it says that this is final and what stays', s);
  await inSheet(page, 'Keep it on'); check((await agent(page, EMBER)).status === 'active', 'nothing happens without an answer');
  await at(page, TERMINAL); await says(page, /^terminal/); const sent = await hold(page, 'POST', /\/disable$/); await act(page, 'Turn off terminal'); await inSheet(page, 'Turn off for good'); const answer = await sent.next();
  await page.evaluate(() => history.back()); await says(page, /^Ember/); await answer.send();
  check(/^Ember/.test(await doc(page)) && !(await page.locator('#sheet[open]').count()), 'a late answer does not touch the agent that is open');
  await at(page, TERMINAL); await says(page, /turned off for good/); const seen = await doc(page);
  check(/What it received before stays with it/.test(seen) && !/May propose/.test(seen) && !(await page.locator('.doc').getByRole('button', { name: /Turn off|Let it/ }).count()), 'afterwards there is nothing left to give', seen);
  check((await api(page, 'GET', '/proposals?state=pending')).items.some((p) => p.agent_name === 'terminal'), 'its proposals still wait'); await clean(t, 'turning off'); await t.end();
});

await section('what gives access', async () => {
  const t = await start(EMBER); const { page } = t; const yes = page.locator('[data-access=yes]'); const no = page.locator('[data-access=no]');
  check(await yes.count() === 1 && /“Storage plan”, version 1[\s\S]*Can see title and text/.test(await yes.innerText()), 'what it really sees comes first');
  check(!/“Storage plan”, version 1\s*Can’t see it/.test(await doc(page)), 'an ended approval for the same version does not contradict it');
  check(await no.count() === 1 && /“Launch date”[\s\S]*Can’t see it\. You approved this before the upgrade/.test(await no.innerText()) && /Ended/.test(await no.innerText()), 'an approval from before the upgrade is not called active', await no.innerText());
  await page.locator('.doc summary').click(); check(/“\u559d\u8336”/.test(await doc(page)) && /Expired/.test(await doc(page)), 'what is over is kept apart'); // “Drinking tea”
  await no.getByRole('button', { name: 'Approve again' }).click(); await said(page, /“Launch date”, version 1/); check(await page.locator('#sheet').getByLabel('Share with').inputValue() === EMBER, 'approving again starts the usual steps'); await inSheet(page, 'Next: preview'); await said(page, /number 1/); await inSheet(page, 'Approve'); await said(page, /number 2/); await inSheet(page, 'Approve'); await page.waitForFunction(() => document.querySelectorAll('[data-access=yes]').length === 2);
  check(true, 'and both new approvals are asked for, although the old ones still exist');
  await yes.first().getByRole('button', { name: 'Stop sharing' }).click(); check(/ends new access\. What an agent has already received stays with it/.test(await sheet(page)), 'stopping says what it can’t undo'); await inSheet(page, 'Stop sharing'); await says(page, /stays with it/, '.toast'); check(true, 'before and after');
  await clean(t, 'access'); await t.end();
  for (const [ended, needed, words] of [['recipient_changed', ['approve_again'], /declared another recipient for Ember\. Declaring the first one again doesn’t bring it back/], [null, ['declare_recipient', 'approve_again'], /Nobody is declared as the recipient behind Ember/], [null, ['disclose'], /On its own this gives Ember nothing\. You still need to approve sending it/], [null, ['read'], /On its own this gives Ember nothing\. You still need to approve that Ember reads it/], [null, [], /can’t use this/]]) {
    const u = await start(); await change(u.page, '**/api/v1/grants?*', (j) => j.items.forEach((g) => { if (g.effective_state === 'active') Object.assign(g, { gives_access: false, still_needed: needed, ended_by: ended }); }));
    await at(u.page, EMBER); await says(u.page, words); check(!(await u.page.locator('[data-access=yes]').count()) && !(await u.page.locator('.doc .badge', { hasText: /^Active$/ }).count()), `${ended || needed.join(' and ') || 'nothing to be done'}: said, and nothing is called active`); await u.end();
  }
});

await section('approvals that no longer count', async () => {
  const t = await start(); const { page } = t; await tab(page, 'Sharing'); const badges = await page.locator('.row .badge').allInnerTexts();
  check(badges.filter((b) => b === 'Ended').length === 3 && badges.filter((b) => b === 'Active').length === 2, 'the list keeps them apart from those that give access', badges.join());
  await page.getByRole('button', { name: 'Filters', exact: true }).click(); await page.locator('.opt', { hasText: /^Active$/ }).click(); await page.waitForFunction(() => document.querySelectorAll('.row').length === 2 && document.querySelector('.chip'));
  await page.locator('.opt', { hasText: 'gives no access' }).click(); await page.waitForFunction(() => [...document.querySelectorAll('.row .badge')].every((b) => b.textContent === 'Ended')); check(await page.locator('.row').count() === 3, 'and so does the filter');
  await page.locator('.row').first().click(); await says(page, /before the upgrade, so it doesn’t count any more/); check(/^Approval for Ember to/.test(await doc(page)) && !/Ember can/.test(await page.locator('#rows').innerText()), 'none of them says that the agent can do something'); check(await page.locator('.detail').getByRole('button', { name: 'Approve again' }).count() === 1, 'one can be given again');
  await act(page, 'Stop sharing'); check(/gives no access right now/.test(await sheet(page)), 'or removed'); await inSheet(page, 'Stop sharing'); await says(page, /You stopped this[\s\S]*What the agent had already received stays with it/);
  await at(page, id('mem', 3)); await says(page, /^Launch date/); check(/Can’t see it\. You approved this before the upgrade/.test(await doc(page)) && !/Can see title/.test(await doc(page)), 'the memory says so too', await doc(page));
  await clean(t, 'ended'); await t.end();
});

await section('requests that can only be denied', async () => {
  for (const [why, words] of [['upgrade', /before the upgrade, so you can’t approve it/], ['recipient_changed', /declared another recipient for Ember after it asked/], ['recipient_not_declared', /Nobody is declared as the recipient behind Ember/]]) {
    const t = await start(); const { page } = t; const all = (await api(page, 'GET', '/grant-requests')).items; const old = all.find((r) => r.cannot_approve).access_request_id;
    await change(page, '**/api/v1/grant-requests/acc_*', (j) => { if (j.cannot_approve) j.cannot_approve = why; }); await at(page, old); await says(page, words); const seen = await doc(page);
    check(!/until you approve/.test(seen) && /has to ask again/.test(seen) && !(await page.locator('.detail').getByRole('button', { name: 'Review and approve' }).count()), `${why}: the page says why, and that the agent has to ask again`, seen);
    if (why === 'upgrade') { await act(page, 'Deny'); await inSheet(page, 'Deny'); await says(page, /Denied/, '.toast'); check((await api(page, 'GET', '/grant-requests')).items.length === all.length - 1, 'denying works'); }
    await clean(t, why); await t.end();
  }
  const t = await start(); const { page } = t; const first = (await api(page, 'GET', '/grant-requests')).items[0].access_request_id; await at(page, first); await says(page, /Waiting for you/); await act(page, 'Review and approve'); await page.waitForSelector('#sheet.official[open]');
  const no = await hold(page, 'POST', /\/approve$/, { ask: false }); await inSheet(page, 'Approve'); await (await no.next()).send(409, 'request_outdated'); await said(page, /has to ask again, so you can only deny it/); check(no.count() === 1, 'one that ends while it is open is explained'); await clean(t, 'outdated', /status of 409/); await t.end();
});

await section('an approval answered late', async () => {
  const t = await start(id('mem', 5)); const { page } = t; await act(page, 'Share'); await said(page, /Share with/); await inSheet(page, 'Next: preview'); await said(page, /number 1/); const sent = await hold(page, 'POST', /\/grants$/); await inSheet(page, 'Approve'); const answer = await sent.next();
  await page.locator('#sheet').evaluate(() => { history.back(); }); await page.waitForSelector('#sheet:not([open])', { state: 'attached' }); await answer.send(); await says(page, /^Approved\. An agent can only use a memory once both/, '.toast');
  check(!(await page.locator('#sheet[open]').count()), 'the next step does not open over another page'); await clean(t, 'late approval'); await t.end();
});

await section('the activity names the proposal', async () => {
  const t = await start(); const { page } = t; await api(page, 'POST', `/proposals/${id('prp', 1)}/reject`, {}); await tab(page, 'Activity'); await page.waitForSelector('.row >> text=“Backup time”');
  const row = page.locator('.row', { hasText: 'You rejected a proposal' }).first(); check(/Rejected by you\. “Backup time”, proposed by editor/.test(await row.innerText()), 'in the list', await row.innerText());
  await row.click(); await says(page, /“Backup time”, proposed by editor/); await page.locator('.doc').getByText('Open the proposal').click(); await says(page, /You rejected this/); check(page.url().endsWith(id('prp', 1)), 'and in the entry, with a way to open it');
  await tab(page, 'Activity'); check(!/proposal\.|agent\.set|_by_owner|waits_for/.test(await page.locator('#rows').innerText()), 'new entries read as sentences too');
  await api(page, 'POST', `/agents/${EDITOR}/requesting`, { allowed: true }); await page.getByRole('button', { name: 'Reload' }).click(); const set = page.locator('.row', { hasText: 'You changed whether an agent may ask for access' }); await set.first().waitFor(); await set.first().click(); await says(page, /Agent\s+editor/); check(!/Shared with/.test(await doc(page)), 'an entry about an agent does not say that something was shared');
  await clean(t, 'activity'); await t.end();
});

await section('an answer from before the upgrade', async () => {
  const f = await fixture(); const t = await open(browser, f.url); const { page } = t; await page.waitForSelector('.row'); await page.locator('.side a', { hasText: 'Chat' }).click(); await page.locator('.conv-item', { hasText: 'When do we launch?' }).locator('a').click(); await page.waitForSelector('[data-reason=made_before_upgrade]'); const card = page.locator('[data-reason=made_before_upgrade]');
  check((await card.innerText()).includes('This answer was made before the upgrade and cannot be checked any more. Approve the memories again and ask again.'), 'the text of the contract is used', await card.innerText());
  check(!/withdrawn|no longer shared|erased|reappear|right now|back/i.test(await card.innerText()) && !(await card.getByRole('button').count()), 'it reads neither as withdrawn nor as if it might come back'); await t.shot('chat-before-upgrade-1440x900');
  await clean(t, 'upgrade'); await t.context.close(); await f.stop();
});

for (const [size, dark] of [[[1440, 900], false], [[1440, 900], true], [[390, 844], false], [[390, 844], true], [[320, 568], false]]) {
  await section(`size ${size.join('x')}${dark ? ' dark' : ''}`, async () => {
    const t = await start(null, { size, dark }); const { page } = t; const name = `${size.join('x')}${dark ? '-dark' : ''}`;
    const fits = async (what) => { await settled(page); const bad = await layoutFaults(page); check(!bad.length, `${name} ${what} fits`, bad.join(' | ')); await t.shot(`agent-${what.replaceAll(' ', '-')}-${name}`); };
    await tab(page, 'Agents'); await fits('list'); await at(page, EMBER); await says(page, /^Ember/); await fits('access'); await page.locator('.doc summary').click(); await fits('access with past');
    await at(page, OLD); await says(page, /^agent-a/); await fits('undeclared'); await at(page, TERMINAL); await says(page, /^terminal/); await fits('permissions');
    await act(page, 'Let it propose in another category'); await fits('category'); await inSheet(page, 'Cancel'); await act(page, 'Turn off terminal'); await fits('turn off'); await inSheet(page, 'Turn off for good'); await says(page, /turned off for good/); await fits('off');
    const old = (await api(page, 'GET', '/grant-requests')).items.find((r) => r.cannot_approve); await at(page, old.access_request_id); await says(page, /before the upgrade/); await fits('old request');
    const ended = (await api(page, 'GET', '/grants')).items.find((g) => g.ended_by); await at(page, ended.grant_id); await says(page, /before the upgrade/); await fits('ended approval');
    await at(page, id('mem', 3)); await says(page, /Can’t see it/); await fits('memory'); await at(page, id('mem', 8)); await says(page, /Came from/); await fits('origin');
    await clean(t, name); await t.end();
  });
}

await browser.close(); finish();
