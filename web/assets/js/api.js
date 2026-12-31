// The only module that knows the HTTP contract (/api/v1, docs/WEB_API.md version 1).
// Only the per-tab token is persisted, in sessionStorage. Login codes and memory content never are.

const BASE = '/api/v1';
const TOKEN_KEY = 'hearth-csrf';

export class ApiError extends Error {
  constructor(code, { status = 0 } = {}) {
    super(code);
    this.name = 'ApiError';
    this.code = code;
    this.status = status;
  }
}

/* ---------- the per-tab secret ---------- */
let token = null;
try { token = sessionStorage.getItem(TOKEN_KEY); } catch { /* storage blocked: memory only */ }
let onSignedOut = () => {};
export const whenSignedOut = (run) => { onSignedOut = run; };
let onSilentCore = () => {};
export const whenCoreIsSilent = (run) => { onSilentCore = run; };
export const hasToken = () => Boolean(token);

function keepToken(value) {
  token = typeof value === 'string' && value ? value : null;
  try {
    if (token) sessionStorage.setItem(TOKEN_KEY, token);
    else sessionStorage.removeItem(TOKEN_KEY);
  } catch { /* storage blocked: memory only */ }
}

const ERROR_TEXT = {
  core_unavailable: 'Hearth’s data service, which keeps your memories, isn’t responding. Memories and sharing don’t work for now. Try again in a moment.',
  no_answer: 'Hearth didn’t answer in time. Try again in a moment.',
  ember_unavailable: 'Can’t reach Ember. The other pages still work.',
  model_unavailable: 'Ember is running, but the model on this computer isn’t available right now.',
  unauthenticated: 'You’ve been signed out. Enter a new sign-in code.',
  login_code_rejected: 'That code is wrong, expired or already used.',
  origin_rejected: 'This page was opened from a place that isn’t allowed. Open Hearth’s own address directly.',
  host_rejected: 'This address doesn’t match. Most likely the forwarded port differs from Hearth’s port.',
  forbidden: 'Hearth doesn’t allow this.',
  not_found: 'We couldn’t find this. It may have been deleted or already handled.',
  version_conflict: 'This was just changed elsewhere. Your changes are not saved yet.',
  conflict: 'The content changed while you were looking. Nothing was done.',
  already_decided: 'This was already decided. Nothing was done now.',
  recipient_not_declared: 'Nobody is declared as the recipient behind this agent, so nothing can be approved for it. Declare one in the command line first.',
  request_outdated: 'This request can’t be approved any more. The agent has to ask again, so you can only deny it.',
  conversation_busy: 'An answer is still in progress in this chat.',
  invalid_request: 'Something you entered isn’t valid. Check it and try again.',
  outcome_unknown: 'The request was sent, but no result came back, so we don’t know if it worked. It may still happen.',
  limit_exceeded: 'The limit has been reached. Nothing was changed.',
  body_too_large: 'This is too long.',
  timeout: 'It took too long, so this answer was stopped.',
  internal_error: 'Something went wrong inside Hearth.',
  network_error: 'Can’t reach Hearth. It may not be running.',
  offline: 'Your browser is offline.',
  invalid_response: 'The answer from Hearth couldn’t be read.',
};

// The server's `message` is never shown to the owner.
export function errorText(err) {
  if (!(err instanceof ApiError)) return 'Something went wrong.';
  return ERROR_TEXT[err.code] || `Something went wrong (${err.code}).`;
}

// Each limit is longer than the gateway's own (docs/WEB_API.md), whose answer says more.
// They only count when the gateway itself is stuck.
const WAIT = { read: 40000, write: 65000, status: 15000, session: 15000, turn: 30000 };
const SILENCE = 45000; // a stream says something every 15 seconds, however long the model takes

// Requests under way. Ending one for good makes it fail like a signed-out one, which every
// caller drops without a word, so nothing late reaches the page.
const underWay = new Set();
const endAll = (which) => { for (const r of [...underWay]) if (which(r)) r.end('gone'); };
export const abandonReads = () => endAll((r) => r.read);

