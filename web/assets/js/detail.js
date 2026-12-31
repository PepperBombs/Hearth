// What one memory, request, grant or access record looks like, and what can be done with it.
import { $, count, h, full, when, diffParts, highlight } from './dom.js';
import { ApiError, confirmMemory, createMemory, deleteMemory, denyGrantRequest, disputeMemory, errorText, getMemory, listGrants, updateMemory } from './api.js';
import { alertBox, button, ends, loadingPanel, sheet, shutSheet, toast, whenDismissed } from './ui.js';
import {
  KINDS, STOPS, auditTitle, authorName, byAuthor, fieldNames, grantBadge, grantTitle, isOwnModel, isProvider, kindName, listed, purposeName, quote, reasonName, receiver, requestTitle, resultBadge, statusBadge, statusLine, whyNoAccess,
} from './words.js';
import { answerRequest, missingSteps, oldVersionNote, openShare, previewFacts, providerOf, revokeAll, shareSteps } from './share.js';

export const props = (rows) => h('dl', { class: 'props' }, rows.filter(Boolean).map(([k, ...v]) => h('div', {}, h('dt', {}, k), h('dd', { class: 'wrap' }, v))));
export const itemLink = (app, id, version, text) => h('a', { class: 'link', href: '#/data/' + encodeURIComponent(id), onclick: (e) => { e.preventDefault(); e.stopPropagation(); app.select(id, version ?? null); } }, text);
const isCurrent = (m) => m.version === m.current_version;
const live = (grants) => (grants || []).filter((g) => g.effective_state === 'active');

export function itemActions(app, it) {
  if (it.type === 'memory') {
    const share = { label: 'Share', icon: 'shared', run: () => openShare(app, it) };
    if (!isCurrent(it)) return [it.status !== 'user_confirmed' && { label: 'Confirm this version', icon: 'check', run: () => openAssert(app, it, true) }].filter(Boolean);
    return [
      it.status !== 'user_confirmed' && { label: 'Confirm', icon: 'check', main: true, run: () => openAssert(app, it, true) },
      share,
      { label: 'Edit', icon: 'edit', run: () => startEdit(app, it) },
      { label: 'Delete', icon: 'trash', danger: true, run: () => openDelete(app, it) },
    ].filter(Boolean);
  }
  if (it.type === 'grant_request') {
    return [
      it.preview && { label: 'Review and approve', icon: 'grant', main: true, run: () => answerRequest(app, it) },
      { label: 'Deny', icon: 'close', run: () => openDeny(app, it) },
    ].filter(Boolean);
  }
  if (it.type === 'grant' && it.effective_state === 'active') {
    const open = !it.gives_access && it.agent?.status === 'active' && it.agent.recipient_declared && it.memory_title;
    return [
      open && (it.ended_by ? { label: 'Approve again', icon: 'shared', main: true, run: () => shareAgain(app, it) } : { label: 'Add the other approval', icon: 'shared', main: true, run: () => shareSteps(app, wantFrom(it, it.agent)) }),
      { label: 'Stop sharing', icon: 'close', main: !open, run: () => openRevoke(app, [it]) },
    ].filter(Boolean);
  }
  return [];
}

// What a stored approval covers, as the start of a new one.
export const wantFrom = (g, agent) => ({ agent, memory_id: g.memory_id, title: g.memory_title, version: g.version, fields: g.fields, purpose: g.purpose, seconds: 86400 });
export const shareAgain = (app, g) => openShare(app, { id: g.memory_id, title: g.memory_title, version: g.version }, { agentId: g.agent_id, fields: g.fields });

export function paintItem(app, it) {
  return { memory: paintMemory, grant_request: paintRequest, grant: paintGrant, audit: paintAudit }[it.type](app, it);
}

