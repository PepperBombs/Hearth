// Login, my data, sharing, grants, requests and access records.
import { CODE, check, finish, fixture, launch, open, section } from './lib.mjs';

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
  check(/刷新页面不用重新登录/.test(text) && /新.*标签页.*新的登录码/.test(text), 'the login page explains reloads and new tabs');
  check(await page.locator('#fixture').isVisible(), 'the fake-data mark shows before signing in');
  await page.fill('#login-code', 'WRONG-CODE'); await page.keyboard.press('Enter'); await wait(page);
  check(/登录码不对/.test(await page.locator('#login-error').innerText()), 'a wrong code is explained');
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
  check(/已经失效/.test(await page.locator('.login-card').innerText()), 'a stale token leads back to the login page');
  check(await page.evaluate(() => sessionStorage.length) === 0, 'and is cleared');
  await wait(page, 500);
  check(t.calls.length - before === 1, 'without a retry', `${t.calls.length - before} calls`);
  await t.context.close();
});

await section('session expires while open', async () => {
  const f = await fixture('--session-seconds', '3');
  const t = await open(browser, f.url);
  await t.page.waitForSelector('.row'); await openRow(t.page, '喝茶'); await wait(t.page, 3000);
  const n = t.calls.length;
  await t.page.getByRole('button', { name: '重新读取' }).click();
  await t.page.waitForSelector('#login-code'); await wait(t.page, 500);
  check(!(await t.page.locator('body').innerText()).includes('乌龙茶'), 'memory content leaves the screen');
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
  await page.fill('#q', '露营 湖边'); await wait(page, 600);
  check(await page.locator('.row').count() === 1 && await page.locator('.row mark').count() > 0, 'search finds and marks');
  await page.fill('#q', '没有这个词'); await wait(page, 600);
  check(/没有符合的内容/.test(await page.locator('#rows').innerText()), 'an empty result is explained');
  await page.getByRole('button', { name: '清空搜索和筛选' }).click(); await wait(page);
  await page.getByRole('button', { name: '筛选', exact: true }).click();
  await page.locator('.opt', { hasText: '你说有误' }).click(); await wait(page);
  check(await page.locator('.row').count() === 1, 'the status filter works');
  await page.locator('.chip').click(); await wait(page);
  await page.getByLabel('分类').selectOption('personal'); await wait(page);
  check(await page.locator('.row').count() === 2, 'the scope filter works');
  await page.getByLabel('类型').selectOption('fact'); await wait(page);
  check(await page.locator('.row').count() === 1, 'filters combine');
  await clean(t, 'list'); await t.shot('filters-desktop'); await t.context.close();
});

await section('keyboard', async () => {
  const t = await open(browser, main.url); const { page } = t;
  await page.waitForSelector('.row'); await page.focus('#q');
  await page.keyboard.press('ArrowDown'); await page.keyboard.press('ArrowDown'); await page.waitForSelector('.doc'); await wait(page);
  check(await page.evaluate(() => document.activeElement.getAttribute('aria-current')) === 'true', 'arrows move and select in the list');
  await page.locator('.detail').getByRole('button', { name: '删除', exact: true }).focus(); await page.keyboard.press('Enter'); await page.waitForSelector('#sheet[open]');
  await page.keyboard.press('Escape'); await wait(page);
  check(!(await page.locator('#sheet[open]').count()), 'Escape closes a dialog');
  check(await page.evaluate(() => document.activeElement.textContent) === '删除', 'and focus returns to the opener');
  await clean(t, 'keyboard'); await t.context.close();
});

