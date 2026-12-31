// Approving access: every approval is previewed first and sent back exactly as previewed.
import { $, count, h, icon, full, visible, when } from './dom.js';
import {
  ApiError, errorText, approveGrantRequest, createGrant, getGrantRequest, listAgents, listGrantRequests, listGrants, previewGrant, revokeGrant,
} from './api.js';
import { alertBox, button, ends, loadingPanel, sheet, shutSheet, toast, whenDismissed } from './ui.js';
import { FIELDS, STATUSES, STOPS, fieldNames, isOwnModel, isProvider, nameIn, purposeName, quote, receiver } from './words.js';

const EMBER_FIELDS = ['title', 'body', 'assertion_status'];
const TIMES = [[3600, '1 hour'], [86400, '1 day'], [7 * 86400, '7 days'], [30 * 86400, '30 days'], [365 * 86400, '1 year']];
let run = 0;

export const providerOf = (agent) => (isProvider(agent?.model_provider) ? agent.model_provider : null);
const unknownOutcome = (e) => e instanceof ApiError && e.code === 'outcome_unknown';
const signedOut = (e) => e instanceof ApiError && e.code === 'unauthenticated';

export function shownValue(field, value) {
  if (value == null || value === '') return '(empty)';
  if (field === 'assertion_status') return nameIn(STATUSES, value);
  if (field === 'occurred_at') return full(value);
  if (field === 'author') return { owner: 'You', agent: 'An agent', import: 'Imported data' }[String(value).split(':')[0]] || String(value);
  return visible(value);
}

// Everything the owner must see before approving: content, receiver, purpose and expiry.
export function previewFacts(preview, agent) {
  const p = preview.proposal;
  const party = preview.recipient_chain?.find((x) => x.recipient === p.recipient);
  const others = (preview.recipient_chain || []).filter((x) => x.recipient !== p.recipient);
  const state = { existing_grant: 'you already approved this', not_approved: 'not approved yet, and it gets nothing until you do', this_approval: 'covered by this approval' };
  const row = (k, ...v) => h('div', {}, h('dt', {}, k), h('dd', {}, v));
  return h('dl', { class: 'facts' },
    row('Shared with', h('b', {}, receiver({ recipient: p.recipient, recipient_name: party?.recipient_name }, agent)), h('p', { class: 'mine' }, p.action === 'disclose'
      ? `${preview.agent_name} will send it the content below.`
      : `${preview.agent_name} will read the content below itself. This approval does not cover sending it to the model behind ${preview.agent_name}.`)),
    p.action === 'disclose' && !isOwnModel(p.recipient, agent) && row('Careful', alertBox(`This is not the model registered for ${preview.agent_name}. If you don’t know why it should get this, don’t approve.`)),
    others.length > 0 && row('Also goes to', others.map((x) => h('p', {}, `${receiver(x, agent)}: ${state[x.covered_by] || x.covered_by}`))),
    row('Purpose', purposeName(p.purpose)),
    row('Expires', h('b', { class: 'num' }, full(p.expires_at))),
    row('Content', h('p', { class: 'mine' }, `Version ${p.version} only`),
      h('div', { class: 'confirm-quote', tabindex: 0, 'aria-label': 'Content that will be shared' }, p.fields.map((f) => h('div', {}, h('small', {}, nameIn(FIELDS, f)), h('p', { class: 'wrap' }, shownValue(f, preview.content?.[f])))))),
  );
}

export function oldVersionNote(preview) {
  const p = preview.proposal;
  return preview.current_version > p.version && alertBox(`This isn’t the latest content. You would be approving version ${p.version}, and the memory is now at version ${preview.current_version}.`);
}