/* ---------- failures while writing ---------- */
// The one place that decides what a failed write means. It never sends anything again.
export function writeFailed(app, e, what) {
  if (e instanceof ApiError && e.code === 'unauthenticated') return;
  const unknown = e instanceof ApiError && e.code === 'outcome_unknown';
  const reread = () => { shutSheet(); app.refresh(); };
  sheet(unknown ? `We can’t tell if it was ${what}` : `It wasn’t ${what}`,
    h('p', {}, unknown ? 'The request was sent, but no result came back. Hearth won’t send it again by itself. Reload to see where things stand, then decide whether to do it again.' : errorText(e)),
    ends(button(unknown ? 'Reload' : 'OK', reread, 'go1')));
  whenDismissed(reread);
}

// A confirmation sheet whose button runs once.
export function confirmSheet(app, { title, body, no = 'Cancel', yes, cls = 'go1', what, act, then }) {
  const go = button(yes, async () => {
    go.disabled = stay.disabled = true;
    go.textContent = 'One moment…';
    whenDismissed(() => {});
    try {
      await act();
    } catch (e) {
      if (go.isConnected) writeFailed(app, e, what);
      else if (!(e instanceof ApiError && e.code === 'unauthenticated')) toast(`Something you started before may not have been ${what}. Open it again to check.`);
      return;
    }
    if (!go.isConnected) { app.refresh(); return; } // the owner has gone elsewhere: change nothing there
    shutSheet();
    then();
  }, cls);
  const stay = button(no, shutSheet);
  const d = sheet(title, body, ends(stay, go));
  return { d, go };
}

/* ---------- a memory ---------- */
function paintMemory(app, m) {
  if (app.ui.editing) return editForm(app, m);
  const current = isCurrent(m);
  const confirmed = (m.versions || []).filter((v) => v.status === 'user_confirmed' && v.version !== m.version && v.superseded_by == null).pop();
  return [
    h('div', { class: 'title-row' }, h('h1', { tabindex: -1 }, highlight(m.title || '(no title)', searchWords(app)))),
    h('div', { class: 'kindline' }, statusBadge(m.status), h('span', { class: 'pill-tag' }, kindName(m.kind)), h('span', { class: 'pill-tag num' }, `Version ${m.version}`)),
    h('p', { class: 'state' }, statusLine(m.status)),
    !current && h('div', { class: 'callout' }, h('p', {}, `You’re looking at old version ${m.version}. The memory is now at version ${m.current_version}.`), button('See the latest', () => app.select(m.id), '')),
    current && confirmed && h('div', { class: 'callout' }, h('p', {}, `You confirmed version ${confirmed.version}. This one was written later by ${byAuthor(m.author)}, and you haven’t confirmed it.`), button(`See version ${confirmed.version}`, () => app.select(m.id, confirmed.version))),
    current && oldGrants(app, m),
    h('div', { class: 'body' }, m.body.split(/\n{2,}/).map((p) => h('p', { class: 'wrap' }, highlight(p, searchWords(app))))),
    m.status !== 'disputed' && h('p', { class: 'aside' }, h('button', { class: 'link', type: 'button', disabled: !app.canWrite(), 'data-k': 'dispute', onclick: () => openAssert(app, m, false) }, 'Not right? Mark as wrong')),
    props([
      ['Source', m.evidence || 'Not stated'],
      ['Author', authorName(m.author)],
      m.origin && ['Came from', `A proposal by ${m.origin.agent_name}, ${m.origin.corrected ? 'with your changes' : 'as it was proposed'}. `, itemLink(app, m.origin.proposal_id, null, 'Open the proposal')],
      ['Category', m.scope],
      ['Happened', m.occurred_at ? full(m.occurred_at) : 'Not stated'],
      ['Written', full(m.created_at)],
    ]),
    current && whoCanSee(app, m),
    versionList(app, m),
    h('p', { class: 'aside' }, h('button', { class: 'link', type: 'button', onclick: () => app.showAudit(m) }, 'See who accessed this memory')),
  ];
}
const searchWords = (app) => (app.ui.tab === 'memory' ? app.ui.q.toLowerCase().split(/\s+/).filter(Boolean) : []);

