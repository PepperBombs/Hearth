// Plain-language names for every code the contract can return. Unknown codes are shown as they are.
import { h, icon } from './dom.js';

export const KINDS = [
  ['fact', 'Fact'], ['event', 'Event'], ['preference', 'Preference'], ['decision', 'Decision'], ['goal', 'Goal'],
  ['relation', 'Relationship'], ['project_context', 'Project background'], ['working', 'Temporary note'],
];
export const STATUSES = [
  ['agent_claim', 'Said by an agent', 'chat', 'An agent wrote this. You haven’t confirmed it.'],
  ['inference', 'Inferred', 'ask', 'This was inferred. It is not a fact, and you haven’t confirmed it.'],
  ['user_confirmed', 'Confirmed by you', 'check', 'You confirmed this version, so it counts.'],
  ['disputed', 'Marked wrong by you', 'close', 'You marked this version as wrong. Don’t rely on it.'],
  ['unverified_import', 'Imported, not verified', 'save', 'This was imported and hasn’t been verified.'],
];
export const FIELDS = [
  ['title', 'Title'], ['body', 'Text'], ['assertion_status', 'Status'], ['kind', 'Type'],
  ['evidence', 'Source'], ['occurred_at', 'When it happened'], ['author', 'Author'],
];
export const GRANT_STATES = [
  ['active', 'Active'], ['expired', 'Expired'], ['revoked', 'Stopped'], ['imported_inactive', 'Imported, not active'],
];
export const RESULTS = [['allowed', 'Done'], ['released', 'Content sent'], ['denied', 'Denied']];
export const ACTORS = [['owner', 'You'], ['agent', 'Agents'], ['unknown', 'Unidentified']];

const and = new Intl.ListFormat('en', { type: 'conjunction' });
export const listed = (words) => and.format(words.map(String));
export const nameIn = (list, key) => list.find(([k]) => k === key)?.[1] ?? String(key ?? '');
export const kindName = (k) => nameIn(KINDS, k);
// For use inside a sentence: "title, text and status". Unknown codes keep their spelling.
export const fieldNames = (fields) => listed((fields || []).map((f) => FIELDS.find(([k]) => k === f)?.[1].toLowerCase() ?? f));
export const quote = (title) => (title ? `“${title}”` : 'a memory');

export function statusBadge(status) {
  const hit = STATUSES.find(([k]) => k === status);
  return h('span', { class: `badge st-${hit ? status : 'other'}` }, hit && icon(hit[2]), hit ? hit[1] : status);
}
export const statusLine = (status) => STATUSES.find(([k]) => k === status)?.[3] ?? `Status: ${status}`;

export function grantBadge(grant) {
  const s = grant.effective_state;
  return h('span', { class: 'badge ' + ({ active: 'ok', revoked: 'bad' }[s] || '') }, nameIn(GRANT_STATES, s));
}
export function resultBadge(result) {
  return h('span', { class: 'badge ' + (result === 'denied' ? 'bad' : result === 'released' ? 'warn' : '') }, nameIn(RESULTS, result));
}

export function authorName(author) {
  if (author?.kind === 'owner') return 'You';
  if (author?.kind === 'agent') return author.name ? `${author.name} (agent)` : 'An agent';
  if (author?.kind === 'import') return 'Imported data';
  return author?.kind || 'Not recorded';
}
// The same inside a sentence.
export const byAuthor = (author) => ({ owner: 'you', import: 'an import' }[author?.kind] ?? (author?.kind === 'agent' ? author.name || 'an agent' : author?.kind || 'an unrecorded author'));

/* Who receives the content. A provider is the model behind an agent, never the agent itself. */
export const isProvider = (recipient) => String(recipient || '').startsWith('provider:');
// Only the provider registered for the agent may be called the model behind it. An agent can ask to
// disclose to anyone, so any other receiver is named for what it is, falling back to its raw id.
export function receiver(x, agent) {
  const name = x.recipient_name || String(x.recipient || '').replace(/^(provider|agent):/, '') || 'Not stated';
  if (isProvider(x.recipient)) {
    if (!agent) return `${name} (a model service)`;
    return agent.model_provider === x.recipient ? `${name} (the model behind ${agent.name})` : `${name} (a model service, not the one registered for ${agent.name})`;
  }
  if (agent && x.recipient !== `agent:${agent.agent_id}`) return `${name} (another agent)`;
  return name;
}
export const isOwnModel = (recipient, agent) => isProvider(recipient) && agent?.model_provider === recipient;
export const grantTitle = (g) => (g.action === 'disclose'
  ? `${g.agent_name} can send ${quote(g.memory_title)} to ${g.recipient_name || g.recipient}`
  : `${g.agent_name} can read ${quote(g.memory_title)}`);
export const requestTitle = (r) => (r.action === 'disclose'
  ? `${r.agent_name} wants to send ${quote(r.memory_title)} to ${r.recipient_name || r.recipient}`
  : `${r.agent_name} wants to read ${quote(r.memory_title)}`);
export const purposeName = (p) => (p === 'ember chat' ? 'Answering you in chat (ember chat)' : p || 'Not stated');

