// One agent: who receives its content, what it may do, and what it can really see.
import { count, h, when } from './dom.js';
import { disableAgent, setProposing, setRequesting } from './api.js';
import { button, ends, sheet, shutSheet, toast } from './ui.js';
import { STOPS, agentBadge, fieldNames, grantBadge, purposeName, quote, whyNoAccess } from './words.js';
import { confirmSheet, itemLink, openRevoke, shareAgain, wantFrom } from './detail.js';
import { missingSteps, providerOf, shareSteps } from './share.js';

const SCOPE = /^[a-z0-9][a-z0-9:_/-]{0,99}$/;
const command = (text) => h('code', { class: 'code' }, text);
const sec = (title, ...kids) => h('section', { class: 'sec' }, h('h2', {}, title), kids);
const line = (text, detail, ...actions) => h('div', { class: 'who-row' }, h('div', { class: 'grow' }, h('b', {}, text), detail && h('p', {}, detail)), actions);

export const howToRegister = () => h('p', { class: 'tip cli' }, 'Agents are registered in the command line, with ', command('hearth-owner agent-add'), '. This page can’t add one.');
export const recipientLine = (a) => (a.recipient_declared ? `Recipient: ${a.model_provider.replace(/^provider:/, '')}, declared by you, not checked` : 'No recipient declared, so it gets nothing');

export function paintAgent(app, a) {
  const on = a.status === 'active';
  return [
    h('h1', { tabindex: -1 }, a.name),
    h('div', { class: 'kindline' }, agentBadge(a)),
    !on && h('p', { class: 'state' }, 'This agent is turned off for good. It gets nothing and can’t propose or ask. What it received before stays with it.'),
    recipient(a),
    on && permissions(app, a),
    access(app, a),
    on && sec('Turn it off', h('p', { class: 'tip' }, 'This is final. To use it again, you would have to register it as a new agent.'),
      button(`Turn off ${a.name}`, () => openDisable(app, a), 'danger', { disabled: !app.canWrite(), 'data-k': 'off' })),
  ];
}

function recipient(a) {
  const how = h('p', { class: 'tip cli' }, a.recipient_declared ? 'To change it, use the command line: ' : 'To declare one, use the command line: ', command(`hearth-owner agent-provider ${a.agent_id} provider:<name>`),
    a.recipient_declared ? '. Every approval for this agent then ends, and you have to approve again.' : '. After that you can approve sharing.');
  return sec('Who receives what it reads',
    a.recipient_declared
      ? h('p', {}, h('strong', {}, a.model_provider.replace(/^provider:/, '')), '. Declared by you, not checked: Hearth can’t see who really receives it.')
      : h('div', { class: 'callout strong' }, h('p', {}, h('strong', {}, 'No recipient is declared.'), ` Nothing can be approved for ${a.name}, and it receives nothing.`)),
    a.status === 'active' && how,
    a.purpose && h('p', { class: 'tip' }, `Purpose: ${purposeName(a.purpose)}`));
}

/* ---------- the two permissions ---------- */
function permissions(app, a) {
  const off = { disabled: !app.canWrite() };
  return sec('What it may do',
    a.propose_scopes.map((s) => line(`May propose in ${s}`, null, button('Withdraw', () => proposing(app, a, s, false), 'bare', { ...off, 'aria-label': `Withdraw: propose in ${s}` }))),
    !a.propose_scopes.length && line('May not propose', 'It can’t suggest new memories or changes.'),
    h('p', { class: 'aside' }, button(a.propose_scopes.length ? 'Let it propose in another category' : 'Let it propose', () => askScope(app, a), '', off)),
    line(a.may_request_access ? 'May ask you for access' : 'May not ask for access', a.may_request_access ? 'What it asks for shows up under Requests. It gets nothing until you approve.' : 'You can still share with it yourself, from a memory.',
      a.may_request_access ? button('Withdraw', () => requesting(app, a, false), 'bare', { ...off, 'aria-label': 'Withdraw: ask for access' }) : button('Let it ask', () => requesting(app, a, true), '', off)),
    a.former_write_scopes.length > 0 && h('p', { class: 'tip' }, `Before the upgrade it could write memories itself in ${a.former_write_scopes.join(', ')}. That has no effect any more.`));
}