await section('create, edit, confirm, dispute, delete', async () => {
  const t = await open(browser, main.url); const { page } = t;
  await page.waitForSelector('.row');
  await page.getByRole('button', { name: '新建一条记忆' }).click();
  await inSheet(page, '保存');
  check(/不能空着/.test(await sheet(page)), 'an empty memory is refused');
  const evil = '<img src=x onerror="window.pwned=1"><script>window.pwned=1</script>';
  await page.locator('#sheet').getByLabel('标题').fill(evil);
  await page.locator('#sheet').getByLabel('正文').fill(`正文 ${evil}`);
  await page.locator('#sheet').getByLabel(/^分类/).fill('personal');
  await inSheet(page, '保存'); await page.waitForSelector('.doc'); await wait(page);
  check((await doc(page)).includes(evil) && !(await page.evaluate(() => window.pwned)) && !(await page.locator('.doc img, .row img').count()), 'markup is shown as text');
  await act(page, '改一下');
  await page.locator('.doc').getByLabel('正文').fill('改过的正文');
  await page.locator('.side a', { hasText: 'Spaces' }).click();
  check(/还没有保存/.test(await sheet(page)), 'leaving with unsaved text asks first');
  await inSheet(page, '继续改');
  await page.goBack().catch(() => {}); await wait(page);
  check(/还没有保存/.test(await sheet(page)) && await page.locator('.doc').getByLabel('正文').inputValue() === '改过的正文', 'so does the back button');
  await inSheet(page, '继续改');
  await page.getByRole('button', { name: '存成第 2 版' }).click(); await wait(page, 500);
  check(/第 2 版/.test(await doc(page)) && await page.locator('.ver del').count() > 0, 'the edit adds a version and shows what changed');
  const patch = t.calls.find((c) => c.method === 'PATCH');
  check(patch.body === JSON.stringify({ expected_version: 1, body: '改过的正文' }), 'only the changed field is sent', patch.body);
  await page.getByRole('button', { name: '打开第 1 版' }).click(); await wait(page, 400);
  check(/你在看旧的第 1 版/.test(await doc(page)), 'an old version can be opened');
  await page.getByRole('button', { name: '看最新的' }).click(); await wait(page, 400);
  await page.locator('.doc').getByRole('button', { name: /标为有误/ }).click(); await inSheet(page, '标为有误'); await wait(page, 400);
  check(/你说有误/.test(await doc(page)), 'disputing works');
  await act(page, '确认'); await inSheet(page, '确认'); await wait(page, 400);
  check(/你确认过/.test(await doc(page)), 'confirming works');
  await act(page, '删除'); await wait(page, 400);
  check(/找不回来/.test(await sheet(page)), 'deleting warns that it is final');
  await inSheet(page, '永久删除'); await wait(page, 400);
  check(!(await page.locator('#rows').innerText()).includes('onerror'), 'the memory is gone');
  await openRow(page, '存储方案'); await act(page, '删除'); await wait(page, 400);
  check(/会一起停用的授权（2 项）/.test(await sheet(page)), 'deleting lists the affected grants');
  await t.shot('delete-desktop'); await inSheet(page, '留着');
  await clean(t, 'editing'); await t.context.close();
});

const api = (page, method, path, body) => page.evaluate(async ([m, p, b]) => {
  const r = await fetch('/api/v1' + p, { method: m, headers: { 'X-Hearth-CSRF': sessionStorage.getItem('hearth-csrf'), 'Content-Type': 'application/json' }, body: b && JSON.stringify(b) });
  return r.json().catch(() => null);
}, [method, path, body]);
const idOf = async (page, title) => (await api(page, 'GET', `/memories?q=${encodeURIComponent(title)}`)).items[0].memory_id;

await section('version conflict', async () => {
  const f = await fixture(); const t = await open(browser, f.url); const { page } = t;
  await page.waitForSelector('.row'); const id = await idOf(page, '借书');
  await openRow(page, '借书'); await act(page, '改一下'); await page.locator('.doc').getByLabel('正文').fill('我的写法');
  await api(page, 'PATCH', `/memories/${id}`, { expected_version: 1, body: '别处的写法', title: '借书（改）' });
  await page.getByRole('button', { name: '存成第 2 版' }).click(); await wait(page, 500);
  check(/刚刚有了第 2 版/.test(await doc(page)) && /别处的写法/.test(await doc(page)), 'the newer version is shown next to mine');
  check(await page.locator('.doc').getByLabel('正文').inputValue() === '我的写法' && await page.locator('.doc').getByLabel('标题').inputValue() === '借书（改）', 'my text stays and untouched fields follow the newer version');
  await t.shot('conflict-desktop');
  check((await api(page, 'GET', `/memories/${id}`)).version === 2, 'nothing is overwritten by itself');
  await page.getByRole('button', { name: '存成第 3 版' }).click(); await wait(page, 500);
  const now = await api(page, 'GET', `/memories/${id}`);
  check(now.version === 3 && now.body === '我的写法' && now.title === '借书（改）', 'saving again is my decision');
  t.problems.splice(0, t.problems.length, ...t.problems.filter((p) => !/409/.test(p)));
  await clean(t, 'conflict'); await t.context.close(); await f.stop();
});