// `changes`: the call writes something, so a lost answer means the outcome is unknown.
async function request(path, { method = 'GET', body, signal, stream = false, changes = method !== 'GET', wait = changes ? WAIT.write : WAIT.read, latest = false, lasting = false } = {}) {
  const isLogin = path === '/session' && method === 'POST';
  const headers = { Accept: stream ? 'text/event-stream' : 'application/json' };
  if (token && !isLogin) headers['X-Hearth-CSRF'] = token;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const sentWith = token;
  const place = latest ? path.split('?')[0] : null;
  if (latest) endAll((r) => r.place === place);
  const abort = new AbortController();
  let why = null;
  let timer = null;
  const mine = {
    read: !lasting && method === 'GET' && path !== '/status' && path !== '/session',
    place,
    end(reason) { why ||= reason; abort.abort(); },
    allow(ms) { clearTimeout(timer); timer = setTimeout(() => mine.end('late'), ms); },
    over() { clearTimeout(timer); underWay.delete(mine); signal?.removeEventListener('abort', left); },
    failed(code) {
      if (why === 'gone') return new ApiError('unauthenticated');
      if (why === 'left') return new DOMException('left', 'AbortError');
      return new ApiError(why === 'late' && code !== 'outcome_unknown' ? 'no_answer' : code);
    },
  };
  function left() { mine.end('left'); }
  if (signal?.aborted) left();
  signal?.addEventListener('abort', left);
  underWay.add(mine);
  mine.allow(wait);
  let keep = false;
  try {
    let res;
    try {
      res = await fetch(BASE + path, {
        method, headers, signal: abort.signal, credentials: 'same-origin', cache: 'no-store', redirect: 'error',
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch {
      throw mine.failed(changes ? 'outcome_unknown' : navigator.onLine === false ? 'offline' : 'network_error');
    }
    if (!res.ok) {
      const code = await readError(res) || (res.status === 503 ? 'core_unavailable' : 'internal_error');
      if (why) throw mine.failed(changes ? 'outcome_unknown' : code);
      if (res.status === 401 && !isLogin) {
        // A late answer to a request made before a new login must not end the new session.
        if (sentWith === token) { keepToken(null); mine.over(); endAll(() => true); onSignedOut(); }
        throw new ApiError('unauthenticated', { status: 401 });
      }
      if (code === 'core_unavailable') onSilentCore();
      throw new ApiError(code, { status: res.status });
    }
    if (stream) { keep = true; mine.allow(SILENCE); return { body: res.body, mine }; }
    if (res.status === 204) return null;
    try {
      return await res.json();
    } catch {
      throw mine.failed(changes ? 'outcome_unknown' : 'invalid_response');
    }
  } finally { if (!keep) mine.over(); }
}

async function readError(res) {
  try {
    const code = (await res.json())?.error?.code;
    return typeof code === 'string' ? code : '';
  } catch {
    return '';
  }
}

function queryString(params) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params || {})) {
    if (v !== undefined && v !== null && v !== '') q.set(k, String(v));
  }
  const s = q.toString();
  return s ? '?' + s : '';
}

// One screenful. A filtered page may be empty and still have a successor, so keep going a little.
async function pageOf(path, params, make, { limit = 100, cursor = null } = {}) {
  const items = [];
  for (let n = 0; n < 5; n++) {
    const data = await request(path + queryString({ ...params, limit, cursor }), { latest: true });
    items.push(...(Array.isArray(data?.items) ? data.items : []).map(make));
    cursor = data?.next_cursor || null;
    if (!cursor || items.length) break;
  }
  return { items, next: cursor };
}

// Everything, up to a cap that keeps one request from hanging the page.
async function collect(path, params, make, { limit = 100, maxPages = 20, lasting = false } = {}) {
  const out = [];
  let cursor = null;
  for (let n = 0; n < maxPages; n++) {
    const data = await request(path + queryString({ ...params, limit, cursor }), { lasting });
    out.push(...(Array.isArray(data?.items) ? data.items : []).map(make));
    cursor = data?.next_cursor || null;
    if (!cursor) break;
  }
  out.incomplete = Boolean(cursor);
  return out;
}

/* ---------- session ---------- */
function readSession(data) {
  const on = data?.authenticated === true;
  if (on && data.csrf_token) keepToken(data.csrf_token);
  if (!on) keepToken(null);
  return { authenticated: on && Boolean(token), devFixture: data?.dev_fixture === true };
}
export const getSession = async () => readSession(await request('/session', { wait: WAIT.session }));
export const login = async (code) => readSession(await request('/session', { method: 'POST', body: { code }, changes: false, wait: WAIT.session }));
export async function logout() {
  // This tab forgets its half either way, so it is signed out even if the server did not answer.
  // A browser allows few connections at a time, so those that wait for something else end first.
  endAll(() => true);
  try { await request('/session', { method: 'DELETE', wait: WAIT.session }); } finally { keepToken(null); }
}

