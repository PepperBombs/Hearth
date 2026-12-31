// "My Data": one list with four views, and the selected item next to it.
import { $, $$, clock, count, daysAgo, h, icon, brief, highlight, monthName, thisYear, when } from './dom.js';
import {
  ApiError, allProposals, errorText, getGrantRequest, getMemory, getProposal, listAgents, listAudit, listGrantRequests, listGrants, listMemories, listProposals, listScopes, listVersions, waitingProposals,
} from './api.js';
import { button, ends, errorPanel, iconBtn, loadingPanel, sheet, shutSheet } from './ui.js';
import { ACTION_FILTERS, ACTORS, GRANT_STATES, KINDS, PROPOSAL_STATES, RESULTS, STATUSES, agentBadge, auditTitle, authorName, grantBadge, grantTitle, listed, nameIn, proposalBadge, proposalTitle, purposeName, quote, reasonName, requestTitle, resultBadge, statusBadge } from './words.js';
import { openCreate, paintItem, itemActions, proposalName } from './detail.js';
import { paintProposal, proposalActions } from './proposals.js';
import { howToRegister, paintAgent, recipientLine } from './agents.js';

const TABS = [['memory', 'Memories'], ['proposal', 'Proposals'], ['grant_request', 'Requests'], ['grant', 'Sharing'], ['agent', 'Agents'], ['audit', 'Activity']];
const ICONS = { proposal: 'proposal', agent: 'agent', memory: 'memory', grant_request: 'grant', grant: 'shared', audit: 'access' };
const NAMES = { proposal: 'Proposal', agent: 'Agent', memory: 'Memory', grant_request: 'Request waiting for you', grant: 'Sharing', audit: 'Activity' };
const UNITS = { proposal: ['proposal'], agent: ['agent'], memory: ['memory', 'memories'], grant_request: ['request'], grant: ['permission'], audit: ['entry', 'entries'] };
const FACETS = {
  memory: [['status', 'Status', STATUSES], ['kind', 'Type', KINDS, true], ['scope', 'Category', null, true]],
  proposal: [['state', 'Status', PROPOSAL_STATES]],
  grant_request: [],
  agent: [],
  grant: [['effective_state', 'Status', [GRANT_STATES[0], ['idle', 'Approved, but gives no access'], ...GRANT_STATES.slice(1)]]],
  audit: [['actor', 'Who', ACTORS], ['result', 'Result', RESULTS], ['action', 'Action', ACTION_FILTERS, true]],
};

const fresh = () => ({
  tab: 'memory', q: '', filters: { memory: {}, proposal: {}, grant_request: {}, grant: {}, agent: {}, audit: {} }, only: null, panel: false,
  items: [], next: null, loading: false, more: false, error: null, scopes: [], pending: 0,
  id: null, version: null, detail: null, detailLoading: false, detailError: null, editing: null, busy: false,
  loaded: '', note: null, names: new Map(), // what Hearth says about one proposal, and what the proposals in the activity are called
});
let ui = fresh();
let mount = null;
let listRun = 0;
let detailRun = 0;
let typing = null;
let writable = null;
let recount = () => {};

/* Nothing read from the owner's data survives signing out. */
export function resetData() { leaveData(); ui = fresh(); }
export function leaveData() { listRun++; detailRun++; clearTimeout(typing); mount = null; }
export const hasUnsavedEdit = () => Boolean(ui.editing?.dirty);
export const discardEdit = () => { ui.editing = null; };

const typeOf = (id) => ({ mem: 'memory', acc: 'grant_request', grt: 'grant', prp: 'proposal', agt: 'agent' }[String(id).slice(0, 3)] || 'audit');
const signedOut = (e) => e instanceof ApiError && e.code === 'unauthenticated';
const filters = () => ui.filters[ui.tab];
const activeFilters = () => Object.values(filters()).filter(Boolean).length;