await section('unknown outcome', async () => {
  const f = await fixture(); const t = await open(browser, f.url); const { page } = t;
  await page.waitForSelector('.row'); await openRow(page, '上线时间');
  let hits = 0;
  await page.route('**/confirm', (r) => { hits++; r.fulfill({ status: 504, contentType: 'application/json', body: '{"error":{"code":"outcome_unknown","message":"x"}}' }); });
  await act(page, '确认'); await inSheet(page, '确认'); await wait(page, 1500);
  check(hits === 1 && /不知道确认有没有成功/.test(await sheet(page)), 'an unknown outcome is said and not retried');
  await inSheet(page, '重新读取'); await wait(page);
  await page.route('**/api/v1/memories/*', (r) => (r.request().method() === 'PATCH' ? (hits++, r.abort()) : r.continue()));
  await act(page, '改一下'); await page.locator('.doc').getByLabel('正文').fill('新写法'); await page.getByRole('button', { name: '存成第 2 版' }).click(); await wait(page, 1000);
  check(hits === 2 && /刚才那次没有存上/.test(await doc(page)) && await page.locator('.doc').getByLabel('正文').inputValue() === '新写法', 'a lost connection while saving is re-read, my text stays');
  await t.context.close(); await f.stop();
});

await section('sharing with Ember', async () => {
  const f = await fixture(); const t = await open(browser, f.url); const { page } = t;
  await page.waitForSelector('.row'); const id = await idOf(page, '喝茶');
  await openRow(page, '喝茶'); await act(page, '分享'); await wait(page);
  check(!(await page.locator('#sheet input[type=text]').count()) && /ember chat/.test(await sheet(page)), 'the purpose for Ember is shown and cannot be edited');
  await inSheet(page, '下一步：看预览'); await page.waitForSelector('#sheet.official'); let s = await sheet(page);
  check(/第 1 项/.test(s) && /Ember/.test(s) && !/ember(?! chat)/.test(s) && /乌龙茶/.test(s) && /用途/.test(s) && /到 /.test(s), 'the first preview shows content, receiver, purpose and expiry');
  await t.shot('share-1-desktop');
  await inSheet(page, '批准这一项'); await page.waitForFunction(() => /第 2 项/.test(document.querySelector('#sheet').innerText)); s = await sheet(page);
  check(/fixture-model（Ember 背后的模型）/.test(s) && /乌龙茶/.test(s), 'the second preview names the model');
  const order = t.calls.filter((c) => c.method === 'POST' && c.path.includes('/grants')).map((c) => c.path.slice(8) + (c.body.includes('"disclose"') ? ':disclose' : ':read'));
  check(order.join() === 'grants/preview:read,grants:read,grants/preview:disclose', 'the second preview is made after the first approval', order.join());
  await inSheet(page, '不批准'); await wait(page); s = await sheet(page);
  check(/只批准了两项中的一项/.test(s) && /用不上/.test(s), 'approving only one is explained'); await t.shot('share-half-desktop');
  await inSheet(page, '先这样'); await wait(page, 400);
  check(/它自己现在用不上/.test(await doc(page)), 'the memory page keeps saying so');
  await page.getByRole('button', { name: '补上另一项' }).click(); await page.waitForSelector('#sheet.official');
  await api(page, 'PATCH', `/memories/${id}`, { expected_version: 1, body: '改喝红茶' });
  await inSheet(page, '批准这一项'); await wait(page, 500);
  check(/刚才没有批准/.test(await sheet(page)) && /不是最新内容/.test(await sheet(page)), 'a change after the preview needs a second look');
  await inSheet(page, '批准这一项'); await wait(page, 500);
  await page.getByRole('button', { name: '重新读取' }).click(); await wait(page, 500);
  check(/旧版本还在分享/.test(await doc(page)), 'grants on the older version are listed after an edit'); await t.shot('old-grants-desktop');
  await page.getByRole('button', { name: '改为分享新版本' }).click(); await wait(page);
  await inSheet(page, '下一步：看预览'); await page.waitForSelector('#sheet.official');
  check(/改喝红茶/.test(await sheet(page)), 'the new version is previewed');
  await inSheet(page, '批准这一项'); await page.waitForFunction(() => /第 2 项/.test(document.querySelector('#sheet').innerText)); await inSheet(page, '批准这一项'); await wait(page, 900);
  const g = (await api(page, 'GET', `/grants?memory_id=${id}&effective_state=active`)).items;
  check(g.length === 2 && g.every((x) => x.version === 2), 'only the new version stays shared', JSON.stringify(g.map((x) => [x.action, x.version])));
  check(!/旧版本还在分享/.test(await doc(page)) && /能看标题、正文、可信状态/.test(await doc(page)), 'and the page says so');
  t.problems.splice(0, t.problems.length, ...t.problems.filter((p) => !/409/.test(p)));
  await clean(t, 'sharing'); await t.context.close(); await f.stop();
});