/* ---------- status ---------- */
export async function getStatus() {
  const raw = await request('/status', { wait: WAIT.status });
  const part = (v) => {
    const state = typeof v?.state === 'string' ? v.state : 'unknown';
    return { state, available: state === 'unknown' ? null : state === 'ok' };
  };
  return {
    dev_fixture: raw?.dev_fixture === true,
    core: { ...part(raw?.core), mode: raw?.core?.mode ?? null, isolated: raw?.core?.agents_isolated_from_each_other ?? null },
    ember: part(raw?.ember),
    model: { ...part(raw?.model), name: typeof raw?.model?.name === 'string' ? raw.model.name : null },
  };
}

// The registered name is lower case and unique; the owner knows the assistant as Ember.
const shownName = (name) => (name === 'ember' ? 'Ember' : typeof name === 'string' ? name : '');
const partyName = (recipient, name) => (String(recipient || '').startsWith('agent:') ? shownName(name) : name || '');

/* ---------- memories ---------- */
const at = (...parts) => '/' + parts.map((p, i) => (i % 2 ? encodeURIComponent(p) : p)).join('/');

export const listMemories = ({ q, status, scope, kind } = {}, cursor) => pageOf('/memories', { q, status, scope, kind }, normalizeMemory, { cursor });
export const listScopes = () => collect('/scopes', {}, (x) => ({ scope: String(x?.scope ?? ''), count: Number(x?.count) || 0 }));
export const getMemory = async (id, version) => normalizeMemory(await request(at('memories', id) + queryString({ version })));
export const listVersions = (id) => collect(at('memories', id, 'versions'), {}, normalizeMemory);

export async function createMemory(input) {
  return normalizeMemory(await request('/memories', { method: 'POST', body: input }));
}

export async function updateMemory(id, input) {
  return normalizeMemory(await request('/memories/' + encodeURIComponent(id), { method: 'PATCH', body: input }));
}

export async function confirmMemory(id, { version } = {}) {
  return normalizeMemory(await request('/memories/' + encodeURIComponent(id) + '/confirm', { method: 'POST', body: { version } }));
}

export async function disputeMemory(id, { version } = {}) {
  return normalizeMemory(await request('/memories/' + encodeURIComponent(id) + '/dispute', { method: 'POST', body: { version } }));
}

export async function deleteMemory(id) {
  return request('/memories/' + encodeURIComponent(id), { method: 'DELETE' });
}

function normalizeAuthor(raw) {
  if (raw && typeof raw === 'object') {
    const kind = typeof raw.kind === 'string' ? raw.kind : 'unknown';
    return {
      kind,
      id: typeof raw.id === 'string' ? raw.id : '',
      name: shownName(raw.name) || null,
    };
  }
  if (typeof raw === 'string' && raw) {
    if (raw === 'owner' || raw.startsWith('owner:')) return { kind: 'owner', id: raw === 'owner' ? '' : raw.slice(6), name: null };
    if (raw.startsWith('import')) return { kind: 'import', id: '', name: null };
    if (raw.startsWith('agent:')) return { kind: 'agent', id: raw.slice(6), name: raw.slice(6) || null };
    return { kind: raw, id: '', name: null };
  }
  return { kind: 'unknown', id: '', name: null };
}

function normalizeMemory(raw) {
  const o = raw && typeof raw === 'object' ? raw : {};
  const id = o.memory_id || o.id || '';
  const statusRaw = typeof o.status === 'string' ? o.status
    : typeof o.assertion_status === 'string' ? o.assertion_status : 'agent_claim';
  return {
    ...o,
    id,
    memory_id: id,
    type: 'memory',
    title: typeof o.title === 'string' ? o.title : '',
    body: typeof o.body === 'string' ? o.body : '',
    snippet: typeof o.snippet === 'string' ? o.snippet : '',
    kind: typeof o.kind === 'string' ? o.kind : 'fact',
    scope: typeof o.scope === 'string' ? o.scope : '',
    evidence: typeof o.evidence === 'string' ? o.evidence : null,
    status: statusRaw || 'agent_claim',
    version: Number.isFinite(Number(o.version)) ? Number(o.version) : 1,
    current_version: Number.isFinite(Number(o.current_version)) ? Number(o.current_version) : Number(o.version) || 1,
    author: normalizeAuthor(o.author),
    occurred_at: o.occurred_at || null,
    created_at: o.created_at || null,
    superseded_by: o.superseded_by ?? null,
    origin: o.origin ? { ...o.origin, agent_name: shownName(o.origin.agent_name) || 'an agent' } : null,
  };
}

