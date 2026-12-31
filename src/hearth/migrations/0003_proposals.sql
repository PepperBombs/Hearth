-- How often the owner has declared another recipient behind an agent. A grant counts only
-- under the declaration it was approved for, so declaring one never revives old grants.
ALTER TABLE agents ADD COLUMN declaration INTEGER NOT NULL DEFAULT 0;
ALTER TABLE grants ADD COLUMN declaration INTEGER NOT NULL DEFAULT 0;

-- The same trigger as before, with the declaration as part of the binding.
DROP TRIGGER grants_binding_immutable;
CREATE TRIGGER grants_binding_immutable
BEFORE UPDATE OF grant_id, agent_id, memory_id, version, scope, fields, purpose,
    action, recipient, not_before, expires_at, created_at, approved_at, declaration ON grants
BEGIN SELECT RAISE(ABORT, 'grant binding is immutable'); END;

-- Used when a call names no purpose. NULL means that such a call finds nothing.
ALTER TABLE agents ADD COLUMN purpose TEXT REFERENCES purposes (purpose);

-- Where an agent may propose. agent_write_scopes is history: nothing decides by it any more,
-- and neither does memories.writer_agent_id.
CREATE TABLE agent_propose_scopes (
    agent_id TEXT NOT NULL REFERENCES agents (agent_id),
    scope TEXT NOT NULL,
    allowed_at TEXT NOT NULL,
    PRIMARY KEY (agent_id, scope)
);

-- What agents want the owner to remember. Not a memory: never searched, shared or exported.
CREATE TABLE proposals (
    proposal_id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL REFERENCES agents (agent_id),
    scope TEXT NOT NULL,
    target_memory_id TEXT, -- NULL for a new memory
    base_version INTEGER,
    kind TEXT NOT NULL CHECK (kind IN (
        'event', 'fact', 'preference', 'decision', 'relation',
        'project_context', 'goal', 'working')),
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    evidence TEXT,
    occurred_at TEXT,
    created_at TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('pending', 'approved', 'corrected', 'rejected')),
    decided_at TEXT,
    result_memory_id TEXT,
    result_version INTEGER,
    CHECK ((target_memory_id IS NULL) = (base_version IS NULL)),
    CHECK ((state = 'pending') = (decided_at IS NULL)),
    CHECK ((state IN ('approved', 'corrected')) = (result_memory_id IS NOT NULL)),
    CHECK ((result_memory_id IS NULL) = (result_version IS NULL))
);

CREATE INDEX proposals_waiting ON proposals (agent_id, state);
CREATE UNIQUE INDEX proposals_result ON proposals (result_memory_id, result_version);

CREATE TRIGGER proposals_content_immutable
BEFORE UPDATE OF proposal_id, agent_id, scope, target_memory_id, base_version, kind, title,
    body, evidence, occurred_at, created_at ON proposals
BEGIN SELECT RAISE(ABORT, 'proposals are immutable'); END;

CREATE TRIGGER proposals_decided_once BEFORE UPDATE OF state ON proposals
WHEN OLD.state != 'pending'
BEGIN SELECT RAISE(ABORT, 'a proposal is decided once'); END;

ALTER TABLE audit_events ADD COLUMN proposal_id TEXT;