// Editing does not stop grants on earlier versions, so say so until they are gone.
function oldGrants(app, m) {
  const before = live(m.grants).filter((g) => g.version < m.version);
  // Approvals that give nothing on their own are not a version somebody still sees.
  const old = before.filter((g) => before.some((x) => x.agent_id === g.agent_id && x.gives_access));
  if (!old.length) return null;
  const byAgent = Map.groupBy ? Map.groupBy(old, (g) => g.agent_id) : old.reduce((map, g) => map.set(g.agent_id, [...(map.get(g.agent_id) || []), g]), new Map());
  return h('section', { class: 'callout strong', 'aria-label': 'An old version is still shared' },
    h('p', {}, h('strong', {}, 'An old version is still shared.'), ' Editing doesn’t stop what you approved before. The agents below still see the old content.'),
    [...byAgent.values()].map((grants) => [grants, grants.filter((g) => g.gives_access)]).map(([grants, giving]) => h('div', { class: 'old-grant' },
      h('p', {}, `${grants[0].agent_name}: version ${listed([...new Set(giving.map((g) => g.version))])}, ${count(giving.length, 'permission')}, the last one expires ${when(giving.map((g) => g.expires_at).sort().pop())}`),
      h('div', { class: 'form-actions' },
        button('Share the new version instead', () => openShare(app, m, { agentId: grants[0].agent_id, fields: [...new Set(giving.flatMap((g) => g.fields))], replaces: grants }), 'go1', { disabled: !app.canWrite() }),
        button('Stop sharing the old one', () => openRevoke(app, grants), '', { disabled: !app.canWrite() })))));
}

function whoCanSee(app, m) {
  const sec = (...kids) => h('section', { class: 'sec' }, h('h2', {}, 'Who can see it'), kids);
  if (!m.grants) return sec(h('p', { class: 'tip' }, 'Couldn’t load who can see this. Reload to try again.'));
  const now = live(m.grants).filter((g) => g.version === m.version);
  if (!now.length) return sec(h('p', { class: 'tip' }, `Nobody but you can see version ${m.version}. Confirming a memory doesn’t share it.`));
  const groups = new Map();
  for (const g of now) groups.set(`${g.agent_id} ${g.purpose}`, [...(groups.get(`${g.agent_id} ${g.purpose}`) || []), g]);
  return sec([...groups.values()].map((grants) => {
    const agent = m.agents?.find((a) => a.agent_id === grants[0].agent_id);
    const giving = grants.filter((g) => g.gives_access);
    const own = giving.filter((g) => g.action === 'read' || isOwnModel(g.recipient, agent));
    const fields = [...new Set((own.length ? own : giving.length ? giving : [grants[0]]).flatMap((g) => g.fields))];
    const first = grants.find((g) => !g.ended_by) || grants[0];
    const missing = !giving.length && !first.ended_by && providerOf(agent) ? missingSteps(m.grants, wantFrom(first, agent)) : [];
    const last = (giving.length ? giving : grants).map((g) => g.expires_at).sort()[0];
    // Content may also be going to someone other than the agent and its own model. Never leave that out.
    const others = grants.filter((g) => g.action === 'disclose' && !isOwnModel(g.recipient, agent));
    return h('div', { class: 'who-row' },
      h('div', { class: 'grow' }, h('b', {}, grants[0].agent_name),
        h('p', {}, giving.length ? `Can see ${fieldNames(fields)}. Expires ${when(last)}.`
          : !missing.length ? `Can’t see it. ${whyNoAccess(first)}`
          : missing[0] === 'disclose' ? `Can’t use it yet: you haven’t approved sending it to ${providerOf(agent).slice(9)}, the model behind it.` : 'Can’t see it yet: you haven’t approved it to read this.'),
      others.map((g) => h('p', { class: 'warn-line' }, `Can also send ${fieldNames(g.fields)} to ${receiver(g, agent)}. Expires ${when(g.expires_at)}.`))),
      missing.length > 0 && button('Add the other approval', () => shareSteps(app, wantFrom(first, agent)), '', { disabled: !app.canWrite() }),
      first.ended_by && !giving.length && providerOf(agent) && button('Approve again', () => shareAgain(app, first), '', { disabled: !app.canWrite() }),
      button('Stop sharing', () => openRevoke(app, grants), 'bare', { disabled: !app.canWrite() }));
  }));
}