// load() gives a fresh preview; commit(preview) sends it back.
async function ask({ agent, agentId, title, note, load, commit, done, cancel, recheck }) {
  const mine = ++run;
  let warning = '';
  const failed = (e, again) => {
    if (signedOut(e)) return;
    sheet('Can’t approve right now', h('p', {}, errorText(e)), ends(button('Close', cancel), button('Try again', again, 'go1')));
    whenDismissed(cancel);
  };
  const show = async () => {
    const waiting = sheet(title, loadingPanel('Preparing the preview…'));
    whenDismissed(() => { run++; cancel(); });
    let preview;
    let who = agent;
    try {
      [preview, who] = await Promise.all([load(), agent || listAgents().then((all) => all.find((a) => a.agent_id === agentId))]);
    } catch (e) { if (mine === run && waiting.open) failed(e, show); return; }
    if (mine !== run || !waiting.open) return;
    const yes = button('Approve', async () => {
      yes.disabled = no.disabled = true;
      yes.textContent = 'Approving…';
      whenDismissed(() => {});
      try {
        await commit(preview);
      } catch (e) {
        if (signedOut(e)) return;
        if (!yes.isConnected) { toast('Something you were approving may not have been approved. Look under Sharing to check.'); return; }
        if (e instanceof ApiError && e.code === 'conflict') {
          warning = 'The content or its permissions changed while you were looking, so nothing was approved. This is the latest preview. Please check it again.';
          show();
        } else if (unknownOutcome(e)) {
          sheet('We can’t tell if it was approved', h('p', {}, 'Your approval was sent, but no result came back. Hearth won’t send it again by itself. Reload first to see where things stand.'),
            ends(button('Close', cancel), button('Reload', recheck, 'go1')));
          whenDismissed(cancel);
        } else failed(e, show);
        return;
      }
      // The owner has gone elsewhere meanwhile: the next step must not open there.
      if (!yes.isConnected) { toast('Approved. An agent can only use a memory once both approvals are there. Look under Sharing to check.'); return; }
      done(preview);
    }, 'yes');
    const no = button('Don’t approve', cancel, 'no');
    const d = sheet(title, note && h('p', {}, note), warning && alertBox(warning), oldVersionNote(preview), previewFacts(preview, who), ends(no, yes));
    whenDismissed(cancel);
    d.classList.add('official');
    d.prepend(h('header', {}, icon('hearth'), h('b', {}, 'Hearth is asking you'), h('span', {}, 'Only you can approve. An agent can’t answer for you.')));
  };
  await show();
}

const covers = (g, want) => g.effective_state === 'active' && !g.ended_by && g.agent_id === want.agent.agent_id && g.version === want.version
  && g.purpose === want.purpose && want.fields.every((f) => g.fields.includes(f));

// Which of the two approvals are still missing for exactly this version, purpose and fields.
export function missingSteps(grants, want) {
  const provider = providerOf(want.agent);
  const own = grants.filter((g) => covers(g, want));
  return [
    !own.some((g) => g.action === 'read') && 'read',
    !own.some((g) => g.action === 'disclose' && g.recipient === provider) && 'disclose',
  ].filter(Boolean);
}

/* want: { agent, memory_id, title, version, fields, purpose, seconds, replaces } */
export async function shareSteps(app, want) {
  const mine = ++run;
  const { agent } = want;
  sheet('Share this memory', loadingPanel('Checking what is already shared…'));
  let grants;
  try {
    grants = await listGrants({ memory_id: want.memory_id, agent_id: agent.agent_id });
  } catch (e) {
    if (mine !== run || signedOut(e)) return;
    sheet('Couldn’t load what is already shared', h('p', {}, errorText(e)), ends(button('Close', shutSheet), button('Try again', () => shareSteps(app, want), 'go1')));
    return;
  }
  if (mine !== run || !$('#sheet').open) return;
  const steps = missingSteps(grants, want);
  if (!steps.length) { finish(app, want); return; }
  const action = steps[0];
  const number = 3 - steps.length;
  const stop = () => (steps.length === 1 ? halfDone(app, want, grants, action) : (shutSheet(), app.refresh()));
  ask({
    agent,
    title: action === 'read' ? `Let ${agent.name} read this memory?` : `Let ${agent.name} send this memory to the model behind ${agent.name}?`,
    note: number === 1 ? `This takes two approvals, and this is number 1. ${agent.name} can only use the memory once you approve both.`
      : `The first approval is done, and this is number 2 of two: ${agent.name} still gets nothing until you approve this one too.`,
    load: async () => (await previewGrant({
      agent_id: agent.agent_id, memory_id: want.memory_id, version: want.version, fields: want.fields, purpose: want.purpose,
      action, duration_seconds: want.seconds, ...(action === 'disclose' ? { recipient: providerOf(agent) } : {}),
    })) || Promise.reject(new ApiError('invalid_response')),
    commit: createGrant,
    done: () => shareSteps(app, want),
    recheck: () => shareSteps(app, want),
    cancel: stop,
  });
}

