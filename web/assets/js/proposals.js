// Reviewing what an agent proposes. Everything an agent wrote stays inside a box that says so.
// A decision counts only for what was shown, and nothing here sends one twice.
import { $, count, diffParts, full, h, hasHidden, icon, visible, when } from './dom.js';
import { ApiError, approveProposal, errorText, rejectProposal } from './api.js';
import { alertBox, button, ends, sheet, shutSheet, toast, whenDismissed } from './ui.js';
import { STATUSES, STOPS, isProvider, kindName, listed, nameIn, proposalBadge, quote } from './words.js';
import { changedFrom, draftOf, fieldsOf, itemLink, props, sent } from './detail.js';
import { openShare } from './share.js';

const NAMES = { title: 'Title', body: 'Text', kind: 'Type', evidence: 'Source', occurred_at: 'Happened' };
const is = (e, code) => e instanceof ApiError && e.code === code;
const lower = (s) => s.charAt(0).toLowerCase() + s.slice(1);
const shown = (k, v) => (v == null || v === '' ? (k === 'title' ? '(no title)' : 'Not stated') : k === 'kind' ? kindName(v) : k === 'occurred_at' ? visible(full(v)) : visible(v));

export function proposalActions(app, p) {
  if (p.state !== 'pending') return [];
  return [
    { label: 'Approve', icon: 'check', main: true, run: () => openApprove(app, p) },
    { label: 'Correct first', icon: 'edit', run: () => startCorrection(app, p) },
    { label: 'Reject', icon: 'close', run: () => openReject(app, p) },
  ];
}

/* ---------- what is shown ---------- */
export function paintProposal(app, p) {
  const waiting = p.state === 'pending';
  const typed = app.ui.editing;
  if (waiting && typed) return correctionForm(app, p, typed);
  return [
    h('h1', { tabindex: -1 }, `${p.agent_name} wants to ${p.target_memory_id ? 'change' : 'add'} a memory`),
    h('div', { class: 'kindline' }, proposalBadge(p), h('span', { class: 'pill-tag' }, p.scope)),
    noteOf(app, p),
    h('p', { class: waiting ? 'state un' : 'state' }, waiting ? 'This is not a memory yet. Until you approve it, it can’t be found, shared or exported.' : decisionOf(p)),
    !waiting && p.result_memory_id && h('p', { class: 'aside' }, itemLink(app, p.result_memory_id, p.result_version, 'Open the memory')),
    !waiting && typed && leftOver(app, p, typed),
    waiting && concerns(app, p),
    waiting && stillShared(p),
    theText(p),
    props([['Proposed by', p.agent_name], ['Proposed', full(p.created_at)], ['Category', p.scope]]),
  ];
}

const decisionOf = (p) => ({
  approved: `You approved this as it was proposed, ${when(p.decided_at)}. It became version ${p.result_version} of a memory.`,
  corrected: `You approved this with your own changes, ${when(p.decided_at)}. Your text became version ${p.result_version} of a memory. Below is what ${p.agent_name} had written.`,
  rejected: `You rejected this ${when(p.decided_at)}. No memory was made or changed.`,
}[p.state] || `This was decided: ${p.state}.`);

const noteOf = (app, p) => app.ui.note?.id === p.id && h('div', { class: 'callout strong', role: 'alert', tabindex: -1, id: 'note' }, h('p', {}, app.ui.note.text));

function theText(p) {
  const now = p.state === 'pending' ? p.current : null;
  return [
    now ? h('section', { class: 'sec', 'aria-label': 'What would change' }, h('h2', {}, 'What would change'),
      sideBySide(now, p, `Now, version ${now.version}`, `Proposed by ${p.agent_name}`)) : written(p),
    hasHidden(p.title, p.body, p.evidence) && h('p', { class: 'tip' }, 'This text has hidden characters that you normally wouldn’t see. They are shown as codes, such as [U+202E].'),
  ];
}