function versionList(app, m) {
  const sec = (...kids) => h('section', { class: 'sec' }, h('h2', {}, 'Versions'), kids);
  if (!m.versions) return sec(h('p', { class: 'tip' }, 'Couldn’t load the earlier versions. Reload to try again.'));
  return sec([...m.versions].reverse().map((v) => {
    const before = m.versions.find((x) => x.version === v.version - 1);
    const small = before && before.body.length * v.body.length < 4e6;
    return h('div', { class: 'ver' },
      h('div', { class: 'ver-head' }, h('small', { class: 'num' }, `Version ${v.version}, ${when(v.created_at)}, by ${byAuthor(v.author)}`), statusBadge(v.status)),
      before && before.title !== v.title && h('p', { class: 'wrap' }, `Title changed from ${quote(before.title)} to ${quote(v.title)}`),
      h('p', { class: 'wrap clip' }, small ? diffParts(before.body, v.body).map((d) => (d.op === 'same' ? d.text : h(d.op, {}, d.text))) : v.body),
      v.version !== m.version && h('button', { class: 'link', type: 'button', 'data-k': 'v' + v.version, onclick: () => app.select(m.id, v.version === m.current_version ? null : v.version) }, `Open version ${v.version}`));
  }));
}

function openAssert(app, m, yes) {
  confirmSheet(app, {
    title: yes ? 'Confirm this memory?' : 'Mark as wrong?',
    body: [h('p', {}, yes ? 'This version will be marked “Confirmed by you”. This doesn’t share it with anyone.' : 'This version will be marked “Marked wrong by you”. The content stays, and any current sharing goes on. Stop sharing separately if you need to.'),
      h('div', { class: 'confirm-quote' }, h('b', {}, m.title), h('p', { class: 'wrap clip' }, m.body)), h('p', { class: 'tip' }, `Applies to version ${m.version} only.`)],
    yes: yes ? 'Confirm' : 'Mark as wrong', what: yes ? 'confirmed' : 'marked as wrong',
    act: () => (yes ? confirmMemory : disputeMemory)(m.id, { version: m.version }),
    then: () => { toast(yes ? 'Confirmed.' : 'Marked as wrong.'); app.refresh(); },
  });
}

function openDelete(app, m) {
  const slot = h('div', { 'aria-live': 'polite' }, loadingPanel('Checking who can still see it…'));
  const { d, go } = confirmSheet(app, {
    title: 'Permanently delete this memory?',
    body: [h('div', { class: 'callout danger' }, h('p', {}, h('strong', {}, 'This can’t be undone.'), ` ${m.current_version === 1 ? 'Its only version' : `All ${m.current_version} versions`}, the text and the source are erased right away, and all sharing of it stops.`)),
      h('div', { class: 'confirm-quote' }, h('b', {}, m.title), h('p', { class: 'wrap clip' }, m.body)), slot],
    no: 'Keep it', yes: 'Delete permanently', cls: 'kill', what: 'deleted',
    act: () => deleteMemory(m.id),
    then: () => { toast('Permanently deleted.'); app.goList(); },
  });
  go.disabled = true;
  listGrants({ memory_id: m.id }).then((all) => {
    const on = live(all);
    slot.replaceChildren(on.length
      ? h('section', { class: 'sec tight' }, h('h2', {}, `Sharing that will stop (${on.length})`), on.map((g) => h('p', { class: 'line' }, `${grantTitle(g)}, version ${g.version}, would have expired ${when(g.expires_at)}`)), h('p', { class: 'tip' }, STOPS))
      : h('p', { class: 'tip' }, 'It isn’t shared with anyone right now.'));
  }).catch((e) => {
    slot.replaceChildren(alertBox(`Couldn’t check who it is shared with. ${errorText(e)} Deleting it still stops all sharing.`));
  }).finally(() => { if (d.open) go.disabled = false; });
}