/* ---------- grants ---------- */
export const listGrants = ({ effective_state, memory_id, agent_id } = {}) => collect('/grants', { effective_state, memory_id, agent_id }, normalizeGrant);
export const listAgents = () => collect('/agents', {}, normalizeAgent);

/* ---------- agents ---------- */
function normalizeAgent(x) {
  return {
    ...x, id: x.agent_id, type: 'agent', name: shownName(x.name) || x.agent_id, recipient_declared: x.recipient_declared === true,
    propose_scopes: Array.isArray(x.propose_scopes) ? x.propose_scopes : [], may_request_access: x.may_request_access === true,
    former_write_scopes: Array.isArray(x.former_write_scopes) ? x.former_write_scopes : [],
  };
}
export const setProposing = (id, scope, allowed) => request(at('agents', id, 'proposing'), { method: 'POST', body: { scope, allowed } });
export const setRequesting = (id, allowed) => request(at('agents', id, 'requesting'), { method: 'POST', body: { allowed } });
export const disableAgent = (id) => request(at('agents', id, 'disable'), { method: 'POST', body: {} });

/* ---------- proposals ---------- */
export const listProposals = ({ state } = {}, cursor) => pageOf('/proposals', { state }, normalizeProposal, { cursor });
// `lasting`: also wanted after the owner has gone to another page.
export const waitingProposals = (lasting = false) => collect('/proposals', { state: 'pending' }, normalizeProposal, { lasting });
export const allProposals = () => collect('/proposals', {}, normalizeProposal);
export const getProposal = async (id) => normalizeProposal(await request(at('proposals', id)));
export const rejectProposal = (id) => request(at('proposals', id, 'reject'), { method: 'POST', body: {} });
// The digest goes back exactly as it came: it binds the decision to what was shown.
export const approveProposal = (id, { digest, revokeOlder = false, correction = null, replaces = null }) => request(at('proposals', id, 'approve'), {
  method: 'POST',
  body: { digest, revoke_older_grants: revokeOlder, ...(correction ? { correction } : {}), ...(replaces ? { replaces_memory_id: replaces } : {}) },
});

function normalizeProposal(raw) {
  const o = raw && typeof raw === 'object' ? raw : {};
  const text = (v) => (typeof v === 'string' ? v : '');
  const named = (x) => ({ ...x, agent_name: shownName(x.agent_name) || x.agent_id || '' });
  return {
    ...o, id: o.proposal_id || '', type: 'proposal', agent_name: shownName(o.agent_name) || o.agent_id || 'An agent',
    title: text(o.title), body: text(o.body), evidence: o.evidence ?? null, occurred_at: o.occurred_at || null, state: text(o.state) || 'pending',
    conflicts: (Array.isArray(o.conflicts) ? o.conflicts : []).map((x) => (typeof x === 'string' ? { type: x } : named(x))),
    older_grants: (Array.isArray(o.older_grants) ? o.older_grants : []).map((x) => ({ ...named(x), gives_access: x.gives_access === true })), current: o.current ?? null,
  };
}

// A preview changes nothing, so losing its answer is an ordinary failure.
export const previewGrant = async (input) => readPreview(await request('/grants/preview', { method: 'POST', body: input, changes: false }));
// Only display names change here. The proposal and digest go back exactly as they came.
function readPreview(p) {
  if (!p || typeof p !== 'object' || !p.proposal || !p.digest) return null;
  return { ...p, agent_name: shownName(p.agent_name) || p.proposal.agent_id, recipient_chain: (Array.isArray(p.recipient_chain) ? p.recipient_chain : []).map((x) => ({ ...x, recipient_name: partyName(x.recipient, x.recipient_name) })) };
}
export const createGrant = ({ proposal, digest }) => request('/grants', { method: 'POST', body: { proposal, digest } });

export async function revokeGrant(id) {
  return normalizeGrant(await request('/grants/' + encodeURIComponent(id) + '/revoke', { method: 'POST', body: {} }));
}