/* What the detail page and the sharing steps may do to this page. */
const app = {
  get ui() { return ui; },
  get isPhone() { return mount?.ctx.isPhone(); },
  canWrite: () => Boolean(mount) && mount.ctx.online && mount.ctx.status?.core.available !== false && !ui.busy,
  select: (id, version) => go(id, version),
  repaint: () => paintDetail(),
  refresh: () => { load(); if (ui.id) loadDetail(); },
  // The list of proposals counts what waits. From anywhere else, also from another page, it is asked for.
  afterDecision: () => { load(); if (!countsProposals()) recount(); },
  reopen: () => loadDetail(),
  isOpen: (id) => Boolean(mount) && ui.id === id,
  // Loads the open proposal again and says why. Nothing can be decided meanwhile.
  reread: async (id, text) => {
    if (ui.id !== id) return null;
    ui.busy = true;
    ui.note = null;
    await loadDetail();
    ui.busy = false;
    if (ui.id === id && text) ui.note = { id, text }; // not before what it speaks of is there
    if (ui.id !== id) return null;
    paintDetail();
    app.afterDecision();
    return ui.detail;
  },
  leaveRequest: () => { closeItem(); load(); },
  goList: () => { closeItem(); load(); },
  showAudit: (m) => { ui.tab = 'audit'; ui.filters.audit = {}; ui.only = { memory_id: m.id, title: m.title }; closeItem(); load(); },
  setEditing: (e) => { ui.editing = e; paintDetail(); },
  showCreated: (m) => { Object.assign(ui, { tab: 'memory', q: '', only: null }); ui.filters.memory = {}; mount.search.value = ''; load(); go(m.id); },
  showSaved: (m) => { ui.editing = null; load(); ui.detail = null; go(m.id, null, { quietly: true }); },
};

/* ---------- reading ---------- */
function fetchPage(cursor) {
  const f = filters();
  if (ui.tab === 'memory') return listMemories({ ...f, q: ui.q.trim() }, cursor);
  if (ui.tab === 'audit') return listAudit({ ...f, memory_id: ui.only?.memory_id }, cursor);
  if (ui.tab === 'grant') {
    const state = f.effective_state;
    return listGrants({ ...f, effective_state: state === 'idle' ? 'active' : state })
      .then((all) => ({ items: ['active', 'idle'].includes(state) ? all.filter((g) => g.gives_access === (state === 'active')) : all, next: null, incomplete: all.incomplete }));
  }
  if (ui.tab === 'proposal') return fetchProposals(f.state, cursor);
  if (ui.tab === 'agent') return listAgents().then((items) => ({ items, next: null }));
  return listGrantRequests().then((items) => ({ items, next: null }));
}

// All that wait come first, however old, and then the decided ones, a page at a time.
async function fetchProposals(state, cursor) {
  const [waiting, page] = await Promise.all([cursor ? [] : waitingProposals(), state === 'pending' ? { items: [], next: null } : listProposals({ state }, cursor)]);
  if (!cursor) mount?.ctx.setWaiting(waiting.length);
  if (state && state !== 'pending') return page;
  const decided = page.items.filter((p) => p.state !== 'pending');
  const done = new Set(decided.map((p) => p.id));
  const items = waiting.filter((p) => !done.has(p.id));
  return { items: [...items, ...decided], next: page.next };
}

// An activity entry names a proposal by its number only.
async function nameProposals() {
  const unknown = ui.items.filter((a) => a.proposal_id && !ui.names.has(a.proposal_id));
  if (!unknown.length) return;
  const mine = listRun;
  const names = ui.names;
  const all = await allProposals().catch(() => null);
  if (!all) return;
  for (const p of all) names.set(p.id, p);
  for (const a of unknown) if (!names.has(a.proposal_id)) names.set(a.proposal_id, null);
  if (mine !== listRun || ui.tab !== 'audit') return;
  paintList();
  if (ui.detail?.type === 'audit') paintDetail();
}

async function load() {
  if (!mount) return;
  const mine = ++listRun;
  ui.loading = true;
  ui.more = false;
  ui.error = null;
  paintList();
  try {
    const side = ui.tab === 'grant_request' ? null : listGrantRequests().catch(() => null);
    const page = await fetchPage(null);
    if (mine !== listRun) return;
    ui.items = page.items;
    ui.next = page.next;
    ui.loaded = new Date().toISOString();
    const pending = side ? await side : page.items;
    if (mine !== listRun) return;
    if (pending) ui.pending = pending.length;
  } catch (e) {
    if (mine !== listRun || signedOut(e)) return;
    ui.items = [];
    ui.next = null;
    ui.error = e;
  }
  ui.loading = false;
  paintList();
  if (ui.tab === 'audit') nameProposals();
}