await section('requests and grants', async () => {
  const f = await fixture(); const t = await open(browser, f.url); const { page } = t;
  await page.waitForSelector('.row'); await page.locator('.tab', { hasText: '待批准' }).click(); await wait(page, 400);
  check(await page.locator('.row').count() === 3, 'three requests wait');
  await page.locator('.row').nth(0).click(); await page.waitForSelector('.doc'); await wait(page);
  check(/不是最新内容/.test(await doc(page)) && /交接包括/.test(await doc(page)), 'a request for an old version says so and shows the content'); await t.shot('request-desktop');
  await act(page, '看预览并批准'); await page.waitForSelector('#sheet.official'); await inSheet(page, '批准这一项'); await wait(page, 600);
  check(/还差一项/.test(await sheet(page)), 'one approval is not enough and the page says why');
  await inSheet(page, '看另一项'); await page.waitForSelector('#sheet.official'); await inSheet(page, '批准这一项'); await wait(page, 700);
  check(await page.locator('.row').count() === 1, 'the matching request is used for the second approval');
  await page.locator('.row').first().click(); await page.waitForSelector('.doc'); await wait(page);
  check(/不能批准，只能拒绝/.test(await doc(page)) && !(await page.locator('.detail').getByRole('button', { name: '看预览并批准' }).count()), 'a request without a preview can only be denied');
  await act(page, '拒绝'); await inSheet(page, '拒绝'); await wait(page, 500);
  check(/没有等你决定的申请/.test(await page.locator('#rows').innerText()), 'denying clears it');
  await page.locator('.tab', { hasText: '授权' }).click(); await wait(page, 400);
  const states = await page.locator('.row .badge').allInnerTexts();
  check(['生效中', '已到期', '已撤销', '导入的，不生效'].every((s) => states.includes(s)), 'grants show their effective state', states.join());
  await page.locator('.row', { hasText: '生效中' }).first().click(); await page.waitForSelector('.doc'); await wait(page); await act(page, '撤销');
  check(/收不回来/.test(await sheet(page)), 'revoking says what it cannot undo'); await inSheet(page, '撤销'); await wait(page, 600);
  check(/已撤销/.test(await doc(page)), 'and works');
  await clean(t, 'requests'); await t.context.close(); await f.stop();
});

await section('a request to disclose to someone else', async () => {
  const f = await fixture(); const t = await open(browser, f.url); const { page } = t;
  await page.waitForSelector('.row');
  const change = (r) => { if (r.recipient?.startsWith('provider:')) { r.recipient = 'provider:other-cloud'; r.recipient_name = null; } return r; };
  await page.route('**/api/v1/grant-requests*', async (route) => { const res = await route.fetch(); const j = await res.json(); j.items.forEach(change); await route.fulfill({ response: res, json: j }); });
  await page.route('**/api/v1/grant-requests/acc_*', async (route) => { const res = await route.fetch(); const j = change(await res.json()); if (j.preview) { change(j.preview.proposal); j.preview.recipient_chain.forEach(change); } await route.fulfill({ response: res, json: j }); });
  await page.locator('.tab', { hasText: '待批准' }).click(); await wait(page, 400);
  await page.locator('.row', { hasText: 'other-cloud' }).click(); await page.waitForSelector('.doc'); await wait(page);
  await act(page, '看预览并批准'); await page.waitForSelector('#sheet.official'); const s = await sheet(page);
  check(!/背后的模型/.test(s) && /other-cloud（模型服务，不是 Ember 登记的模型）/.test(s) && /就不要批准/.test(s), 'an unregistered receiver is never called the model behind the agent', s);
  await t.context.close(); await f.stop();
});

await section('an extra receiver of a shared memory', async () => {
  const f = await fixture(); const t = await open(browser, f.url); const { page } = t;
  await page.waitForSelector('.row');
  await page.route('**/api/v1/grants?*', async (route) => { const res = await route.fetch(); const j = await res.json(); const g = j.items.find((x) => x.action === 'disclose'); if (g) j.items.push({ ...g, grant_id: 'grt_extra', recipient: 'provider:other-cloud', recipient_name: 'other-cloud' }); await route.fulfill({ response: res, json: j }); });
  await openRow(page, '存储方案');
  check(/还可以交给 other-cloud（模型服务，不是 Ember 登记的模型）/.test(await doc(page)), 'every active receiver is listed on the memory');
  await t.context.close(); await f.stop();
});

