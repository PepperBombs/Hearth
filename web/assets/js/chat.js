// Talking with Ember. A turn belongs to its conversation and keeps running while the owner looks
// at other pages; closing the tab or signing out ends it.
import { $, brief, count, h, icon } from './dom.js';
import { ApiError, cancelConversation, createConversation, deleteConversation, errorText, getConversation, listConversations, sendMessage } from './api.js';
import { alertBox, button, ends, errorPanel, iconBtn, loadingPanel, say, sheet, shutSheet, toast, whenDismissed } from './ui.js';
import { statusBadge } from './words.js';

const LIMIT = 4000;
const NEW = 'new';
const fresh = () => ({
  list: [], listLoading: false, listError: null, id: null, conv: null, loading: false, error: null,
  turn: null, note: null, draft: '', sending: false,
});
let ui = fresh();
let mount = null;
let listRun = 0;
let convRun = 0;
let ticking = null;
let core = null;

const is = (e, code) => e instanceof ApiError && e.code === code;
const status = () => mount?.ctx.status;
const emberDown = () => status()?.ember.available === false;
const noModel = () => ['missing', 'unavailable'].includes(status()?.model.state);
const myTurn = () => (ui.turn && ui.turn.id === ui.id ? ui.turn : null);
const busyElsewhere = () => ui.conv?.busy && !myTurn();
const canAsk = () => Boolean(mount?.ctx.online) && !status()?.lost && !emberDown() && !noModel() && !ui.turn && !ui.sending && !busyElsewhere();

/* ---------- entering and leaving ---------- */
export function leaveChat() {
  mount = null;
  listRun++;
  convRun++;
  clearInterval(ticking);
  ui.conv = null; // re-read on return: access may have changed meanwhile
}
export function resetChat() {
  ui.turn?.abort.abort();
  leaveChat();
  ui = fresh();
}

export function renderChat(view, ctx) {
  view.classList.add('chat');
  const rows = h('div', { class: 'scroll' });
  const side = h('aside', { class: 'chat-side', 'aria-label': 'Chat list' },
    h('div', { class: 'head' }, h('h2', { class: 'side-title' }, 'Chats'), h('span', { class: 'push' }), iconBtn('plus', 'New chat', () => go(NEW))), rows);
  const head = h('div', { class: 'head' });
  const log = h('div', { class: 'scroll log', id: 'log', tabindex: 0, role: 'region', 'aria-label': 'Messages' });
  const dock = h('div', { class: 'chat-dock' });
  const input = h('textarea', {
    id: 'chat-input', rows: 1, maxlength: LIMIT, 'aria-label': 'Message Ember', value: ui.draft, enterkeyhint: 'send',
    oninput: () => { ui.draft = input.value; paintComposer(); },
    onkeydown: (e) => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); ask(); } },
  });
  const send = h('button', { class: 'send', type: 'submit', 'aria-label': 'Send', title: 'Send' }, icon('up'));
  view.append(h('div', { class: 'chat-shell' }, side, h('div', { class: 'log-wrap' }, head, log,
    h('div', { class: 'talk', onmousedown: keepFocus }, dock, h('form', { class: 'composer', onsubmit: (e) => { e.preventDefault(); ask(); } }, input, send)))));
  mount = { ctx, view, rows, head, log, dock, input, send };
  core = status()?.core.available;
  ticking = setInterval(tick, 1000);
  loadList();
  openRoute(ctx.route.id);
}
// On a phone the bottom bar returns when the input loses focus and moves these buttons away from
// under the pointer before the click counts.
function keepFocus(e) { if (e.target.closest('button')) e.preventDefault(); }
export function routeChat(id) { openRoute(id); }

function openRoute(id) {
  convRun++; // what is still on its way belongs to the chat before
  ui.note = null;
  ui.error = null;
  ui.conv = null;
  ui.id = id || ui.turn?.id || null;
  if (ui.id) history.replaceState(history.state, '', hashOf(ui.id));
  paint();
  if (ui.id && ui.id !== NEW) loadConversation();
}
const hashOf = (id) => `#/chat/${encodeURIComponent(id)}`;
function go(id) {
  if (id === ui.id) { if (id === NEW) mount?.input.focus(); return; }
  history.pushState({ inside: true }, '', hashOf(id));
  openRoute(id);
  if (id === NEW) mount.input.focus();
}