async function loadMore() {
  const mine = listRun;
  if (!ui.next || ui.more) return;
  ui.more = true;
  paintList();
  try {
    const page = await fetchPage(ui.next);
    if (mine !== listRun) return;
    const known = new Set(ui.items.map((x) => x.id));
    ui.items.push(...page.items.filter((x) => !known.has(x.id)));
    ui.next = page.next;
  } catch (e) {
    if (mine !== listRun || signedOut(e)) return;
    mount?.ctx.toast(errorText(e));
  }
  ui.more = false;
  paintList();
  if (ui.tab === 'audit') nameProposals();
}

async function loadDetail() {
  const { id, version } = ui;
  const mine = ++detailRun;
  const type = typeOf(id);
  ui.detailLoading = true;
  ui.detailError = null;
  paintDetail();
  try {
    let item;
    const quiet = (p) => p.catch((e) => { if (signedOut(e)) throw e; return null; });
    if (type === 'memory') {
      const [m, versions, grants, agents] = await Promise.all([getMemory(id, version), quiet(listVersions(id)), quiet(listGrants({ memory_id: id })), quiet(listAgents())]);
      item = { ...m, versions, grants, agents };
    } else if (type === 'grant_request') item = await getGrantRequest(id);
    else if (type === 'proposal') {
      item = await getProposal(id);
      const twins = item.conflicts.filter((c) => c.type === 'same_title');
      const texts = await Promise.all(twins.map((c) => quiet(getMemory(c.memory_id, c.version))));
      item.same = Object.fromEntries(twins.map((c, i) => [c.memory_id, texts[i]]));
      const was = ui.detail;
      if (mine === detailRun && was?.id === id && was.state === 'pending' && was.digest !== item.digest && !ui.note && !ui.busy) ui.note = { id, text: 'Something here has changed since you opened it. This is how it stands now.' };
    } else if (type === 'agent') {
      const [agents, grants] = await Promise.all([listAgents(), quiet(listGrants({ agent_id: id }))]);
      const found = agents.find((a) => a.id === id);
      item = found && { ...found, grants };
    } else if (type === 'grant') {
      const [grants, agents] = await Promise.all([listGrants(), quiet(listAgents())]);
      const found = grants.find((g) => g.id === id);
      item = found && { ...found, agent: agents?.find((a) => a.id === found.agent_id) };
    }
    else item = ui.items.find((x) => x.id === id);
    if (mine !== detailRun) return;
    if (!item) throw new ApiError('not_found');
    ui.detail = item;
  } catch (e) {
    if (mine !== detailRun || signedOut(e)) return;
    ui.detail = null;
    ui.detailError = e;
  }
  ui.detailLoading = false;
  paintDetail();
}

/* ---------- moving around ---------- */
const hashOf = (id, version) => '#/data' + (id ? '/' + encodeURIComponent(id) + (version ? `/${version}` : '') : '');

// Unsaved text is never dropped silently.
function leaveEdit(then) {
  if (!hasUnsavedEdit()) { ui.editing = null; then(); return; }
  sheet('Your changes aren’t saved', h('p', {}, 'If you leave now, you’ll lose what you just changed.'),
    ends(button('Keep editing', shutSheet), button('Discard changes', () => { ui.editing = null; shutSheet(); then(); }, 'danger')));
}

function go(id, version = null, { quietly = false } = {}) {
  if (id === ui.id && version === ui.version && ui.detail) return;
  leaveEdit(() => {
    ui.id = id;
    ui.version = version;
    ui.detail = ui.note = null;
    // Arrowing through the list should not fill the browser history.
    history[quietly ? 'replaceState' : 'pushState']({ inside: true }, '', hashOf(id, version));
    markRows();
    loadDetail();
    if (!quietly) focusDetail();
  });
}

function closeItem(list) {
  detailRun++;
  Object.assign(ui, { id: null, version: null, note: null, detail: null, detailError: null, detailLoading: false, editing: null });
  if (!list) history.replaceState({ inside: true }, '', hashOf(null));
  paintDetail();
  markRows();
}

function back() {
  leaveEdit(() => {
    const was = ui.id;
    if (history.state?.inside) history.back();
    else { closeItem(); }
    setTimeout(() => $$('.row', mount?.rows).find((r) => r.dataset.row === was)?.focus({ preventScroll: true }), 60);
  });
}