export function openRevoke(app, grants) {
  sheet(`Stop sharing with ${grants[0].agent_name}?`,
    h('p', {}, grants.some((g) => g.gives_access) ? STOPS : 'This gives no access right now. Stopping it makes sure that it never counts again. What the agent has already received stays with it and can’t be taken back.'),
    h('p', {}, 'Stopping can’t be undone: to share again, you approve again.'),
    h('div', { class: 'confirm-quote' }, grants.map((g) => h('p', {}, `${grantTitle(g)}, version ${g.version}, would have expired ${when(g.expires_at)}`))),
    ends(button('Keep sharing', shutSheet), button('Stop sharing', () => revokeAll(app, grants), 'go1')));
}

/* ---------- writing ---------- */
const TEXTS = ['title', 'body', 'evidence', 'kind', 'occurred_at'];
const tidy = (s) => String(s ?? '').replace(/\r\n?/g, '\n');
const pad = (n) => String(n).padStart(2, '0');
function toLocal(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(+d)) return '';
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}
function fromLocal(value) {
  if (!value) return null;
  const off = -new Date(value).getTimezoneOffset();
  return `${value}${value.length === 16 ? ':00' : ''}${off < 0 ? '-' : '+'}${pad(Math.floor(Math.abs(off) / 60))}:${pad(Math.abs(off) % 60)}`;
}
export const draftOf = (m) => ({ title: tidy(m.title), body: tidy(m.body), evidence: tidy(m.evidence), kind: m.kind, occurred_at: toLocal(m.occurred_at) });
export const changedFrom = (m, draft) => { const was = draftOf(m); return TEXTS.filter((k) => was[k] !== draft[k]); };
export const sent = (k, v) => (k === 'occurred_at' ? fromLocal(v) : k === 'evidence' ? v || null : v);

export function fieldsOf(draft, onchange) {
  const bind = (el, k) => { el.value = draft[k]; el.addEventListener('input', () => { draft[k] = el.value; onchange(); }); return el; };
  return [
    h('label', {}, 'Title', bind(h('input', { type: 'text', maxlength: 200, required: true, id: 'edit-title' }), 'title')),
    h('label', {}, 'Text', bind(h('textarea', { maxlength: 65536, rows: 7, required: true }), 'body')),
    h('label', {}, 'Type', bind(h('select', {}, [...KINDS, ...(KINDS.some(([k]) => k === draft.kind) ? [] : [[draft.kind, draft.kind]])].map(([k, label]) => h('option', { value: k }, label))), 'kind')),
    h('label', {}, 'Source (optional)', bind(h('textarea', { maxlength: 2000, rows: 2 }), 'evidence')),
    h('label', {}, 'When it happened (optional)', bind(h('input', { type: 'datetime-local', max: '9999-12-31T23:59' }), 'occurred_at')),
  ];
}

function startEdit(app, m) {
  app.setEditing({ base: m, draft: draftOf(m), dirty: false, latest: null, error: '' });
  $('#edit-title')?.focus();
}