// The agent's own words, marked as such on all sides.
const written = (p) => h('section', { class: 'agent-text', 'aria-label': `Written by ${p.agent_name}` },
  h('h2', {}, icon('agent', 's'), `Written by ${p.agent_name}`),
  h('p', { class: 'wrap agent-title', dir: 'auto' }, shown('title', p.title)),
  h('p', { class: 'wrap', dir: 'auto' }, visible(p.body)),
  h('dl', { class: 'props' }, ['kind', 'evidence', 'occurred_at'].map((k) => h('div', {}, h('dt', {}, NAMES[k]), h('dd', { class: 'wrap', dir: 'auto' }, shown(k, p[k]))))));

function sideBySide(was, will, left, right) {
  const parts = ['title', 'body', 'kind', 'evidence', 'occurred_at'].map((k) => {
    const a = shown(k, was[k]), b = shown(k, will[k]);
    if (a === b) return h('div', { class: 'same' }, h('small', {}, `${NAMES[k]}: no change`), h('p', { class: 'wrap', dir: 'auto' }, a));
    const empty = [was[k], will[k]].some((v) => v == null || v === '');
    const diff = empty ? null : diffParts(a, b, 4e6);
    const side = (drop, all) => (diff ? diff.filter((d) => d.op !== drop).map((d) => (d.op === 'same' ? d.text : h(d.op, {}, d.text))) : all);
    return h('div', { class: 'compare' },
      h('div', {}, h('small', {}, `${left}: ${lower(NAMES[k])}`), h('p', { class: 'wrap', dir: 'auto' }, side('ins', a))),
      h('div', { class: 'proposed' }, h('small', {}, `${right}: ${lower(NAMES[k])}`), h('p', { class: 'wrap', dir: 'auto' }, side('del', b))),
      !diff && !empty && h('p', { class: 'tip' }, 'This is too long to mark the differences.'));
  });
  return h('div', { class: 'versus' }, h('p', { class: 'tip' }, 'What goes is ', h('del', {}, 'crossed out'), ', what comes is ', h('ins', {}, 'underlined'), '.'), parts);
}

/* ---------- conflicts, in plain words ---------- */
function concerns(app, p) {
  if (!p.conflicts.length) return null;
  const said = (status) => (status ? `, ${lower(nameIn(STATUSES, status))}` : '');
  const line = {
    newer_version: (c) => [h('p', {}, h('strong', {}, 'The memory has changed since then.'), ` ${p.agent_name} had read version ${p.base_version}. It is now at version ${c.version}${said(c.status)}. If you approve, this text replaces version ${c.version} as the newest. Anything that only version ${c.version} says would then be missing from it.`),
      itemLink(app, c.memory_id, c.version, `Open version ${c.version}`)],
    same_title: (c) => [h('p', {}, h('strong', {}, 'You already have a memory with this title.'), ` ${quote(c.title)} is at version ${c.version}${said(c.status)}. When you approve, you choose whether this becomes a second memory or the next version of that one.`),
      p.same?.[c.memory_id] && h('details', { class: 'raw' }, h('summary', {}, 'Compare the two'), sideBySide(p.same[c.memory_id], p, `Now, version ${c.version}`, `Proposed by ${p.agent_name}`)),
      itemLink(app, c.memory_id, c.version, 'Open that memory')],
    other_proposal: (c) => [h('p', {}, h('strong', {}, 'Another proposal is about the same thing.'), ` ${c.agent_name === p.agent_name ? `${p.agent_name} also` : c.agent_name} proposes ${quote(c.title)}. It keeps waiting, whatever you decide here.`),
      itemLink(app, c.proposal_id, null, 'Open the other proposal')],
  };
  return h('section', { class: 'callout strong conflicts', 'aria-label': 'Look at this first' },
    p.conflicts.map((c) => h('div', { class: 'old-grant', 'data-conflict': c.type }, line[c.type]?.(c) ?? h('p', {}, `Hearth reports: ${c.type} (${quote(c.title)}).`))));
}