export function statusChat() {
  if (!mount) return;
  const now = status()?.core.available;
  const changed = now !== core;
  core = now;
  if (ui.error && !emberDown() && mount.ctx.online) { loadList(); loadConversation(); return; }
  // What may be shown depends on the core, so ask again when it stops or comes back.
  if (changed && ui.id && ui.id !== NEW && !myTurn()) { loadConversation(); return; }
  paintDock();
  paintComposer();
}

/* ---------- reading ---------- */
async function loadList() {
  const mine = ++listRun;
  ui.listLoading = true;
  ui.listError = null;
  paintSide();
  try {
    const list = await listConversations();
    if (mine !== listRun) return;
    ui.list = list;
    if (!ui.id) {
      ui.id = list[0]?.id || NEW;
      history.replaceState(history.state, '', hashOf(ui.id));
      if (ui.id !== NEW) loadConversation();
    }
  } catch (e) {
    if (mine !== listRun || is(e, 'unauthenticated')) return;
    ui.list = [];
    ui.listError = e;
    if (!ui.id) ui.error = e;
  }
  ui.listLoading = false;
  paint();
}

// The server decides afresh what may still be shown, so its answer replaces everything on screen.
async function loadConversation() {
  const { id } = ui;
  if (!mount || !id || id === NEW) return;
  const mine = ++convRun;
  ui.loading = true;
  paintLog();
  try {
    const conv = await getConversation(id);
    if (mine !== convRun) return;
    ui.conv = conv;
    ui.error = null;
  } catch (e) {
    if (mine !== convRun || is(e, 'unauthenticated')) return;
    ui.conv = null;
    ui.error = e;
  }
  ui.loading = false;
  paint();
}

// Loading belongs to the chat as it was read. Read again, or another chat, it starts out idle.
async function loadOlder() {
  const { conv } = ui;
  if (!conv?.before || conv.loadingOlder) return;
  const mine = convRun;
  conv.loadingOlder = true;
  paintLog();
  try {
    const page = await getConversation(conv.id, conv.before);
    if (mine === convRun && ui.conv === conv) { // otherwise the chat is being read again, and that answer counts
      const known = new Set(conv.messages.map((m) => m.id));
      const added = page.messages.filter((m) => !known.has(m.id));
      conv.messages.unshift(...added);
      conv.before = page.before;
      say(`${count(added.length, 'earlier message')} added`);
    }
  } catch (e) {
    if (is(e, 'unauthenticated')) return;
    if (ui.conv === conv) toast(errorText(e));
  } finally { conv.loadingOlder = false; }
  if (!mount || ui.conv !== conv) return;
  const from = mount.log.scrollHeight - mount.log.scrollTop;
  paintLog({ keep: true });
  mount.log.scrollTop = mount.log.scrollHeight - from;
}