function editForm(app, m) {
  const e = app.ui.editing;
  const base = e.latest || e.base;
  const save = h('button', { class: 'btn go1', type: 'submit', disabled: app.ui.busy }, `Save as version ${base.version + 1}`);
  const submit = async (ev) => {
    ev.preventDefault();
    if (app.ui.busy) return;
    const changed = changedFrom(base, e.draft);
    const problem = !e.draft.title.trim() || !e.draft.body.trim() ? 'Title and text can’t be empty.' : !changed.length ? 'Nothing has changed, so there is nothing to save.' : '';
    if (problem) { e.error = problem; app.repaint(); $('.doc .chat-error')?.scrollIntoView({ block: 'nearest' }); return; }
    app.ui.busy = true;
    save.disabled = true;
    save.textContent = 'Saving…';
    try {
      const saved = await updateMemory(m.id, { expected_version: base.version, ...Object.fromEntries(changed.map((k) => [k, sent(k, e.draft[k])])) });
      app.ui.busy = false;
      toast(`Saved as version ${saved.version}.`);
      app.showSaved(saved);
      return;
    } catch (err) {
      app.ui.busy = false;
      if (err instanceof ApiError && err.code === 'unauthenticated') return;
      e.error = errorText(err);
      e.unknown = err instanceof ApiError && err.code === 'outcome_unknown';
      if (err instanceof ApiError && (err.code === 'version_conflict' || e.unknown)) await rebase(app, m, e);
    }
    app.repaint();
    $('.doc .conflict, .doc .chat-error')?.scrollIntoView({ block: 'nearest' });
  };
  return [
    h('h1', { tabindex: -1 }, 'Edit this memory'),
    h('p', { class: 'state' }, 'Saving adds a new version, marked “Confirmed by you”. The old version is kept, and anything you approved before still applies to the old version only.'),
    e.latest && conflictNote(app, e),
    e.error && !e.latest && alertBox(e.error, e.unknown && button('Reload', async () => { await rebase(app, m, e); app.repaint(); }, 'bare')),
    e.error && e.latest && !e.conflicted && alertBox(e.error),
    h('form', { class: 'form', onsubmit: submit, novalidate: true }, fieldsOf(e.draft, () => { e.dirty = changedFrom(e.base, e.draft).length > 0; }),
      h('div', { class: 'form-actions' }, save, button('Cancel', () => app.setEditing(null), 'bare'))),
  ];
}

// Someone else's version won. Fields the owner did not touch follow it; touched ones are theirs to settle.
async function rebase(app, m, e) {
  let latest;
  try { latest = await getMemory(m.id); } catch (err) {
    e.error = `${e.error} The latest content couldn’t be loaded either. ${errorText(err)}`;
    return;
  }
  const from = e.latest || e.base;
  if (latest.version === from.version) {
    e.error = e.unknown ? 'After reloading, the memory is still at the same version, so that save didn’t go through. Your changes are still below, and you can save again.' : e.error;
    e.unknown = false;
    return;
  }
  const mine = changedFrom(from, e.draft);
  const theirs = draftOf(latest);
  e.saved = e.unknown && TEXTS.every((k) => theirs[k] === e.draft[k]);
  e.clash = mine.filter((k) => theirs[k] !== e.draft[k] && draftOf(from)[k] !== theirs[k]);
  for (const k of TEXTS) if (!mine.includes(k)) e.draft[k] = theirs[k];
  Object.assign(e, { latest, error: '', unknown: false, conflicted: true });
}

function conflictNote(app, e) {
  const l = e.latest;
  if (e.saved) {
    return h('div', { class: 'callout conflict', role: 'alert' }, h('p', {}, h('strong', {}, `The latest version, ${l.version}, matches what you wrote`), ', so it was most likely saved.'), button('See the latest', () => app.showSaved(l), 'go1'));
  }
  const shown = (k, v) => (k === 'kind' ? kindName(v) : !v ? '(empty)' : k === 'occurred_at' ? full(v) : v);
  const theirs = draftOf(l);
  return h('div', { class: 'callout conflict', role: 'alert' },
    h('p', {}, h('strong', {}, `This memory just got a version ${l.version}`), `, written by ${byAuthor(l.author)}. Your changes aren’t saved yet. They are still below.`),
    e.clash.length ? h('p', {}, 'You both changed these parts. Compare them and decide:') : h('p', {}, 'You changed different parts, so the other changes are already merged in below. Read it through before you save.'),
    e.clash.map((k) => h('div', { class: 'compare' },
      h('div', {}, h('small', {}, `Version ${l.version}: ${fieldNames([k])}`), h('p', { class: 'wrap clip' }, shown(k, theirs[k]))),
      h('div', {}, h('small', {}, `Yours: ${fieldNames([k])}`), h('p', { class: 'wrap clip' }, shown(k, e.draft[k]))),
      button(`Use the one from version ${l.version}`, () => { e.draft[k] = theirs[k]; e.clash = e.clash.filter((x) => x !== k); app.repaint(); }))),
    h('div', { class: 'form-actions' }, button('Discard my changes', () => app.showSaved(l), 'bare')));
}