function normalizeGrant(raw) {
  const o = raw && typeof raw === 'object' ? raw : {};
  const id = o.grant_id || o.id || '';
  const effective = o.effective_state || o.state || '';
  return {
    ...o,
    id,
    grant_id: id,
    type: 'grant',
    agent_name: shownName(o.agent_name) || o.agent_id || '',
    agent_id: o.agent_id || '',
    memory_id: o.memory_id || '',
    memory_title: typeof o.memory_title === 'string' ? o.memory_title : '',
    version: Number(o.version) || 1,
    scope: o.scope || '',
    fields: Array.isArray(o.fields) ? o.fields : [],
    purpose: o.purpose || '',
    action: o.action || '',
    recipient: o.recipient || '',
    recipient_name: partyName(o.recipient, o.recipient_name),
    not_before: o.not_before || null,
    state: o.state || effective,
    effective_state: effective,
    created_at: o.created_at || null,
    approved_at: o.approved_at || null,
    expires_at: o.expires_at || null,
    revoked_at: o.revoked_at || null,
    gives_access: effective === 'active' && o.gives_access !== false,
    still_needed: Array.isArray(o.still_needed) ? o.still_needed : [],
    ended_by: o.ended_by || null,
  };
}

/* ---------- grant requests ---------- */
export const listGrantRequests = () => collect('/grant-requests', {}, normalizeGrantRequest);

export async function getGrantRequest(id) {
  return normalizeGrantRequest(await request('/grant-requests/' + encodeURIComponent(id)));
}

export async function approveGrantRequest(id, { proposal, digest }) {
  return request('/grant-requests/' + encodeURIComponent(id) + '/approve', {
    method: 'POST',
    body: { proposal, digest },
  });
}

export async function denyGrantRequest(id) {
  return request('/grant-requests/' + encodeURIComponent(id) + '/deny', { method: 'POST', body: {} });
}

function normalizeGrantRequest(raw) {
  const o = raw && typeof raw === 'object' ? raw : {};
  const id = o.access_request_id || o.request_id || o.id || '';
  const preview = readPreview(o.preview);
  const proposal = preview && preview.proposal && typeof preview.proposal === 'object' ? preview.proposal : null;
  const agentName = shownName(o.agent_name || preview?.agent_name) || o.agent_id || '';
  return {
    ...o,
    id,
    access_request_id: id,
    type: 'grant_request',
    agent_name: agentName,
    agent_id: o.agent_id || proposal?.agent_id || '',
    memory_id: o.memory_id || proposal?.memory_id || '',
    memory_title: o.memory_title || preview?.content?.title || '',
    version: Number(o.version ?? proposal?.version) || 1,
    scope: o.scope || preview?.scope || '',
    fields: Array.isArray(o.fields) ? o.fields : (proposal?.fields || []),
    purpose: o.purpose || proposal?.purpose || '',
    action: o.action || proposal?.action || '',
    recipient: o.recipient || proposal?.recipient || '',
    recipient_name: partyName(o.recipient, o.recipient_name),
    state: o.state || o.status || 'pending',
    created_at: o.created_at || null,
    duration_seconds: o.duration_seconds ?? null,
    cannot_approve: o.cannot_approve || null,
    preview,
  };
}

/* ---------- audit ---------- */
export const listAudit = ({ actor, result, action, memory_id, grant_id } = {}, cursor) => pageOf('/audit', { actor, result, action, memory_id, grant_id }, normalizeAudit, { cursor });

function normalizeAudit(raw) {
  const o = raw && typeof raw === 'object' ? raw : {};
  return {
    ...o,
    type: 'audit',
    id: o.seq != null ? 'a' + o.seq : o.audit_id || o.request_id || o.id || '',
    seq: o.seq ?? null,
    occurred_at: o.occurred_at || o.at || null,
    actor_kind: o.actor_kind || '',
    actor_id: o.actor_id || '',
    actor_name: shownName(o.actor_name),
    action: o.action || '',
    memory_id: o.memory_id || '',
    version: o.version ?? null,
    grant_id: o.grant_id || '',
    proposal_id: o.proposal_id || '',
    purpose: o.purpose || '',
    recipient: o.recipient || '',
    recipient_name: partyName(o.recipient, o.recipient_name),
    result: o.result || '',
    reason: o.reason || '',
    request_id: o.request_id || '',
    claimed_actor_id: o.claimed_actor_id ?? null,
  };
}

/* ---------- Ember ---------- */
export const listConversations = () => collect('/ember/conversations', {}, normalizeConversation);

export async function createConversation() {
  return normalizeConversation(await request('/ember/conversations', { method: 'POST', body: {} }));
}