function focusDetail() {
  if (mount?.ctx.isPhone()) requestAnimationFrame(() => $('.detail .back', mount?.view)?.focus({ preventScroll: true }));
}

function setTab(tab) {
  if (tab === ui.tab) return;
  leaveEdit(() => {
    ui.tab = tab;
    ui.items = [];
    ui.next = null;
    ui.only = null;
    ui.panel = false;
    if (ui.id && typeOf(ui.id) !== tab) closeItem();
    else if (!ui.id) history.replaceState(history.state, '', hashOf(null)); // the address may name the list of proposals
    load();
  });
}

/* The address changed while this page is on screen. */
export function routeData(id, version, list, chosen) {
  if (list && (chosen || list !== ui.tab)) { ui.filters[list] = {}; Object.assign(ui, { tab: list, items: [], next: null, only: null, panel: false }); load(); }
  if (id === ui.id && version === ui.version) return;
  ui.editing = null;
  ui.version = version;
  ui.detail = ui.note = null;
  ui.id = id;
  if (!ui.id) { closeItem(list); return; }
  if (typeOf(ui.id) !== ui.tab && typeOf(ui.id) !== 'memory') { ui.tab = typeOf(ui.id); ui.items = []; load(); }
  markRows();
  loadDetail();
}

export function renderData(view, ctx) {
  view.classList.add('data');
  const search = h('input', {
    id: 'q', type: 'search', placeholder: 'Search titles and text', 'aria-label': 'Search titles and text', autocomplete: 'off', enterkeyhint: 'search', maxlength: 200, value: ui.q,
    oninput: (e) => { ui.q = e.target.value; clearTimeout(typing); typing = setTimeout(load, 250); },
    onkeydown: (e) => {
      if (e.isComposing || e.keyCode === 229) return;
      if (e.key === 'Escape' && search.value) { search.value = ui.q = ''; load(); }
      if (e.key === 'ArrowDown') { e.preventDefault(); $('.row', mount.rows)?.focus(); }
    },
  });
  const top = h('div');
  const find = h('div', { class: 'find' }, icon('find', 's'), search);
  const lt = h('div');
  const rows = h('div', { class: 'scroll', id: 'rows', onkeydown: listKeys });
  const list = h('section', { class: 'list', 'aria-label': 'List' }, top, find, lt, rows);
  const detail = h('section', { class: 'detail', id: 'detail', 'aria-label': 'Details' });
  view.append(list, detail);
  recount = ctx.checkWaiting;
  mount = { ctx, view, search, find, top, lt, rows, list, detail };
  const { id, version, list: tab } = ctx.route;
  if (tab) { ui.tab = tab; ui.filters[tab] = {}; ui.items = []; }
  Object.assign(ui, { id, version, note: null, detail: null, detailError: null, editing: null });
  if (id && typeOf(id) !== 'memory') ui.tab = typeOf(id);
  paintDetail();
  load();
  listScopes().then((s) => { ui.scopes = s; }).catch(() => {});
  if (id) loadDetail();
}

/* The number of waiting proposals changed. */
export function waitingData() { if (mount) paintTop(); }
export const countsProposals = () => Boolean(mount) && ui.tab === 'proposal';

export function layoutData() { if (mount) { paintTop(); paintDetail(); } }

/* Online state or core state changed: only the enabled state of buttons depends on it. */
export function statusData() {
  if (!mount) return;
  if (mount.ctx.online && mount.ctx.status?.core.available) {
    if (ui.error) load();
    if (ui.id && ui.detailError?.code === 'core_unavailable') loadDetail();
  }
  const now = app.canWrite();
  if (now === writable) return;
  writable = now;
  paintTop();
  if (!ui.editing && ui.detail) paintDetail();
}