export function openCreate(app) {
  const draft = { title: '', body: '', evidence: '', kind: 'fact', occurred_at: '' };
  const scopes = app.ui.scopes.map((s) => s.scope);
  const scope = h('input', { type: 'text', maxlength: 100, value: app.ui.filters.memory.scope || '', placeholder: 'For example, personal', list: 'scopes', autocapitalize: 'none', autocomplete: 'off', spellcheck: 'false' });
  const err = h('p', { class: 'err', role: 'alert' });
  const go = h('button', { class: 'btn go1', type: 'submit' }, 'Save');
  const started = () => scope.value !== '' && (draft.title || draft.body);
  sheet('Add a memory',
    h('p', {}, 'What you write yourself counts as “Confirmed by you” right away. It isn’t shared with anyone automatically.'),
    h('form', {
      class: 'form', novalidate: true, onsubmit: async (ev) => {
        ev.preventDefault();
        const where = scope.value.trim();
        err.textContent = !draft.title.trim() || !draft.body.trim() ? 'Title and text can’t be empty.'
          : !/^[a-z0-9:_/-]{1,100}$/.test(where) ? 'A category can only use lowercase letters, numbers and : _ / -, for example personal.' : '';
        if (err.textContent) return;
        go.disabled = true;
        whenDismissed(() => {});
        try {
          const m = await createMemory({ scope: where, kind: draft.kind, title: draft.title, body: draft.body, ...(draft.evidence ? { evidence: draft.evidence } : {}), ...(draft.occurred_at ? { occurred_at: fromLocal(draft.occurred_at) } : {}) });
          shutSheet();
          toast('Saved.');
          app.showCreated(m);
        } catch (e) {
          if (e instanceof ApiError && e.code === 'outcome_unknown') { writeFailed(app, e, 'saved'); return; }
          go.disabled = false;
          whenDismissed(null);
          err.textContent = errorText(e);
        }
      },
    }, fieldsOf(draft, () => {}), h('label', {}, 'Category (lowercase letters, numbers and : _ / -)', scope), h('datalist', { id: 'scopes' }, scopes.map((s) => h('option', { value: s }))),
    err, ends(button('Cancel', shutSheet), go)));
  whenDismissed(() => { if (!started()) shutSheet(); else err.textContent = 'This isn’t saved yet. To discard it, choose Cancel.'; });
  $('#sheet #edit-title').focus();
}

/* ---------- a request ---------- */
function paintRequest(app, r) {
  return [
    h('h1', { tabindex: -1 }, requestTitle(r)),
    h('p', { class: 'state un' }, r.preview ? 'Waiting for you. It gets no content until you approve.' : 'Waiting for you to deny it. It gets no content.'),
    !r.preview && alertBox({
      recipient_not_declared: `Nobody is declared as the recipient behind ${r.agent_name}, so you can’t approve this request. You can only deny it. Declare a recipient in the command line, and then ${r.agent_name} has to ask again.`,
      recipient_changed: `You declared another recipient for ${r.agent_name} after it asked, so you can’t approve this request. You can only deny it. ${r.agent_name} has to ask again.`,
      upgrade: `This request is from before the upgrade, so you can’t approve it. You can only deny it. ${r.agent_name} has to ask again.`,
    }[r.cannot_approve] || 'This memory doesn’t exist or was deleted, so you can’t approve this request. You can only deny it.'),
    r.preview && oldVersionNote(r.preview),
    r.preview ? previewFacts(r.preview, r.agent) : props([['Purpose', purposeName(r.purpose)], ['Wants to see', fieldNames(r.fields)]]),
    props([['Asked', full(r.created_at)], r.preview && ['Memory', itemLink(app, r.memory_id, null, 'Open this memory')]]),
  ];
}
function openDeny(app, r) {
  confirmSheet(app, {
    title: 'Deny this request?', body: h('p', {}, `${r.agent_name} won’t get the content. The denial is recorded in Activity.`), yes: 'Deny', what: 'denied',
    act: () => denyGrantRequest(r.id), then: () => { toast('Denied.'); app.leaveRequest(); },
  });
}