export async function getConversation(id, before) {
  const conv = normalizeConversation(await request('/ember/conversations/' + encodeURIComponent(id) + queryString({ before })));
  if (conv.messages.some((m) => m.reason === 'core_unavailable')) onSilentCore();
  return conv;
}

export async function deleteConversation(id) {
  return request('/ember/conversations/' + encodeURIComponent(id), { method: 'DELETE' });
}

export async function cancelConversation(id) {
  return request('/ember/conversations/' + encodeURIComponent(id) + '/cancel', { method: 'POST', body: {} });
}

function normalizeConversation(raw) {
  const o = raw && typeof raw === 'object' ? raw : {};
  const id = o.conversation_id || o.id || '';
  const messages = Array.isArray(o.messages) ? o.messages.map(normalizeMessage) : [];
  return {
    ...o,
    id,
    conversation_id: id,
    title: typeof o.title === 'string' && o.title ? o.title : 'New chat',
    created_at: o.created_at || null,
    updated_at: o.updated_at || o.created_at || null,
    busy: o.busy === true,
    messages,
    before: typeof o.before === 'string' && o.before ? o.before : null,
  };
}

export function normalizeMessage(raw) {
  const o = raw && typeof raw === 'object' ? raw : {};
  const role = o.role === 'assistant' || o.role === 'ember' ? 'assistant'
    : o.role === 'system' || o.role === 'hearth' ? 'system'
    : o.role === 'user' || o.role === 'me' ? 'user' : o.role || 'assistant';
  const withheld = o.withheld === true;
  return {
    ...o,
    id: o.message_id || o.id || '',
    role,
    text: withheld ? '' : (typeof o.text === 'string' ? o.text : typeof o.content === 'string' ? o.content : ''),
    created_at: o.created_at || o.at || null,
    sources: withheld ? [] : (Array.isArray(o.sources) ? o.sources.map(normalizeSource) : []),
    withheld,
    reason: typeof o.reason === 'string' ? o.reason : '',
    stop_reason: typeof o.stop_reason === 'string' ? o.stop_reason : '',
  };
}

function normalizeSource(raw) {
  const o = raw && typeof raw === 'object' ? raw : {};
  return {
    memory_id: o.memory_id || o.id || '',
    title: typeof o.title === 'string' ? o.title : null,
    version: o.version ?? null,
    status: typeof o.status === 'string' ? o.status : null,
    scope: typeof o.scope === 'string' ? o.scope : null,
  };
}

// Streams one turn. `on(event, data)` gets status, tool_call, sources and delta.
// Resolves with the final message from `done`, which replaces anything shown before.
// Throws on `error` or a cut connection; the caller then re-reads the conversation.
export async function sendMessage(conversationId, text, { on, onStart, signal } = {}) {
  const { body: said, mine } = await request('/ember/conversations/' + encodeURIComponent(conversationId) + '/messages', {
    method: 'POST', body: { text }, stream: true, signal, wait: WAIT.turn,
  });
  onStart?.();
  if (!said) { mine.over(); throw new ApiError('ember_unavailable'); }
  const reader = said.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = '';
  let final = null;
  const take = (frame) => {
    let event = '';
    let data = '';
    for (const line of frame.split('\n')) {
      if (line.startsWith('event:')) event = line.slice(6).trim();
      else if (line.startsWith('data:')) data += line.slice(5).trim();
    }
    if (!event || !data) return; // comments keep the connection alive
    let body;
    try { body = JSON.parse(data); } catch { throw new ApiError('invalid_response'); }
    if (event === 'done') final = normalizeMessage(body.message);
    else if (event === 'error') throw new ApiError(typeof body.code === 'string' ? body.code : 'internal_error');
    else if (event === 'sources') on?.('sources', { sources: (Array.isArray(body.sources) ? body.sources : []).map(normalizeSource) });
    else on?.(event, body);
  };
  try {
    while (!final) {
      const { value, done } = await reader.read();
      if (done) break;
      mine.allow(SILENCE);
      buffer = (buffer + value).replace(/\r\n/g, '\n');
      let cut;
      while (!final && (cut = buffer.indexOf('\n\n')) >= 0) {
        const frame = buffer.slice(0, cut);
        buffer = buffer.slice(cut + 2);
        take(frame);
      }
    }
  } catch (e) {
    if (e instanceof ApiError) throw e;
    throw mine.failed('ember_unavailable');
  } finally {
    mine.over();
    reader.cancel().catch(() => {});
  }
  if (!final) throw new ApiError('ember_unavailable');
  return final;
}