/* ---------- activity ---------- */
// [what happened, what was tried]; the second is only given when it is not the same words.
const ACTIONS = {
  'memory.search': ['searched memories', 'search memories'], 'memory.list': ['looked through the memory list', 'look through the memory list'],
  'memory.read': ['opened a memory', 'open a memory'], 'memory.history': ['opened a memory’s earlier versions', 'open a memory’s earlier versions'],
  'memory.add': ['added a memory', 'add a memory'], 'memory.update': ['edited a memory', 'edit a memory'],
  'memory.assert': ['marked a memory', 'mark a memory'], 'memory.delete': ['deleted a memory', 'delete a memory'],
  'memory.read.prepare': ['prepared to read a memory', 'prepare to read a memory'], 'memory.read.deliver': ['read a memory'],
  'memory.disclose.prepare': ['prepared to send a memory to a model', 'prepare to send a memory to a model'],
  'memory.disclose.deliver': ['sent a memory to a model', 'send a memory to a model'],
  'grant.preview': ['previewed a permission', 'preview a permission'], 'grant.approve': ['approved sharing', 'approve sharing'],
  'grant.revoke': ['stopped sharing', 'stop sharing'], 'grant.list': ['looked at sharing', 'look at sharing'],
  'access.request': ['asked for access to a memory', 'ask for access to a memory'], 'access.review': ['looked at a request', 'look at a request'],
  'access.list': ['looked at the requests', 'look at the requests'], 'access.deny': ['denied a request', 'deny a request'],
  'audit.read': ['looked at the activity', 'look at the activity'], 'core.status': ['checked the core service', 'check the core service'],
  'session.start': ['connected to Hearth', 'connect to Hearth'],
  'agent.list': ['looked at the list of agents', 'look at the list of agents'], 'agent.register': ['registered an agent', 'register an agent'],
  'agent.disable': ['turned off an agent', 'turn off an agent'], 'agent.set_provider': ['changed the model behind an agent', 'change the model behind an agent'],
  'agent.rotate_credential': ['replaced an agent’s credential', 'replace an agent’s credential'],
  'agent.bind_uid': ['linked an agent to a system account', 'link an agent to a system account'],
  'agent.unbind_uid': ['unlinked an agent from its system account', 'unlink an agent from its system account'],
  'provider.add': ['registered a model', 'register a model'], 'purpose.add': ['registered a purpose', 'register a purpose'],
  'archive.export': ['exported data', 'export data'], 'archive.import': ['imported data', 'import data'],
  'source.authorize': ['allowed a data source', 'allow a data source'], 'source.import': ['imported from a data source', 'import from a data source'],
  'source.open': ['opened an item from a data source', 'open an item from a data source'], 'source.revoke': ['turned off a data source', 'turn off a data source'],
  'owner.call': ['did an admin task', 'do an admin task'], 'owner.initialize': ['set up Hearth', 'set up Hearth'], 'tool.call': ['used a tool', 'use a tool'],
};
export const ACTION_FILTERS = [
  ['memory.read.deliver', 'Read by an agent'], ['memory.disclose.deliver', 'Sent to a model'], ['memory.search', 'Search'],
  ['memory.add', 'Add'], ['memory.update', 'Edit'], ['memory.assert', 'Confirm or mark as wrong'], ['memory.delete', 'Delete'],
  ['access.request', 'Request'], ['access.deny', 'Deny a request'], ['grant.approve', 'Approve sharing'], ['grant.revoke', 'Stop sharing'],
];
const REASONS = {
  grant_valid: 'You approved this', owner_access: 'You did this yourself', no_read_grant: 'Not approved to read', no_disclose_grant: 'Not approved to send to a model',
  grant_revoked: 'Sharing was stopped', grant_expired: 'The permission expired', grant_inactive: 'The permission isn’t active', grant_missing: 'There is no such permission',
  version_not_granted: 'A different version was approved', field_not_granted: 'This part wasn’t approved', purpose_mismatch: 'The purpose doesn’t match what was approved',
  provider_not_approved: 'The model behind it isn’t approved', provider_changed: 'The model behind it has changed', object_deleted: 'The memory was deleted', object_missing: 'There is no such memory',
  not_found: 'Not found', agent_disabled: 'This agent is turned off', agent_unknown: 'Unknown agent', agent_uid_mismatch: 'The system account doesn’t match',
  approved_by_owner: 'Approved by you', revoked_by_owner: 'Stopped by you', deleted_by_owner: 'Deleted by you', request_denied_by_owner: 'Denied by you',
  shown_to_owner: 'Shown to you', request_recorded: 'Recorded, waiting for you', user_confirmed: 'Marked as confirmed by you', disputed: 'Marked as wrong',
  changed_since_preview: 'The content changed after the preview', stale_expected_version: 'The content had already changed', version_conflict: 'The content had already changed', already_inactive: 'It was already inactive',
  grant_epoch_changed: 'Permissions had just changed', authorized_set_evaluated: 'Only searched approved content', recipient_chain_unknown: 'Unclear who would receive the content',
  scope_not_writable: 'Can’t write to this category', invalid_request: 'The request wasn’t valid', limit_exceeded: 'Limit reached', internal_error: 'Internal error',
};
export const reasonName = (r) => REASONS[r] || r || 'Not stated';
export const actorName = (a) => (a.actor_kind === 'owner' ? 'You' : a.actor_kind === 'agent' ? a.actor_name || 'An agent' : a.actor_kind === 'unknown' ? 'An unidentified program' : a.actor_kind);
export function auditTitle(a) {
  const [did, tried = did] = ACTIONS[a.action] || [`did “${a.action}”`, `do “${a.action}”`];
  if (a.result !== 'denied') return `${actorName(a)} ${did}`;
  return `${actorName(a)} tried to ${tried} and ${a.actor_kind === 'owner' ? 'were' : 'was'} denied`;
}
