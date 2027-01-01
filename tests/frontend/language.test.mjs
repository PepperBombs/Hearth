// The interface is English everywhere, whatever language the browser and the data use; Chinese data,
// search and typing keep working. Chinese in the fixture's data is replaced before the walk, so
// any Chinese still found comes from the interface itself.
import { readdirSync, readFileSync } from 'node:fs';
import { CODE, check, finish, fixture, launch, open, section, web } from './lib.mjs';

const browser = await launch();
const wait = (page, ms = 300) => page.waitForTimeout(ms);
const CJK = /[\u2e80-\u9fff\uac00-\ud7af\uf900-\ufaff\ufe30-\ufe4f\uff00-\uffef]/;
const button = (page, name) => page.getByRole('button', { name, exact: true }).first().click();

// Every text and accessible name on the page, shown or not.
const chinese = (page) => page.evaluate((source) => {
  const cjk = new RegExp(source); const found = [];
  const walk = document.createTreeWalker(document.documentElement, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) if (cjk.test(walk.currentNode.data)) found.push(walk.currentNode.data.trim());
  for (const e of document.querySelectorAll('*')) {
    for (const { name, value } of e.attributes) if (/^(aria-|title$|placeholder$|alt$|label$|content$)/.test(name) && cjk.test(value)) found.push(`${name}=${value}`);
    if ('value' in e && typeof e.value === 'string' && cjk.test(e.value)) found.push(`value=${e.value}`);
  }
  if (document.documentElement.lang !== 'en') found.push(`lang=${document.documentElement.lang}`);
  return found;
}, CJK.source);

const checker = (page) => async (what) => { const found = await chinese(page); check(!found.length, `${what} is English`, found.join(' | ')); };
const englishData = (page) => page.route('**/api/v1/**', async (route) => {
  if (route.request().url().endsWith('/messages')) { await route.continue(); return; }
  const res = await route.fetch();
  await route.fulfill({ response: res, body: (await res.text()).replace(new RegExp(CJK, 'g'), 'x') });
});

await section('source files', async () => {
  for (const file of ['index.html', ...readdirSync(`${web}/assets/js`).map((f) => `assets/js/${f}`)]) {
    const lines = readFileSync(`${web}/${file}`, 'utf8').split('\n').flatMap((l, i) => (CJK.test(l) ? [`${i + 1}: ${l.trim().slice(0, 80)}`] : []));
    check(!lines.length, `${file} has no Chinese`, lines.join('\n'));
  }
});

await section('every screen', async () => {
  const f = await fixture(); const t = await open(browser, f.url, { login: false }); const { page } = t;
  const english = checker(page);
  await englishData(page);
  await page.waitForSelector('#login-code'); await english('signing in');
  await page.fill('#login-code', 'WRONG'); await page.keyboard.press('Enter'); await wait(page); await english('a wrong code');
  await page.fill('#login-code', CODE); await page.keyboard.press('Enter'); await page.waitForSelector('.row');
  await english('My Data with nothing open');
  for (const tab of ['Memories', 'Proposals', 'Requests', 'Sharing', 'Agents', 'Activity']) {
    await page.locator('.tab', { hasText: tab }).click(); await wait(page, 400); await english(`${tab} list`);
    const rows = Math.min(8, await page.locator('.row').count());
    for (let n = 0; n < rows; n++) { await page.locator('.row').nth(n).click(); await page.waitForSelector('.doc'); await wait(page, 200); await english(`${tab} item ${n + 1}`); }
    if (!['Requests', 'Agents'].includes(tab)) { await button(page, 'Filters'); await english(`${tab} filters`); await button(page, 'Filters'); }
  }
  await t.context.close(); await f.stop();
});