/* ---------- the list ---------- */
const waitingIn = (tab) => ({ grant_request: ui.pending, proposal: mount.ctx.waiting }[tab] || 0);
function paintTop() {
  const { ctx, top, lt } = mount;
  const n = activeFilters();
  top.replaceChildren(h('div', { class: 'head' },
    iconBtn('menu', 'Open menu', ctx.openDrawer, { class: 'icon hand' }),
    h('h1', { tabindex: -1 }, 'My Data'),
    h('span', { class: 'push' }),
    iconBtn('plus', 'Add a memory', () => openCreate(app), { disabled: !app.canWrite() }),
    iconBtn('retry', 'Reload', () => app.refresh(), { disabled: ui.loading }),
    FACETS[ui.tab].length > 0 && iconBtn('filter', n ? `Filters, ${n} on` : 'Filters', openFilters, { class: 'icon' + (n ? ' on' : ''), 'aria-expanded': String(ui.panel) })));
  mount.find.hidden = ui.tab !== 'memory';
  const chips = FACETS[ui.tab].filter(([k]) => filters()[k]).map(([k, label, options]) => {
    const value = filters()[k];
    const text = options ? nameIn(options, value) : `${label}: ${value}`;
    return h('button', { class: 'chip', type: 'button', 'aria-label': `Remove filter: ${text}`, onclick: () => setFilter(k, '') }, text, icon('close'));
  });
  if (ui.tab === 'audit' && ui.only) chips.push(h('button', { class: 'chip', type: 'button', 'aria-label': 'Remove filter: only one memory', onclick: () => { ui.only = null; load(); } }, h('span', { class: 'cut' }, `Only ${quote(ui.only.title)}`), icon('close')));
  const kept = document.activeElement?.closest?.('.tabs') ? ui.tab : null;
  lt.replaceChildren(
    h('div', { class: 'tabs', role: 'group', 'aria-label': 'What to show' }, TABS.map(([t, label]) => h('button', { class: 'tab', type: 'button', 'data-type': t, 'aria-pressed': String(ui.tab === t), onclick: () => setTab(t) },
      label, waitingIn(t) > 0 && h('span', { class: 'count num' }, ` ${waitingIn(t)}`)))),
    ui.panel && !ctx.isPhone() ? filterForm() : '',
    chips.length ? h('div', { class: 'chips' }, chips) : '',
    h('div', { class: 'meta', role: 'status' }, h('span', { class: 'num' }, ui.loading ? 'Loading…' : ui.error ? '' : `${count(ui.items.length, ...UNITS[ui.tab])}${ui.next ? ' so far, more below' : ''}${ui.tab === 'proposal' ? `, loaded at ${clock(ui.loaded)}` : ''}`)));
  if (kept) $(`.tab[data-type="${kept}"]`, lt)?.focus();
}

function paintList() {
  if (!mount) return;
  paintTop();
  const box = mount.rows;
  const scroll = box.scrollTop;
  const focused = document.activeElement?.dataset?.row;
  box.setAttribute('aria-busy', String(ui.loading));
  const out = [];
  if (ui.error) {
    out.push(errorPanel({ title: ui.error.code === 'core_unavailable' ? 'The data service isn’t responding' : 'Couldn’t load this', detail: errorText(ui.error), offline: ui.error.code === 'offline', retry: load }));
  } else if (ui.loading && !ui.items.length) out.push(loadingPanel());
  else if (!ui.items.length) out.push(emptyList());
  else {
    let group = null;
    for (const it of ui.items) {
      const g = it.type === 'agent' ? null : it.type === 'proposal' ? (it.state === 'pending' ? 'Waiting for you' : 'Decided') : dayGroup(it.occurred_at && it.type === 'audit' ? it.occurred_at : it.created_at);
      if (g !== group) { group = g; out.push(h('h2', { class: 'group' }, g)); }
      out.push(row(it));
    }
    if (ui.tab === 'agent') out.push(h('div', { class: 'list-foot' }, howToRegister()));
    if (ui.next) out.push(h('div', { class: 'more-row' }, button(ui.more ? 'Loading…' : 'Show more', loadMore, '', { disabled: ui.more })));
  }
  box.replaceChildren(...out);
  box.scrollTop = scroll;
  markRows();
  if (focused) $$('.row', box).find((r) => r.dataset.row === focused)?.focus({ preventScroll: true });
}

function markRows() {
  if (!mount) return;
  const rows = $$('.row', mount.rows);
  const stop = rows.find((r) => r.dataset.row === ui.id) || rows[0];
  for (const r of rows) {
    r.tabIndex = r === stop ? 0 : -1;
    if (r.dataset.row === ui.id) r.setAttribute('aria-current', 'true'); else r.removeAttribute('aria-current');
  }
}