/* ---------- one turn ---------- */
async function ask() {
  const text = ui.draft.trim();
  if (!text || !canAsk()) return;
  ui.id ||= NEW; // the list, which would choose a chat, may still be on its way
  ui.sending = true;
  ui.note = null;
  paintDock();
  paintComposer();
  let id = ui.id;
  try {
    if (id === NEW) {
      const made = await createConversation();
      id = made.id;
      ui.list.unshift(made);
      if (mount) loadList(); // a list still on its way was read before this chat existed
      if (ui.id === NEW) {
        ui.id = id;
        ui.conv = made;
        if (mount) history.replaceState(history.state, '', hashOf(id));
      }
    }
  } catch (e) {
    ui.sending = false;
    if (is(e, 'unauthenticated')) return;
    ui.note = { id, text: is(e, 'outcome_unknown') ? 'No result came back, so we don’t know if the new chat was created. What you wrote is still here. Reload before you send it.' : `Not sent. ${errorText(e)}`, reload: true };
    paint();
    return;
  }
  const turn = { id, asked: text, status: '', since: Date.now(), tools: new Map(), text: '', started: Date.now(), abort: new AbortController(), cancelling: false, running: false };
  ui.turn = turn;
  ui.sending = false;
  ui.draft = '';
  if (mount) mount.input.value = '';
  paint();
  toEnd();
  let failure = null;
  let final = null;
  try {
    final = await sendMessage(id, text, {
      signal: turn.abort.signal,
      onStart: () => { turn.running = true; },
      on: (event, data) => {
        if (ui.turn !== turn) return;
        if (event === 'status') { turn.status = String(data.status || ''); turn.since = Date.now(); say(progress(turn)); }
        else if (event === 'tool_call') turn.tools.set(data.call_id, data);
        else if (event === 'delta' && typeof data.text === 'string') turn.text += data.text;
        if (event === 'delta' && mount?.live?.isConnected && myTurn()) { mount.live.textContent = turn.text; toEnd(true); } else { paintDock(); if (event === 'delta') paintLog(); }
      },
    });
  } catch (e) { failure = e; }
  if (ui.turn !== turn) return; // signed out meanwhile
  ui.turn = null;
  const here = mount && ui.id === id;
  if (final) {
    // The final message replaces whatever was shown, including text that is now withheld.
    if (here && ui.conv) {
      if (!asked(ui.conv.messages, turn)) ui.conv.messages.push({ id: '', role: 'user', text });
      ui.conv.messages.push(final);
      ui.conv.busy = false;
    }
    paint();
    say(final.withheld ? 'Ember’s answer can’t be shown' : 'Ember has answered');
    if (here) { toEnd(true); loadConversation(); }
    else toast('Ember has answered. See Chat.');
    loadList();
    return;
  }
  if (is(failure, 'unauthenticated')) return;
  await afterFailure(turn, failure);
}

const asked = (messages, turn) => messages.slice(-2).some((m) => m.role === 'user' && m.text === turn.asked);

// Unfinished text is dropped. What the server kept is the truth, and nothing is sent again.
async function afterFailure(turn, e) {
  const cancelled = turn.cancelling || e?.name === 'AbortError';
  let kept = turn.running;
  if (!turn.running && is(e, 'outcome_unknown')) {
    try { kept = asked((await getConversation(turn.id)).messages, turn); } catch { kept = null; }
  }
  if (kept !== true && !ui.draft) {
    ui.draft = turn.asked;
    if (mount) mount.input.value = ui.draft;
  }
  const text = cancelled ? 'Stopped.'
    : kept === null ? 'We can’t tell if your message was sent. It is still in the box below. Reload before you decide what to do.'
      : !kept ? `Not sent. ${errorText(e)} What you wrote is still in the box below.` : `Ember didn’t finish. ${errorText(e)} The unfinished answer isn’t kept.`;
  ui.note = { id: turn.id, text, calm: cancelled };
  if (mount && ui.id === turn.id) await loadConversation(); else paint();
  if (mount) mount.ctx.refreshStatus();
  loadList();
}

async function stop() {
  const turn = myTurn();
  const id = ui.id;
  if (turn) {
    if (turn.cancelling) return;
    turn.cancelling = true;
    paintDock();
  }
  try { await cancelConversation(id); } catch (e) { if (!turn && !is(e, 'unauthenticated')) toast(errorText(e)); }
  if (!turn) { loadConversation(); return; }
  // Normally `done` follows with what was kept. If it does not come, end the turn here.
  setTimeout(() => { if (ui.turn === turn) turn.abort.abort(); }, 5000);
}