function halfDone(app, want, grants, missing) {
  const { agent } = want;
  const other = grants.filter((g) => covers(g, want) && g.action !== missing);
  const d = sheet('Only one of the two approvals is done',
    h('p', {}, missing === 'disclose'
      ? `${agent.name} passes what it reads to the model behind it. Until you also approve sending the memory to that model, ${agent.name} gets nothing and still can’t use it.`
      : `You haven’t approved ${agent.name} to read this memory, so it still gets nothing.`),
    h('p', {}, other.length ? `The one you approved expires ${when(other[0].expires_at)}. You can also undo it now.` : ''),
    h('div', { class: 'ends stacked' },
      button('Continue to the other approval', () => shareSteps(app, want), 'go1'),
      other.length > 0 && button('Undo that approval', () => revokeAll(app, other)),
      button('Leave it for now', () => { shutSheet(); app.refresh(); }, 'bare')));
  whenDismissed(() => { shutSheet(); app.refresh(); });
  return d;
}

async function finish(app, want) {
  const text = `${want.agent.name} can now see version ${want.version}. You can stop sharing at any time.`;
  if (want.replaces?.length) { await revokeAll(app, want.replaces, text); return; }
  shutSheet();
  toast(text);
  app.refresh();
}

// Revoking twice is harmless, but a lost answer is still reported, never retried.
export async function revokeAll(app, grants, before = '') {
  sheet('Stopping…', loadingPanel('One moment'));
  whenDismissed(() => {});
  // All at once, so that one without an answer does not hold up the others.
  const results = await Promise.allSettled(grants.map((g) => revokeGrant(g.id)));
  const failed = results.filter((r) => r.status === 'rejected').map((r) => r.reason);
  if (failed.some(signedOut)) return;
  if (failed.length) {
    sheet('Sharing may not have stopped', before && h('p', {}, before),
      h('p', {}, `We couldn’t confirm that ${count(failed.length, 'permission')} stopped. ${errorText(failed[0])} Content may still be shared. Reload to check.`),
      ends(button('Reload', () => { shutSheet(); app.refresh(); }, 'go1')));
    whenDismissed(() => { shutSheet(); app.refresh(); });
    return;
  }
  shutSheet();
  toast(before ? `${before} The old version is no longer shared. What was already received stays with the agent.` : `Sharing stopped. ${STOPS}`);
  app.refresh();
}

/* ---------- starting from a memory ---------- */
export async function openShare(app, memory, { agentId, fields, replaces } = {}) {
  const mine = ++run;
  const waiting = sheet('Share this memory', loadingPanel('Loading your agents…'));
  let agents;
  try { agents = (await listAgents()).filter((a) => a.status === 'active'); } catch (e) {
    if (mine !== run || signedOut(e)) return;
    sheet('Couldn’t load your agents', h('p', {}, errorText(e)), ends(button('Close', shutSheet), button('Try again', () => openShare(app, memory, { agentId, fields, replaces }), 'go1')));
    return;
  }
  if (mine !== run || !waiting.open) return;
  if (!agents.length) {
    sheet('No agents to share with', h('p', {}, 'No agent has been registered yet, or they are all turned off.'), ends(button('Close', shutSheet)));
    return;
  }
  agents.sort((a, b) => Number(b.is_ember) - Number(a.is_ember));
  const agentPick = h('select', {}, agents.map((a) => h('option', { value: a.agent_id, selected: a.agent_id === agentId }, a.name)));
  agentPick.disabled = Boolean(replaces);
  const time = h('select', {}, TIMES.map(([s, label]) => h('option', { value: s, selected: s === 86400 }, label)));
  const next = h('button', { class: 'btn go1', type: 'submit' }, 'Next: preview');
  const purposeSlot = h('div');
  const fieldSlot = h('div', { class: 'checks' });
  const about = h('p', { class: 'tip', role: 'status' });
  const err = h('p', { class: 'err', role: 'alert' });
  const picked = new Set(fields || EMBER_FIELDS);
  let purposeInput = null;
  const agent = () => agents.find((a) => a.agent_id === agentPick.value);
  const paint = () => {
    const a = agent();
    const provider = providerOf(a);
    purposeInput = a.purpose ? null : h('input', { type: 'text', maxlength: 200, autocomplete: 'off' });
    purposeSlot.replaceChildren(purposeInput
      ? h('label', {}, 'Purpose (must exactly match the one the agent gives when it reads)', purposeInput)
      : h('div', { class: 'fixed' }, h('small', {}, 'Purpose'), h('p', {}, purposeName(a.purpose))));
    if (a.is_ember) EMBER_FIELDS.forEach((f) => picked.add(f));
    fieldSlot.replaceChildren(...FIELDS.map(([k, label]) => h('label', {}, h('input', {
      type: 'checkbox', checked: picked.has(k), disabled: a.is_ember && EMBER_FIELDS.includes(k),
      onchange: (e) => { if (e.target.checked) picked.add(k); else picked.delete(k); },
    }), label)));
    next.disabled = !provider;
    about.className = provider ? 'tip' : 'err';
    about.textContent = provider
      ? `${a.name} works with the model ${provider.slice(9)}, so you will be asked for two separate approvals: one for ${a.name} to read it, and one to send it to that model. You declared this model. Hearth hasn’t checked it.`
      : `Nobody is declared as the recipient behind ${a.name}, so nothing can be shared with it. Declare one in the command line first, with hearth-owner agent-provider.`;
  };
  agentPick.addEventListener('change', paint);
  paint();
  sheet(replaces ? `Share version ${memory.version} instead` : 'Share this memory',
    h('p', {}, `${quote(memory.title)}, version ${memory.version}. If you edit it later, the new content isn’t shared automatically.`),
    replaces && h('p', {}, `Once the new version is approved, ${count(replaces.length, 'permission')} for the old version will stop.`),
    h('form', {
      class: 'form', onsubmit: (e) => {
        e.preventDefault();
        const a = agent();
        const purpose = a.purpose || purposeInput.value.trim();
        if (!purpose) { err.textContent = 'Enter a purpose.'; purposeInput.focus(); return; }
        if (!picked.size) { err.textContent = 'Choose at least one thing to share.'; return; }
        shareSteps(app, {
          agent: a, memory_id: memory.id, title: memory.title, version: memory.version, purpose,
          fields: FIELDS.map(([k]) => k).filter((k) => picked.has(k)), seconds: Number(time.value), replaces,
        });
      },
    },
    h('label', {}, 'Share with', agentPick), purposeSlot, h('label', {}, 'Stop automatically after', time),
    h('fieldset', {}, h('legend', {}, 'What to share'), fieldSlot), about, err,
    ends(button('Cancel', shutSheet), next)));
}