await section('access records', async () => {
  const f = await fixture(); const t = await open(browser, f.url); const { page } = t;
  await page.waitForSelector('.row'); await page.locator('.tab', { hasText: '访问记录' }).click(); await wait(page, 400);
  const text = await page.locator('#rows').innerText();
  check(!/memory\.|grant_|no_read/.test(text) && /读了一条记忆/.test(text) && /没有读取授权/.test(text), 'records read as sentences');
  await page.getByRole('button', { name: '筛选', exact: true }).click(); await page.locator('.opt', { hasText: '身份不明' }).click(); await wait(page, 400);
  await page.locator('.row').first().click(); await page.waitForSelector('.doc'); await wait(page);
  check(/冒用身份/.test(await doc(page)), 'a claimed identity is a warning'); await t.shot('audit-desktop');
  check(t.calls.some((c) => c.path.includes('actor=unknown')), 'filters are applied by the server');
  await clean(t, 'audit'); await t.context.close(); await f.stop();
});

await section('core down', async () => {
  const f = await fixture('--core', 'down'); const t = await open(browser, f.url); await wait(t.page, 700);
  check(/核心服务没有/.test(await t.page.locator('#rows').innerText()) && await t.page.getByRole('button', { name: '新建一条记忆' }).isDisabled(), 'a stopped core is explained and writing is off');
  await t.shot('core-down-desktop'); await t.context.close(); await f.stop();
});

const openAgain = async (page, size) => { if (size[0] < 760) { await page.getByRole('button', { name: '返回列表' }).click(); await wait(page); } await openRow(page, '借书'); };

await section('sizes: phones and desktop', async () => {
  for (const size of [[1440, 900], [390, 844], [360, 640], [320, 568]]) {
    const t = await open(browser, main.url, { size }); const { page } = t; const name = size.join('x');
    const fits = async (what) => {
      const bad = await page.evaluate(() => {
        const out = []; const root = document.querySelector('#sheet[open]') || document;
        for (const e of root.querySelectorAll('button, a, input, select, textarea, summary')) {
          const r = e.getBoundingClientRect(); if (!r.width || e.closest('[inert]') || getComputedStyle(e).visibility === 'hidden') continue;
          if (!e.closest('.tabs') && (r.right > innerWidth + 1 || r.left < -1)) out.push(`${e.textContent || e.id} is cut off`);
          if (innerWidth < 760 && r.height < 40 && !(e.type === 'checkbox') && !e.closest('.body')) out.push(`${e.textContent || e.getAttribute('aria-label')} is ${Math.round(r.height)}px high`);
        }
        // Text must stay inside its own section, and nothing may be drawn over the page header.
        for (const p of document.querySelectorAll('.doc p, .sheet p')) {
          const box = p.closest('section, .callout, .doc, .sheet').getBoundingClientRect(); const r = p.getBoundingClientRect();
          if (r.height && (r.top < box.top - 1 || r.bottom > box.bottom + 1 || getComputedStyle(p).position === 'absolute')) out.push(`“${p.textContent.slice(0, 20)}” is outside its section`);
        }
        if (document.documentElement.scrollWidth > innerWidth) out.push('the page scrolls sideways');
        return out;
      });
      check(!bad.length, `${name} ${what} fits`, bad.join(' | '));
    };
    await page.waitForSelector('.row'); await fits('list'); await t.shot(`list-${name}`);
    await openRow(page, '存储方案'); await fits('memory'); await t.shot(`memory-${name}`);
    await act(page, '分享'); await wait(page); await fits('share form'); await t.shot(`share-${name}`); await inSheet(page, '取消');
    await act(page, '改一下'); await fits('edit form'); await t.shot(`edit-${name}`); await page.getByRole('button', { name: '不改了' }).click();
    await openAgain(page, size); await fits('unshared memory');
    if (size[0] > 760) { await clean(t, name); await t.context.close(); continue; }
    await page.getByRole('button', { name: '返回列表' }).click(); await wait(page);
    check(await page.locator('.view.open').count() === 0, `${name} back returns to the list`);
    await page.getByRole('button', { name: '打开侧栏' }).click(); await wait(page, 400); await fits('drawer'); await page.keyboard.press('Escape');
    await clean(t, name); await t.context.close();
  }
  const t = await open(browser, main.url, { dark: true }); await t.page.waitForSelector('.row'); await openRow(t.page, '交接范围'); await t.shot('memory-dark-desktop'); await t.context.close();
});

await main.stop(); await browser.close(); finish();