const WAITING = 'Whatever already waits for you stays waiting.';
function proposing(app, a, scope, allowed) {
  confirmSheet(app, {
    title: allowed ? `Let ${a.name} propose in ${scope}?` : `Stop ${a.name} from proposing in ${scope}?`,
    body: h('p', {}, allowed ? 'It can suggest new memories and changes there. Nothing becomes a memory until you approve it, and this doesn’t let it read anything.' : WAITING),
    yes: allowed ? 'Allow' : 'Withdraw', what: 'changed', act: () => setProposing(a.id, scope, allowed),
    then: () => { toast(allowed ? `${a.name} may now propose in ${scope}.` : `${a.name} may no longer propose in ${scope}.`); app.refresh(); },
  });
}
function requesting(app, a, allowed) {
  confirmSheet(app, {
    title: allowed ? `Let ${a.name} ask for access?` : `Stop ${a.name} from asking for access?`,
    body: h('p', {}, allowed ? 'It can ask to see a memory. It gets nothing until you approve.' : WAITING),
    yes: allowed ? 'Allow' : 'Withdraw', what: 'changed', act: () => setRequesting(a.id, allowed),
    then: () => { toast(allowed ? `${a.name} may now ask for access.` : `${a.name} may no longer ask for access.`); app.refresh(); },
  });
}
function askScope(app, a) {
  const open = app.ui.scopes.map((s) => s.scope).filter((s) => !a.propose_scopes.includes(s));
  const input = h('input', { type: 'text', maxlength: 100, list: 'propose-scopes', autocapitalize: 'none', autocomplete: 'off', spellcheck: 'false', placeholder: 'For example, personal' });
  const err = h('p', { class: 'err', role: 'alert' });
  sheet(`Where may ${a.name} propose?`, h('form', {
    class: 'form', novalidate: true, onsubmit: (e) => {
      e.preventDefault();
      const scope = input.value.trim();
      err.textContent = SCOPE.test(scope) ? '' : 'A category can only use lowercase letters, numbers and : _ / -, for example personal.';
      if (!err.textContent) proposing(app, a, scope, true);
    },
  }, h('label', {}, 'Category (lowercase letters, numbers and : _ / -)', input), h('datalist', { id: 'propose-scopes' }, open.map((s) => h('option', { value: s }))), err,
  ends(button('Cancel', shutSheet), h('button', { class: 'btn go1', type: 'submit' }, 'Next'))));
  input.focus();
}

/* ---------- which approvals really give access ---------- */
function access(app, a) {
  if (!a.grants) return sec('What it can see', h('p', { class: 'tip' }, 'Couldn’t load this. Reload to try again.'));
  const live = a.grants.filter((g) => g.effective_state === 'active');
  const past = a.grants.filter((g) => g.effective_state !== 'active');
  const groups = new Map();
  const about = (g) => `${g.memory_id} ${g.version} ${g.purpose}`;
  const seen = new Set(live.filter((g) => g.gives_access).map(about));
  // An ended approval next to one that works would read as if the agent both can and can't see it.
  for (const g of live) { const k = `${about(g)} ${seen.has(about(g)) ? '' : g.ended_by || ''}`; groups.set(k, [...(groups.get(k) || []), g]); }
  const sorted = [...groups.values()].sort((x, y) => Number(y.some((g) => g.gives_access)) - Number(x.some((g) => g.gives_access)));
  return sec('What it can see',
    !sorted.length && h('p', { class: 'tip' }, `${a.name} can’t see any memory. To share one, open the memory and choose Share.`),
    sorted.map((gs) => group(app, a, gs)),
    past.length > 0 && h('details', { class: 'raw' }, h('summary', {}, `No longer in use (${past.length})`),
      past.map((g) => h('div', { class: 'who-row' }, h('div', { class: 'grow' }, itemLink(app, g.id, null, `${g.action === 'disclose' ? 'Send' : 'Read'} ${quote(g.memory_title)}, version ${g.version}`)), grantBadge(g)))));
}

function group(app, a, gs) {
  const giving = gs.filter((g) => g.gives_access);
  const g = giving[0] || gs[0];
  const off = { disabled: !app.canWrite() };
  const can = a.status === 'active' && providerOf(a) && g.memory_title && !giving.length;
  return h('div', { class: 'who-row', 'data-access': giving.length ? 'yes' : 'no' },
    h('div', { class: 'grow' }, g.memory_title ? itemLink(app, g.memory_id, g.version, `${quote(g.memory_title)}, version ${g.version}`) : h('b', {}, 'A deleted memory'),
      h('p', {}, giving.length ? `Can see ${fieldNames([...new Set(giving.flatMap((x) => x.fields))])}. Expires ${when(giving.map((x) => x.expires_at).sort()[0])}.` : `Can’t see it. ${whyNoAccess(g, a.name)}`)),
    grantBadge(g),
    can && !g.ended_by && missingSteps(a.grants, wantFrom(g, a)).length > 0 && button('Add the other approval', () => shareSteps(app, wantFrom(g, a)), '', off),
    can && g.ended_by && button('Approve again', () => shareAgain(app, g), '', off),
    button('Stop sharing', () => openRevoke(app, gs), 'bare', off));
}

function openDisable(app, a) {
  const live = (a.grants || []).filter((g) => g.effective_state === 'active').length;
  confirmSheet(app, {
    title: `Turn off ${a.name} for good?`,
    body: [h('div', { class: 'callout danger' }, h('p', {}, h('strong', {}, 'This can’t be undone.'), ` ${a.name} can’t connect any more. ${live ? `Its approvals stop (${count(live, 'approval')}).` : 'It has no approvals at the moment.'} It can’t propose or ask.`)),
      h('p', {}, STOPS), h('p', {}, 'Its proposals that wait for you stay waiting.'), a.is_ember && h('p', {}, 'Ember is the assistant in your chat. It can’t use any of your memories after this.')],
    no: 'Keep it on', yes: 'Turn off for good', cls: 'kill', what: 'turned off',
    act: () => disableAgent(a.id), then: () => { toast(`${a.name} is turned off.`); app.refresh(); },
  });
}