// Until the end it is not told whether anything was found, so the wait is explained after any search.
const searched = (turn) => [...turn.tools.values()].some((t) => t.state === 'finished');
// These steps take a moment. The model takes much longer, and that is no sign of a problem.
const asksCore = (turn) => turn.status === 'searching' || turn.status === 'checking';
function progress(turn) {
  if (turn.cancelling) return 'Stopping';
  return {
    '': 'Contacting Ember', queued: 'Waiting in line', loading_model: 'Loading the model', searching: 'Searching the memories you shared',
    generating: searched(turn) && !turn.text ? 'Writing, then checking permissions' : 'Writing the answer', checking: 'Checking permissions',
  }[turn.status] || 'Working';
}
// One short line at most: on a small phone the panel must leave the chat visible.
function explain(turn, seconds) {
  const failed = [...turn.tools.values()].find((t) => t.state === 'failed');
  if (failed) return failed.error === 'core_unavailable' ? 'The search failed: the data service isn’t responding.' : 'The search failed this time.';
  if (status()?.core.available === false && (asksCore(turn) || searched(turn))) return 'This needs the data service, which isn’t responding.';
  if (turn.text) return '';
  if (searched(turn)) return 'An answer based on memories appears all at once.';
  return seconds >= 8 ? 'The model runs on this computer, so this takes a while.' : '';
}