// Who holds approvals for earlier versions, and whether they give anything at present.
function holders(grants) {
  const by = new Map();
  for (const g of [...grants].sort((a, b) => Number(b.gives_access) - Number(a.gives_access))) {
    const key = `${g.agent_id} ${g.gives_access}`; // what gives nothing now must not look like access, or lend its later end to it
    by.set(key, [...(by.get(key) || []), g]);
  }
  return [...by.values()].map((gs) => {
    const others = gs.filter((g) => g.action === 'disclose' && isProvider(g.recipient)).map((g) => g.recipient_name || g.recipient.slice(9));
    return `${gs[0].agent_name}: version ${listed([...new Set(gs.map((g) => g.version))])}, ${count(gs.length, 'approval')}${others.length ? `, also for sending it to ${listed([...new Set(others)])}` : ''}. ${gs[0].gives_access ? `The last one expires ${when(gs.map((g) => g.expires_at).sort().pop())}.` : `${gs.length === 1 ? 'It gives' : 'They give'} no access at the moment.`}`;
  });
}
function stillShared(p) {
  if (!p.older_grants.length) return null;
  return h('section', { class: 'callout', 'aria-label': 'Approvals for older versions' },
    h('p', {}, h('strong', {}, 'There are approvals for older versions.'), ' They stay with the version you gave them for. If your decision makes a newer one, you also decide about these.'),
    holders(p.older_grants).map((t) => h('p', {}, t)));
}

/* ---------- correcting ---------- */
function startCorrection(app, p) {
  app.setEditing({ base: p, draft: draftOf(p), dirty: false, error: '' });
  $('#edit-title')?.focus();
}

function correctionForm(app, p, e) {
  const submit = (ev) => {
    ev.preventDefault();
    if (app.ui.busy) return;
    const changed = changedFrom(p, e.draft);
    e.error = !e.draft.title.trim() || !e.draft.body.trim() ? 'Title and text can’t be empty.' : !changed.length ? 'You haven’t changed anything. To take it as it is, choose Cancel and then Approve.' : '';
    if (e.error) { app.repaint(); $('.doc .chat-error')?.scrollIntoView({ block: 'nearest' }); return; }
    openApprove(app, p, Object.fromEntries(changed.map((k) => [k, sent(k, e.draft[k])])));
  };
  return [
    h('h1', { tabindex: -1 }, 'Correct this proposal'),
    h('p', { class: 'state' }, `What you save is your own text, confirmed by you. What ${p.agent_name} wrote is kept with the proposal.`),
    noteOf(app, p),
    concerns(app, p),
    stillShared(p),
    e.error && alertBox(e.error),
    h('form', { class: 'form', onsubmit: submit, novalidate: true }, fieldsOf(e.draft, () => { e.dirty = changedFrom(p, e.draft).length > 0; }),
      p.occurred_at && !draftOf(p).occurred_at && h('p', { class: 'tip' }, `${p.agent_name} gave a time that this field can’t show: ${visible(p.occurred_at)}. It is kept unless you enter another.`),
      h('div', { class: 'form-actions' }, h('button', { class: 'btn go1', type: 'submit', disabled: !app.canWrite() }, 'Next: check and approve'), button('Cancel', () => app.setEditing(null), 'bare'))),
    h('details', { class: 'raw' }, h('summary', {}, `What ${p.agent_name} wrote`), theText(p)),
  ];
}

// Decided elsewhere while the owner was typing. Their words are not thrown away for them.
const leftOver = (app, p, e) => h('section', { class: 'callout strong', 'aria-label': 'Your unsaved text' },
  h('p', {}, h('strong', {}, 'What you typed was not saved.'), ' Copy it if you still need it.'),
  h('div', { class: 'confirm-quote mine-text' }, changedFrom(e.base, e.draft).map((k) => h('div', {}, h('small', {}, `Yours: ${lower(NAMES[k])}`), h('p', { class: 'wrap' }, shown(k, e.draft[k]))))),
  button('Discard my text', () => app.setEditing(null)));