await section('dialogs and chat', async () => {
  const f = await fixture(); const t = await open(browser, f.url); const { page } = t;
  await englishData(page);
  await page.reload(); await page.waitForSelector('.row');
  const english = checker(page);
  const inSheet = async (name) => { await page.locator('#sheet').getByRole('button', { name, exact: true }).click(); await wait(page, 500); };
  const act = async (name) => { await page.locator('.detail').getByRole('button', { name, exact: true }).first().click(); await wait(page, 400); };
  await button(page, 'Add a memory'); await english('adding'); await inSheet('Save'); await english('adding with nothing entered'); await inSheet('Cancel');
  await page.locator('.row', { hasText: 'Library books' }).click(); await page.waitForSelector('.doc'); await wait(page);
  await act('Edit'); await english('editing'); await act('Cancel');
  await act('Confirm'); await english('confirming'); await inSheet('Confirm'); await english('confirmed');
  await act('Not right? Mark as wrong'); await english('marking as wrong'); await inSheet('Cancel');
  await act('Delete'); await english('deleting'); await inSheet('Keep it');
  await act('Share'); await english('the share form'); await inSheet('Next: preview'); await english('the first approval');
  await inSheet('Approve'); await english('the second approval'); await inSheet('Don’t approve'); await english('one of two');
  await inSheet('Leave it for now'); await english('a half shared memory');
  await act('Stop sharing'); await english('stopping'); await inSheet('Stop sharing'); await english('stopped');
  await page.evaluate(() => { location.hash = '#/data/prp_' + '2'.padStart(32, '0'); }); await page.waitForFunction(() => /wants to add a memory/.test(document.querySelector('.doc')?.innerText || ''));
  await act('Reject'); await english('rejecting'); await inSheet('Keep it waiting'); await act('Approve'); await inSheet('Approve'); await english('approving a proposal without a choice'); await inSheet('Not now');
  await act('Correct first'); await english('correcting a proposal'); await page.locator('.doc').getByLabel('Text', { exact: true }).fill('Mine'); await act('Next: check and approve'); await english('approving with changes');
  await page.locator('#sheet').getByRole('radio', { name: /^A new memory/ }).check(); await inSheet('Approve'); await english('an approved proposal'); await inSheet('Done');
  await page.evaluate(() => { location.hash = '#/data/agt_' + '3'.padStart(32, '0'); }); await page.waitForFunction(() => /^editor/.test(document.querySelector('.doc')?.innerText || ''));
  await act('Let it propose in another category'); await english('a new category'); await inSheet('Cancel'); await act('Let it ask'); await english('letting an agent ask'); await inSheet('Cancel'); await act('Turn off editor'); await english('turning an agent off'); await inSheet('Keep it on');
  await button(page, 'Settings'); await english('settings'); await inSheet('Close');
  await page.locator('.side a', { hasText: 'Spaces' }).click(); await wait(page); await english('Spaces');
  await page.locator('.side a', { hasText: 'Chat' }).click(); await wait(page, 500); await english('a chat');
  for (const text of ['one', 'two /denied', 'three /error', 'four /withheld']) {
    await page.fill('#chat-input', text); await page.keyboard.press('Enter'); await wait(page, 500); await english(`waiting for “${text}”`);
    await page.waitForFunction(() => !document.querySelector('.chat-progress')); await wait(page, 300); await english(`after “${text}”`);
  }
  await button(page, 'New chat'); await english('a new chat');
  const said = await page.evaluate(async () => {
    const { ApiError, errorText } = await import('/assets/js/api.js'); const w = await import('/assets/js/words.js');
    return { known: errorText(new ApiError('timeout')), odd: errorText(new ApiError('odd_code')), status: w.statusBadge('odd_status').textContent, kind: w.kindName('odd_kind'), action: w.auditTitle({ actor_kind: 'agent', actor_name: 'x', action: 'odd.act', result: 'denied' }), reason: w.reasonName('odd_reason'), fields: w.fieldNames(['title', 'odd_Field']) };
  });
  check(/odd_code/.test(said.odd) && said.status === 'odd_status' && said.kind === 'odd_kind' && /odd\.act/.test(said.action) && said.reason === 'odd_reason' && said.fields === 'title and odd_Field', 'unknown codes are shown as they are', JSON.stringify(said));
  await t.context.close(); await f.stop();
});

await section('Chinese data stays as it is', async () => {
  const f = await fixture(); const t = await open(browser, f.url); const { page } = t;
  await page.waitForSelector('.row'); await page.fill('#q', '\u8336'); await wait(page, 600); // tea
  await page.locator('.row').first().click(); await page.waitForSelector('.doc'); await wait(page);
  const text = await page.locator('.doc').innerText();
  // “Drinking tea” and “Only Oolong tea in the afternoon, no sugar.”
  check(text.startsWith('\u559d\u8336') && text.includes('\u4e0b\u5348\u53ea\u559d Oolong \u4e4c\u9f99\u8336\uff0c\u4e0d\u52a0\u7cd6\u3002'), 'a Chinese memory is shown as stored', text.slice(0, 120));
  // “Mixed” and “text”, then “and some very (ten times) long Chinese.”, and “Is the storage plan settled?”
  const wide = '\u6df7\u5408 mixed \u6587\u5b57 with a_very_long_unbroken_identifier_that_must_not_push_the_page_sideways_0123456789 \u548c\u5f88\u957f\u5f88\u957f\u5f88\u957f\u5f88\u957f\u5f88\u957f\u5f88\u957f\u5f88\u957f\u5f88\u957f\u5f88\u957f\u5f88\u957f\u7684\u4e2d\u6587\u3002';
  const asked = `${wide} \u50a8\u5b58\u65b9\u6848\u5b9a\u4e86\u5417\uff1f`;
  await page.locator('.side a', { hasText: 'Chat' }).click(); await page.waitForSelector('#chat-input'); await wait(page, 500);
  await page.fill('#chat-input', asked); await page.keyboard.press('Enter'); await wait(page, 500);
  await page.setViewportSize({ width: 320, height: 568 }); await wait(page, 300);
  check((await page.locator('#log').innerText()).includes(asked), 'a Chinese question is sent and shown as typed');
  const sent = t.calls.find((c) => c.path.endsWith('/messages'));
  check(JSON.parse(sent.body).text === asked, 'and reaches Ember unchanged');
  check(await page.evaluate(() => [...document.querySelectorAll('.me .b')].every((e) => e.getBoundingClientRect().right <= innerWidth && e.scrollWidth <= e.clientWidth + 1)), 'mixed text wraps on the smallest phone'); await t.shot('chat-mixed-320x568');
  const fonts = await page.evaluate(() => getComputedStyle(document.body).fontFamily);
  check(/Noto Sans SC/.test(fonts) && /PingFang SC/.test(fonts), 'Chinese fallback fonts are named', fonts);
  await t.context.close(); await f.stop();
});