const elapsed = (s) => (s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${s % 60} s`);
let polling = 0;
function tick() {
  const turn = myTurn();
  if (turn) {
    const s = Math.floor((Date.now() - turn.started) / 1000);
    if (s === 8) paintDock();
    if (asksCore(turn) && Date.now() - turn.since > 3000) { turn.since = Infinity; mount.ctx.refreshStatus(); }
    const el = $('.elapsed', mount.dock);
    if (el) el.textContent = elapsed(s);
  } else if (busyElsewhere() && !ui.loading && ++polling % 5 === 0) loadConversation();
}

/* ---------- painting ---------- */
function paint() { if (mount) { paintSide(); paintHead(); paintLog(); paintDock(); paintComposer(); } }

function convLink(c) {
  const busy = c.busy || ui.turn?.id === c.id;
  return h('div', { class: 'conv-item', 'aria-current': c.id === ui.id ? 'true' : null },
    h('a', { href: hashOf(c.id), 'aria-current': c.id === ui.id ? 'true' : null, onclick: (e) => { if (e.ctrlKey || e.metaKey || e.shiftKey || e.button) return; e.preventDefault(); e.stopPropagation(); shutSheet(); go(c.id); } },
      h('span', { class: 'cut' }, c.title), h('small', {}, busy ? 'Answering' : brief(c.updated_at))));
}
function convRows() {
  if (ui.listError) return h('div', { class: 'blank' }, h('p', {}, errorText(ui.listError)), button('Try again', loadList));
  if (!ui.list.length) return ui.listLoading ? loadingPanel() : h('div', { class: 'blank' }, h('p', {}, 'No chats yet.'));
  return h('div', { class: 'conv-list' }, ui.list.map(convLink));
}
function paintSide() { mount?.rows.replaceChildren(convRows()); }

function paintHead() {
  const title = ui.id === NEW || !ui.id ? 'New chat' : ui.conv?.title || ui.list.find((c) => c.id === ui.id)?.title || 'Chat';
  const known = ui.id && ui.id !== NEW && !(ui.error && is(ui.error, 'not_found'));
  mount.head.replaceChildren(
    iconBtn('menu', 'Open menu', mount.ctx.openDrawer, { class: 'icon hand' }),
    h('div', { class: 'who' }, h('h1', { tabindex: -1 }, title), h('small', { class: 'who-sub' }, 'Sees only what you share')),
    iconBtn('side', 'All chats', () => sheet('All chats', convRows(), ends(button('Close', shutSheet), button('New chat', () => { shutSheet(); go(NEW); }, 'go1'))), { class: 'icon conv-toggle' }),
    known ? iconBtn('trash', 'Delete this chat', remove) : '');
}

function paintLog({ keep = false } = {}) {
  if (!mount) return;
  const { log } = mount;
  const near = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
  const top = log.scrollTop;
  const turn = myTurn();
  const out = [];
  mount.live = null;
  if (ui.error && !turn) {
    const gone = is(ui.error, 'not_found');
    out.push(errorPanel({
      title: gone ? 'This chat was deleted' : is(ui.error, 'ember_unavailable') ? 'Ember isn’t running' : 'Couldn’t load the chat',
      detail: gone ? 'Choose another one from the list, or start a new chat.' : `${errorText(ui.error)}${is(ui.error, 'ember_unavailable') ? ' Your earlier chats will be back once it runs again.' : ''}`,
      retry: gone ? null : () => { mount.ctx.refreshStatus(); loadList(); loadConversation(); },
    }));
  } else if (!ui.conv && !turn && ui.id !== NEW) out.push(loadingPanel('Loading the chat…'));
  else {
    const messages = ui.conv?.messages || [];
    if (ui.conv?.before) out.push(h('div', { class: 'more-row' }, button(ui.conv.loadingOlder ? 'Loading…' : 'Show earlier messages', loadOlder, '', { disabled: ui.conv.loadingOlder === true })));
    out.push(...messages.map(bubble));
    if (turn) {
      if (!asked(messages, turn)) out.push(bubble({ role: 'user', text: turn.asked }));
      if (turn.text) {
        mount.live = h('div', { class: 'ember-text' }, turn.text);
        out.push(h('div', { class: 'ember' }, mount.live));
      }
    }
    if (!out.length) out.push(welcome());
  }
  log.replaceChildren(...out);
  if (!keep) log.scrollTop = near ? log.scrollHeight : top;
}
function toEnd(ifNear = false) {
  if (!mount) return;
  const { log } = mount;
  if (!ifNear || log.scrollHeight - log.scrollTop - log.clientHeight < 160) log.scrollTop = log.scrollHeight;
}

function welcome() {
  return h('div', { class: 'blank chat-empty' }, icon('hearth'),
    h('p', {}, h('strong', {}, 'Ask Ember something'), 'It only uses memories you share with it, and it won’t tell you about ones it can’t see. To let it know more, open a memory in My Data and choose Share.'),
    h('p', { class: 'tip' }, 'Ember can be wrong. For anything important, check the memories it lists.'),
    h('a', { class: 'btn', href: '#/data' }, icon('data', 's'), 'Go to My Data'));
}

function bubble(m) {
  if (m.role === 'user') return h('div', { class: 'me' }, h('span', { class: 'b wrap' }, m.text));
  if (m.withheld) return withheld(m.reason);
  const stop = { length: 'The answer got too long and stopped here.', cancelled: 'You stopped it here.', error: 'Something went wrong, so this isn’t finished.' }[m.stop_reason];
  return h('div', { class: 'ember' },
    h('div', { class: 'ember-text' }, m.text || (m.stop_reason === 'cancelled' ? '' : '(no text)')),
    stop && h('p', { class: 'stop-note' }, stop),
    m.sources.length > 0 && h('div', { class: 'refs' }, h('p', { class: 'refs-title' }, `Based on ${count(m.sources.length, 'memory', 'memories')}`), m.sources.map(source)));
}

function source(s) {
  return h('a', { class: 'ref', href: `#/data/${encodeURIComponent(s.memory_id)}${s.version ? `/${s.version}` : ''}` }, icon('memory'),
    h('span', { class: 'ref-main' }, h('span', { class: 'cut' }, s.title || 'A memory (its title isn’t shared with Ember)'),
      h('small', {}, [s.version && `Version ${s.version}`, s.scope].filter(Boolean).join(', '))),
    s.status && statusBadge(s.status));
}

function withheld(reason) {
  const [title, text] = {
    sources_withdrawn: ['This answer was withdrawn', 'A memory it used is no longer shared, has expired, or was changed or deleted. The text has been erased, and sharing again won’t bring it back. You can ask again if you need to.'],
    made_before_upgrade: ['An answer from before the upgrade', 'This answer was made before the upgrade and cannot be checked any more. Approve the memories again and ask again.'],
    core_unavailable: ['This answer can’t be shown right now', 'Hearth’s data service isn’t responding, so we can’t check whether the memories it used are still allowed. Reload once it’s back, and the answer may reappear.'],
  }[reason] || ['This answer can’t be shown', `Reason: ${reason || 'not stated'}`];
  return h('div', { class: 'ember' }, h('div', { class: 'withheld-card', role: 'note', 'data-reason': reason }, h('b', {}, icon('lock'), title), h('p', {}, text),
    reason === 'core_unavailable' && button('Reload', () => { mount.ctx.refreshStatus(); loadConversation(); })));
}