function row(it) {
  const words = it.type === 'memory' ? ui.q.toLowerCase().split(/\s+/).filter(Boolean) : [];
  const [title, sub, badge, time] = {
    memory: () => [it.title || '(no title)', it.snippet, statusBadge(it.status), it.created_at],
    proposal: () => [proposalTitle(it), it.state === 'pending' ? concernLine(it) : it.scope, proposalBadge(it), it.created_at],
    agent: () => [it.name, recipientLine(it), agentBadge(it), null],
    grant_request: () => [requestTitle(it), `Purpose: ${purposeName(it.purpose)}`, h('span', { class: 'badge warn' }, 'Waiting for you'), it.created_at],
    grant: () => [grantTitle(it), `Version ${it.version}, ${{ active: it.gives_access ? 'expires' : 'would expire', expired: 'expired', revoked: 'would have expired' }[it.effective_state] || 'would expire'} ${when(it.expires_at)}`, grantBadge(it), it.created_at],
    audit: () => [auditTitle(it), [reasonName(it.reason), proposalName(app, it)].filter(Boolean).join('. '), resultBadge(it.result), it.occurred_at],
  }[it.type]();
  return h('a', {
    class: 'row' + (it.claimed_actor_id ? ' alarm' : ''), 'data-row': it.id, href: hashOf(it.id),
    onclick: (e) => { if (e.ctrlKey || e.metaKey || e.shiftKey || e.button) return; e.preventDefault(); e.stopPropagation(); go(it.id); },
  }, h('span', { class: 'lead' }, icon(ICONS[it.type])),
  h('span', { class: 'row-main' }, h('span', { class: 't cut' }, highlight(title, words)), h('span', { class: 'c cut' }, highlight(sub, words))),
  h('span', { class: 'end num' }, h('span', {}, brief(time))),
  h('span', { class: 'row-badge' }, badge, it.type === 'memory' && it.author.kind !== 'owner' && h('small', { class: 'cut' }, authorName(it.author))));
}

const concernLine = (p) => {
  const words = { newer_version: 'the memory has changed since', same_title: 'you already have this title', other_proposal: 'another proposal is about the same' };
  const found = p.conflicts.map((c) => words[c.type]).filter(Boolean);
  return `In ${p.scope}${found.length ? `. Look first: ${listed(found)}` : ''}`;
};

function dayGroup(t) {
  const n = daysAgo(t);
  if (!t || Number.isNaN(n)) return 'Earlier';
  if (n <= 0) return 'Today';
  if (n === 1) return 'Yesterday';
  if (n <= 7) return 'Last 7 days';
  return thisYear(t) ? monthName(t) : String(new Date(t).getFullYear());
}

function emptyList() {
  const filtered = activeFilters() || ui.only || (ui.tab === 'memory' && ui.q.trim());
  if (filtered) {
    return h('div', { class: 'blank' }, icon('find'), h('p', {}, h('strong', {}, 'Nothing matches'), 'Try another word, or remove a filter.'),
      button('Clear search and filters', () => { ui.q = mount.search.value = ''; ui.filters[ui.tab] = {}; ui.only = null; load(); }));
  }
  const [title, text] = {
    memory: ['No memories yet', 'Use the plus button at the top to add your first one.'],
    grant_request: ['No requests waiting for you', 'When an agent wants to see a memory, it shows up here. Ember never asks by itself. To share with it, open a memory and choose Share.'],
    proposal: ['No proposals', 'When an agent suggests a memory, it waits here for you. Nothing becomes a memory until you approve it. Where an agent may propose is set under Agents.'],
    agent: ['No agents yet', 'Agents are registered in the command line, with hearth-owner agent-add. This page can’t add one.'],
    grant: ['Nothing shared yet', 'Open a memory and choose Share. What you approve is listed here.'],
    audit: ['No activity yet', 'Who saw what, who was denied, and what you approved or stopped is recorded here.'],
  }[ui.tab];
  return h('div', { class: 'blank' }, icon(ICONS[ui.tab]), h('p', {}, h('strong', {}, title), text));
}

function listKeys(e) {
  const rows = $$('.row', mount.rows);
  const i = rows.indexOf(document.activeElement);
  if (i < 0) return;
  if (e.key === 'ArrowUp' && i === 0 && !mount.find.hidden) { e.preventDefault(); mount.search.focus(); return; }
  const to = rows[{ ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: rows.length - 1 }[e.key]];
  if (!to) return;
  e.preventDefault();
  to.focus();
  if (!mount.ctx.isPhone() && !hasUnsavedEdit()) go(to.dataset.row, null, { quietly: true });
}