/* ---------- a grant ---------- */
function paintGrant(app, g) {
  const line = {
    active: g.gives_access ? `Active. It expires ${when(g.expires_at)}.` : whyNoAccess(g), expired: `This expired ${when(g.expires_at)} and no longer allows anything.`,
    revoked: `You stopped this ${when(g.revoked_at)}. That ended new access. What the agent had already received stays with it.`, imported_inactive: 'This came in with imported data. You never approved it, so it has no effect.',
  }[g.effective_state];
  return [
    h('h1', { tabindex: -1 }, grantTitle(g)),
    h('div', { class: 'kindline' }, grantBadge(g)),
    line && h('p', { class: 'state' }, line),
    props([
      ['Shared with', receiver(g, g.agent)],
      ['Memory', g.memory_title ? itemLink(app, g.memory_id, g.version, `${quote(g.memory_title)}, version ${g.version}`) : 'Deleted'],
      ['Includes', fieldNames(g.fields)],
      ['Purpose', purposeName(g.purpose)],
      ['Approved', g.approved_at ? full(g.approved_at) : 'Never'],
      ['Valid', `${full(g.not_before)} to ${when(g.expires_at).replace(/^on /, '')}`],
    ]),
    h('p', { class: 'foot' }, isProvider(g.recipient) ? 'This only covers sending it to the model. The agent reading it needs a separate approval.' : 'This only covers the agent reading it. Sending it to the model behind it needs a separate approval.'),
  ];
}

/* ---------- an access record ---------- */
// The record has only the number of the proposal. The page looks up what it was called.
export const proposalName = (app, a) => { const p = app.ui.names.get(a.proposal_id); return p ? `${quote(p.title)}, proposed by ${p.agent_name}` : ''; };
function paintAudit(app, a) {
  return [
    h('h1', { tabindex: -1 }, auditTitle(a)),
    h('div', { class: 'kindline' }, resultBadge(a.result)),
    a.claimed_actor_id && h('div', { class: 'callout danger', role: 'note' }, h('p', {}, h('strong', {}, 'Someone may be posing as an agent.'), ' A program showed an agent’s credential but couldn’t prove it is that agent. The credential may have leaked, and we recommend replacing it.')),
    a.result === 'released' && h('p', { class: 'state' }, 'The content was sent, but we can’t guarantee it was received.'),
    props([
      ['Time', full(a.occurred_at)],
      ['Reason', reasonName(a.reason)],
      a.proposal_id && ['Proposal', proposalName(app, a) || 'It was deleted, or its name couldn’t be loaded. ', ' ', itemLink(app, a.proposal_id, null, 'Open the proposal')],
      a.memory_id && ['Memory', itemLink(app, a.memory_id, a.version, a.version ? `Open version ${a.version}` : 'Open this memory')],
      a.recipient && [a.action.startsWith('agent.') ? 'Agent' : 'Shared with', receiver(a)],
      a.purpose && ['Purpose', purposeName(a.purpose)],
      a.grant_id && ['Based on', itemLink(app, a.grant_id, null, 'Open the permission')],
    ]),
    h('details', { class: 'raw' }, h('summary', {}, 'Original record'), props([
      ['Number', String(a.seq ?? '')], ['Action', a.action], ['Result', a.result], ['Reason code', a.reason], ['Request', a.request_id], a.actor_id && ['Identity', a.actor_id], a.claimed_actor_id && ['Claimed identity', a.claimed_actor_id],
    ])),
    h('p', { class: 'foot' }, 'Activity can’t be changed or deleted. It never contains what a memory says.'),
  ];
}