/* ---------- answering a request ---------- */
export function answerRequest(app, request) {
  const close = () => { shutSheet(); app.refresh(); };
  ask({
    agentId: request.agent_id,
    title: request.action === 'disclose' ? `Let ${request.agent_name} send this memory to ${request.recipient_name || request.recipient}?` : `Let ${request.agent_name} read this memory?`,
    load: async () => {
      const fresh = await getGrantRequest(request.id);
      if (!fresh.preview) throw new ApiError(fresh.cannot_approve ? 'request_outdated' : 'not_found');
      return fresh.preview;
    },
    commit: (preview) => approveGrantRequest(request.id, { proposal: preview.proposal, digest: preview.digest }),
    done: () => afterRequest(app, request),
    recheck: close,
    cancel: shutSheet,
  });
}

// One approval is rarely enough for an agent with a model behind it. Say so and offer the other.
async function afterRequest(app, request) {
  sheet('Approved', loadingPanel('Checking if anything is missing…'));
  whenDismissed(() => {});
  const close = () => { shutSheet(); app.leaveRequest(); };
  try {
    const [agents, grants, pending] = await Promise.all([
      listAgents(), listGrants({ memory_id: request.memory_id, agent_id: request.agent_id }), listGrantRequests(),
    ]);
    const agent = agents.find((a) => a.agent_id === request.agent_id);
    const want = {
      agent, memory_id: request.memory_id, version: request.version, fields: request.fields, purpose: request.purpose,
      seconds: request.duration_seconds || 86400,
    };
    const steps = providerOf(agent) ? missingSteps(grants, want) : [];
    if (steps.length) {
      const twin = pending.find((r) => !r.cannot_approve && r.action === steps[0] && r.agent_id === request.agent_id && r.memory_id === request.memory_id && r.version === request.version && r.purpose === request.purpose
        && r.recipient === (steps[0] === 'disclose' ? providerOf(agent) : `agent:${agent.agent_id}`)
        && r.fields.length === request.fields.length && r.fields.every((f) => request.fields.includes(f)));
      sheet('Approved, but one more is needed',
        h('p', {}, steps[0] === 'disclose'
          ? `${agent.name} works with the model behind it. It still gets nothing until you also approve sending this memory to ${providerOf(agent).slice(9)}.`
          : `You haven’t approved ${agent.name} to read this memory, so it still gets nothing.`),
        ends(button('Leave it for now', close), button('See the other one', () => (twin ? answerRequest(app, twin) : shareSteps({ ...app, refresh: app.leaveRequest }, want)), 'go1')));
      whenDismissed(close);
      return;
    }
  } catch (e) {
    if (signedOut(e)) return;
    /* The approval itself succeeded; the hint is optional. */
  }
  close();
  toast(`Approved: ${fieldNames(request.fields)} of version ${request.version}. You can stop sharing at any time.`);
}