/* ---------- filters ---------- */
function setFilter(key, value) {
  ui.filters[ui.tab] = { ...filters(), [key]: value };
  load();
}
function filterForm() {
  return h('div', { class: 'filters' }, FACETS[ui.tab].map(([key, label, options, list]) => {
    const choices = options || ui.scopes.map((s) => [s.scope, `${s.scope} (${s.count})`]);
    const now = filters()[key] || '';
    const pick = (v) => { setFilter(key, v); if (mount.ctx.isPhone()) shutSheet(); };
    return h('fieldset', { class: 'facet' }, h('legend', {}, label), list
      ? h('select', { class: 'pick-one', 'aria-label': label, onchange: (e) => pick(e.target.value) }, h('option', { value: '' }, 'All'), choices.map(([v, text]) => h('option', { value: v, selected: v === now }, text)))
      : h('div', { class: 'opts' }, [['', 'All'], ...choices].map(([v, text]) => h('button', { class: 'opt', type: 'button', 'aria-pressed': String(now === v), onclick: () => pick(v) }, text))));
  }));
}
function openFilters() {
  if (mount.ctx.isPhone()) sheet('Filters', filterForm(), ends(button('Clear all', () => { ui.filters[ui.tab] = {}; shutSheet(); load(); }), button('Close', shutSheet)));
  else { ui.panel = !ui.panel; paintTop(); $('.icon[aria-expanded]', mount.top)?.focus(); }
}

/* ---------- the selected item ---------- */
function paintDetail() {
  if (!mount) return;
  const { ctx, detail, view, list } = mount;
  const phone = ctx.isPhone();
  view.classList.toggle('open', Boolean(ui.id));
  list.inert = phone && Boolean(ui.id);
  detail.inert = phone && !ui.id;
  const old = $('.scroll', detail);
  const same = detail.dataset.shown === `${ui.id}/${ui.version}`;
  const scroll = same && old ? old.scrollTop : 0;
  const it = ui.detail;
  const key = document.activeElement?.closest?.('.detail') && document.activeElement.dataset.k;
  const backBtn = iconBtn('back', 'Back to the list', back, { class: 'icon back' });
  const head = (...kids) => h('div', { class: 'head' }, backBtn, kids);
  if (!ui.id) {
    detail.replaceChildren(head(), h('div', { class: 'blank' }, icon('data'), h('p', {}, h('strong', {}, 'Choose something to read'), 'You can also use the up and down arrow keys in the list.')));
    detail.dataset.shown = '';
    return;
  }
  const type = typeOf(ui.id);
  const kind = h('span', { class: 'kind' }, icon(ICONS[type]), h('span', { class: 'cut' }, NAMES[type]));
  if (!it) {
    detail.replaceChildren(head(kind), ui.detailError
      ? errorPanel(ui.detailError.code === 'not_found'
        ? { title: 'We couldn’t find this', detail: type === 'audit' ? 'This entry isn’t among the ones loaded so far. Open it from the list.' : 'It may have been deleted or already handled.' }
        : { title: 'Couldn’t load this', detail: errorText(ui.detailError), offline: ui.detailError.code === 'offline', retry: loadDetail })
      : loadingPanel());
    return;
  }
  const actions = ui.editing ? [] : (type === 'proposal' ? proposalActions : itemActions)(app, it).map((a) => h('button', {
    class: 'btn ' + (a.main ? 'go1' : a.danger ? 'danger bare' : 'bare'), type: 'button', 'data-k': a.label, disabled: !app.canWrite(), onclick: a.run,
  }, icon(a.icon, 's'), a.label));
  const body = h('div', { class: 'scroll' }, h('article', { class: 'doc' }, ({ proposal: paintProposal, agent: paintAgent }[type] || paintItem)(app, it)));
  detail.replaceChildren(head(kind, h('span', { class: 'push' }), !phone && actions), body, phone && actions.length ? h('div', { class: 'bottom', role: 'toolbar', 'aria-label': 'Actions' }, actions) : '');
  body.scrollTop = scroll;
  detail.dataset.shown = `${ui.id}/${ui.version}`;
  if (key) $$('[data-k]', detail).find((x) => x.dataset.k === key)?.focus({ preventScroll: true });
}