await section('input methods', async () => {
  const f = await fixture(); const t = await open(browser, f.url); const { page } = t; const cdp = await t.context.newCDPSession(page);
  const compose = (text) => cdp.send('Input.imeSetComposition', { text, selectionStart: text.length, selectionEnd: text.length });
  const sends = () => t.calls.filter((c) => c.path.endsWith('/messages')).length;
  await page.waitForSelector('.row'); await page.focus('#q'); await compose('lu ying'); // the letters typed for “camping”
  await page.keyboard.press('Escape'); await cdp.send('Input.insertText', { text: '\u9732\u8425' }); await wait(page, 600);
  check(await page.inputValue('#q') === '\u9732\u8425' && await page.locator('.row').count() === 1, 'an input method can fill the search field', await page.inputValue('#q'));
  await page.locator('.side a', { hasText: 'Chat' }).click(); await page.waitForSelector('#chat-input'); await wait(page, 500); await page.focus('#chat-input');
  await page.evaluate(() => { window.keys = []; document.querySelector('#chat-input').addEventListener('keydown', (e) => window.keys.push([e.key, e.isComposing]), true); });
  await compose('ni hao'); await page.keyboard.press('Enter'); await wait(page, 400);
  const keys = await page.evaluate(() => window.keys);
  check(keys.some(([k, c]) => k === 'Enter' && c), 'the browser reports Enter as part of the composition', JSON.stringify(keys));
  check(sends() === 0, 'Enter while composing does not send');
  // Safari ends the composition first and marks the key with 229 only.
  const hello = '\u4f60\u597d'; // “Hello”
  await page.fill('#chat-input', hello); await page.evaluate(() => document.querySelector('#chat-input').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', keyCode: 229, bubbles: true, cancelable: true }))); await wait(page, 300);
  check(sends() === 0, 'nor does the key 229 that Safari reports');
  await page.keyboard.press('Enter'); await wait(page, 400);
  check(sends() === 1 && JSON.parse(t.calls.find((c) => c.path.endsWith('/messages')).body).text === hello, 'the next Enter sends');
  await t.context.close(); await f.stop();
});

await section('dates and time zones', async () => {
  const f = await fixture(); const t = await open(browser, f.url); const { page } = t; await page.waitForSelector('.row');
  const said = await page.evaluate(async () => {
    const d = await import('/assets/js/dom.js'); const at = (days) => { const x = new Date(); x.setDate(x.getDate() + days); x.setHours(18, 14, 0, 0); return x.toISOString(); };
    const plain = (s) => s.replace(/\u00a0/g, ' ');
    return [d.full(at(0)), d.when(at(-1)), d.when(at(1)), d.full('2025-03-04T02:30:00Z'), d.when('2025-03-04T02:30:00Z'), d.brief('2025-03-04T02:30:00Z'), d.count(1, 'memory', 'memories'), d.count(0, 'memory', 'memories'), d.count(1200, 'request')].map(plain);
  });
  const want = ['Today at 6:14 PM', 'yesterday at 6:14 PM', 'tomorrow at 6:14 PM', 'Mar 3, 2025 at 9:30 PM', 'on Mar 3, 2025 at 9:30 PM', 'Mar 3, 2025', '1 memory', '0 memories', '1,200 requests'];
  check(JSON.stringify(said) === JSON.stringify(want), 'dates, times and counts are natural English in the owner’s time zone', JSON.stringify(said));
  await t.context.close(); await f.stop();
});

await browser.close(); finish();