function paintDock() {
  if (!mount) return;
  const turn = myTurn();
  const out = [];
  const focused = mount.dock.contains(document.activeElement);
  if (turn) {
    const s = Math.floor((Date.now() - turn.started) / 1000);
    out.push(h('div', { class: 'chat-progress' }, h('div', { class: 'wait', 'aria-hidden': 'true' }, h('i'), h('i'), h('i')),
      h('div', { class: 'grow' }, h('p', {}, h('strong', {}, progress(turn)), ' ', h('span', { class: 'elapsed num', 'aria-hidden': 'true' }, elapsed(s))), explain(turn, s) && h('p', { class: 'chat-tool' }, explain(turn, s))),
      button(turn.cancelling ? 'Stopping…' : 'Stop', stop, '', { disabled: turn.cancelling })));
  } else {
    if (ui.turn) out.push(h('div', { class: 'chat-progress' }, h('p', { class: 'grow' }, 'Ember is answering in another chat.'), button('Go there', () => go(ui.turn.id))));
    else if (busyElsewhere()) out.push(h('div', { class: 'chat-progress' }, h('p', { class: 'grow' }, 'This chat is still being answered in another tab.'), button('Stop it', stop)));
    if (ui.note && ui.note.id === ui.id) out.push(ui.note.calm ? h('p', { class: 'chat-tool', role: 'status' }, ui.note.text) : alertBox(ui.note.text, ui.note.reload && button('Reload', () => { ui.note = null; loadList(); loadConversation(); paintDock(); }, 'bare')));
    const model = status()?.model.state;
    if (!emberDown() && noModel()) out.push(alertBox(model === 'missing' ? 'There is no model file yet, so you can’t ask anything. You can still read earlier chats.' : 'The model on this computer isn’t available, so you can’t ask anything. You can still read earlier chats.'));
    else if (!emberDown() && model === 'loading') out.push(h('p', { class: 'chat-tool' }, 'The model is loading, so the first answer will take longer.'));
  }
  mount.dock.replaceChildren(...out);
  if (focused) (mount.dock.querySelector('button:not(:disabled)') || mount.input).focus();
}

function paintComposer() {
  if (!mount) return;
  const { input, send } = mount;
  input.style.height = 'auto';
  input.style.height = `${Math.min(132, Math.max(36, input.scrollHeight))}px`;
  input.placeholder = emberDown() ? 'Ember isn’t running' : noModel() ? 'You can’t ask right now' : 'Ask Ember';
  send.disabled = !canAsk() || !ui.draft.trim();
}

function remove() {
  const { id } = ui;
  const go1 = button('Delete permanently', async () => {
    go1.disabled = true;
    whenDismissed(() => {});
    if (ui.turn?.id === id) { const { turn } = ui; ui.turn = null; turn.abort.abort(); }
    try { await deleteConversation(id); } catch (e) {
      if (is(e, 'unauthenticated')) return;
      if (!is(e, 'not_found')) {
        sheet(is(e, 'outcome_unknown') ? 'We can’t tell if it was deleted' : 'It wasn’t deleted', h('p', {}, errorText(e)), ends(button('Reload', () => { shutSheet(); loadList(); loadConversation(); }, 'go1')));
        return;
      }
    }
    shutSheet();
    toast('Chat deleted.');
    ui.list = ui.list.filter((c) => c.id !== id);
    if (mount && ui.id === id) {
      const next = ui.list[0]?.id || NEW;
      history.replaceState(history.state, '', hashOf(next));
      openRoute(next);
    }
  }, 'kill');
  sheet('Permanently delete this chat?', h('p', {}, 'All its messages are deleted and can’t be recovered. Your memories and what you share aren’t affected.'), h('div', { class: 'confirm-quote' }, h('b', {}, ui.conv?.title || 'This chat')), ends(button('Keep it', shutSheet), go1));
}