/* ---------- approving ---------- */
function openApprove(app, p, correction = null) {
  const text = { ...p, ...correction };
  const twins = p.target_memory_id ? [] : p.conflicts.filter((c) => c.type === 'same_title');
  let becomes = p.target_memory_id || (twins.length ? null : ''); // '' is a new memory, null is not chosen yet
  let older = null;
  const row = (k, ...v) => h('div', {}, h('dt', {}, k), h('dd', {}, v));
  const err = h('p', { class: 'err', role: 'alert' });
  const slot = h('div', { class: 'facts-more' });
  const choice = (name, legend, options, pick) => h('fieldset', { class: 'choice' }, h('legend', {}, legend),
    options.map(([value, label]) => h('label', {}, h('input', { type: 'radio', name, value, onchange: () => { err.textContent = ''; pick(value); } }), h('span', {}, label))));
  const affected = () => (becomes ? p.older_grants.filter((g) => g.memory_id === becomes) : []);
  const paintOlder = () => {
    older = null;
    const mine = affected();
    const rest = becomes === null ? [] : p.older_grants.filter((g) => !mine.includes(g));
    slot.replaceChildren(h('dl', { class: 'facts' },
      mine.length > 0 && row('Older versions', holders(mine).map((t) => h('p', { class: 'mine' }, t)),
        choice('older', 'What about these approvals?', [['stop', `Stop them. ${STOPS}`], ['keep', !mine.some((g) => g.gives_access) ? 'Keep them as they are. They give no access at the moment.' : 'Keep them. Whoever has access to the older version keeps it, but gets none to this one.']], (v) => { older = v; })),
      rest.length > 0 && row('Not touched', h('p', { class: 'mine' }, `${count(rest.length, 'approval')} for ${becomes ? 'another memory' : 'the memory that already has this title'} ${rest.length === 1 ? 'stays' : 'stay'} as ${rest.length === 1 ? 'it is' : 'they are'}.`))));
  };
  const target = p.current;
  const yes = button('Approve', () => {
    err.textContent = becomes === null ? 'First choose what this should become.' : affected().length && !older ? 'First choose what happens to the approvals for older versions.' : '';
    if (err.textContent) { $(`#sheet input[name=${becomes === null ? 'becomes' : 'older'}]`).focus(); return; }
    yes.disabled = no.disabled = true;
    yes.textContent = 'Approving…';
    for (const x of d.querySelectorAll('input')) x.disabled = true;
    decide(app, p, {
      done: 'approved', wanted: correction ? 'corrected' : 'approved', box: yes, title: text.title, kept: older === 'keep',
      act: () => approveProposal(p.id, { digest: p.digest, revokeOlder: older === 'stop', correction, replaces: p.target_memory_id ? null : becomes || null }),
    });
  }, 'yes');
  const no = button('Not now', shutSheet, 'no');
  const d = sheet(correction ? 'Approve this with your changes?' : 'Approve this as it is proposed?',
    h('p', { class: 'outcome' }, h('strong', {}, 'It becomes a memory confirmed by you, and it is shared with nobody.'), correction ? ` The text is then yours. What ${p.agent_name} wrote is kept with the proposal.` : ''),
    h('dl', { class: 'facts' },
      row('Becomes', twins.length ? choice('becomes', 'You already have a memory with this title. What should this become?',
        [...twins.map((c) => [c.memory_id, `The next version of ${quote(c.title)}. Version ${c.version} is kept as an earlier one.`]), ['', 'A new memory. You then have more than one with this title.']], (v) => { becomes = v; paintOlder(); })
        : target ? `Version ${target.version + 1} of ${quote(target.title)}. Version ${target.version} is kept as an earlier one.` : p.target_memory_id ? 'The next version of the memory it is about' : `A new memory in ${p.scope}`)),
    slot,
    h('div', { class: 'confirm-quote', tabindex: 0, 'aria-label': 'What will be saved' },
      h('b', {}, correction ? 'Your text' : `Written by ${p.agent_name}`),
      Object.keys(NAMES).map((k) => h('div', {}, h('small', {}, NAMES[k], correction && k in correction ? ', changed by you' : ''), h('p', { class: 'wrap', dir: 'auto' }, shown(k, text[k]))))),
    err, ends(no, yes));
  paintOlder();
  d.classList.add('official');
  d.prepend(h('header', {}, icon('hearth'), h('b', {}, 'Hearth is asking you'), h('span', {}, 'Only you can approve. An agent can’t answer for you.')));
}

function openReject(app, p) {
  const yes = button('Reject', () => {
    yes.disabled = no.disabled = true;
    yes.textContent = 'One moment…';
    decide(app, p, { done: 'rejected', wanted: 'rejected', box: yes, title: p.title, act: () => rejectProposal(p.id) });
  }, 'go1');
  const no = button('Keep it waiting', shutSheet);
  sheet('Reject this proposal?', h('p', {}, `No memory is made or changed. ${p.agent_name} isn’t told. What it wrote is kept with the proposal, marked as rejected.`),
    h('div', { class: 'confirm-quote' }, h('b', {}, `Written by ${p.agent_name}`), h('p', { class: 'wrap clip', dir: 'auto' }, shown('title', p.title))), ends(no, yes));
}

/* ---------- what came of it ---------- */
// Sends one decision, once. Every answer but a clear yes leads back to the proposal as it now stands.
async function decide(app, p, { done, wanted, act, box, title, kept }) {
  const here = () => box.isConnected && app.isOpen(p.id);
  whenDismissed(() => {});
  let answer;
  try {
    answer = await act();
  } catch (e) {
    if (is(e, 'unauthenticated')) return;
    if (!here()) { toast(`${quote(title)} may not have been ${done}. Open it again to check.`); app.afterDecision(); return; }
    if (is(e, 'outcome_unknown')) { await lookUp(app, p, { done, wanted, title, kept }); return; }
    if (is(e, 'conflict')) {
      await showAgain(app, p, `Something here changed while you were looking, so nothing was ${done}. This is how it stands now.${app.ui.editing ? ' Your text is still here.' : ''} Please look again.`);
    } else if (is(e, 'already_decided')) {
      await showAgain(app, p, 'This was already decided, so nothing was done now. Below is what was decided.');
    } else {
      sheet(`It wasn’t ${done}`, h('p', {}, errorText(e)), ends(button('OK', shutSheet, 'go1')));
    }
    return;
  }
  if (!here()) { toast(`${quote(title)} was ${done}.`); app.afterDecision(); return; }
  settled(app, p, { ...answer, done, title, kept });
}

async function showAgain(app, p, text) {
  shutSheet();
  await app.reread(p.id, text);
  if (app.isOpen(p.id)) { const n = $('#note'); n?.scrollIntoView({ block: 'nearest' }); n?.focus({ preventScroll: true }); }
}

// No answer came. The state of the proposal says whether the decision arrived; it is never sent again.
async function lookUp(app, p, how) {
  shutSheet();
  const now = await app.reread(p.id, '');
  if (!app.isOpen(p.id)) return;
  if (!now) {
    sheet(`We can’t tell if it was ${how.done}`, h('p', {}, 'Your decision was sent, but no answer came back, and the proposal couldn’t be loaded either. Hearth won’t send it again by itself.'),
      ends(button('Close', shutSheet), button('Look again', () => lookUp(app, p, how), 'go1')));
  } else if (now.state === how.wanted) {
    settled(app, p, { ...how, state: now.state, memory_id: now.result_memory_id, version: now.result_version, late: true });
  } else if (now.state === 'pending') {
    await showAgain(app, p, `No answer came back, so Hearth looked: the proposal is still waiting, and your decision hasn’t arrived.${app.ui.editing ? ' Your text is still here.' : ''} It may still arrive. Nothing is sent again by itself. If you decide again, it can only count once.`);
  } else await showAgain(app, p, 'No answer came back, so Hearth looked: this was decided in another way. Below is what was decided.');
}

function settled(app, p, r) {
  app.ui.editing = app.ui.note = null;
  if (app.ui.detail?.id === p.id) app.ui.detail.state = r.state; // the owner's own doing, not news to them
  shutSheet();
  app.afterDecision();
  if (app.isOpen(p.id)) app.reopen();
  if (r.done === 'rejected') { toast('Rejected. No memory was made or changed.'); return; }
  const stopped = r.revoked_grants?.length;
  sheet('It is a memory now',
    h('p', {}, r.late ? 'No answer came back at first, but your approval did arrive. ' : '', `${quote(r.title)} is confirmed by you. It is version ${r.version}, and this version is shared with nobody.`),
    stopped > 0 && h('p', {}, `${count(stopped, 'approval')} for older versions stopped. ${STOPS}`),
    r.kept && h('p', {}, 'The approvals for older versions go on as before. You can stop them on the memory at any time.'),
    h('div', { class: 'ends stacked' },
      button('Share this version with an agent', () => openShare(app, { id: r.memory_id, title: r.title, version: r.version }), 'go1'),
      button('Open the memory', () => { shutSheet(); app.select(r.memory_id); }),
      button('Done', shutSheet, 'bare')));
}
