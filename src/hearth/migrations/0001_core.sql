CREATE TABLE owners (
    owner_id TEXT PRIMARY KEY,
    singleton INTEGER NOT NULL UNIQUE CHECK (singleton = 1),
    created_at TEXT NOT NULL
);

CREATE TABLE agents (
    agent_id TEXT PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL CHECK (status IN ('active', 'disabled')),
    -- 'none' (no model behind the agent), 'unknown', or a registered 'provider:<id>'
    model_provider TEXT NOT NULL DEFAULT 'unknown',
    grant_epoch INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE agent_write_scopes (
    agent_id TEXT NOT NULL REFERENCES agents (agent_id),
    scope TEXT NOT NULL,
    PRIMARY KEY (agent_id, scope)
);

-- Only sha256 digests of 256-bit random tokens are stored.
CREATE TABLE credentials (
    credential_id TEXT PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE CHECK (length(token_hash) = 64),
    principal_kind TEXT NOT NULL CHECK (principal_kind IN ('owner', 'agent')),
    principal_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    revoked_at TEXT
);

CREATE TABLE purposes (
    purpose TEXT PRIMARY KEY,
    created_at TEXT NOT NULL
);

CREATE TABLE providers (
    recipient TEXT PRIMARY KEY CHECK (recipient LIKE 'provider:%'),
    created_at TEXT NOT NULL
);

CREATE TABLE memories (
    memory_id TEXT PRIMARY KEY,
    scope TEXT NOT NULL,
    current_version INTEGER NOT NULL CHECK (current_version >= 1),
    -- The only agent allowed to append versions; NULL means owner-managed.
    writer_agent_id TEXT REFERENCES agents (agent_id),
    created_at TEXT NOT NULL
);

CREATE TRIGGER memories_scope_immutable BEFORE UPDATE OF memory_id, scope ON memories
BEGIN SELECT RAISE(ABORT, 'memory scope is immutable'); END;

CREATE TABLE memory_versions (
    memory_id TEXT NOT NULL REFERENCES memories (memory_id),
    version INTEGER NOT NULL CHECK (version >= 1),
    kind TEXT NOT NULL CHECK (kind IN (
        'event', 'fact', 'preference', 'decision', 'relation',
        'project_context', 'goal', 'working')),
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    evidence TEXT,
    occurred_at TEXT,
    author_kind TEXT NOT NULL CHECK (author_kind IN ('owner', 'agent', 'import')),
    author_id TEXT NOT NULL,
    asserted_status TEXT NOT NULL CHECK (asserted_status IN (
        'agent_claim', 'inference', 'user_confirmed', 'disputed', 'unverified_import')),
    superseded_by INTEGER,
    created_at TEXT NOT NULL,
    PRIMARY KEY (memory_id, version)
);

CREATE TRIGGER memory_versions_immutable
BEFORE UPDATE OF memory_id, version, kind, title, body, evidence, occurred_at,
    author_kind, author_id, created_at ON memory_versions
BEGIN SELECT RAISE(ABORT, 'memory versions are immutable'); END;

-- Folders the owner allowed to be scanned. Paths stay local and are never exported.
CREATE TABLE source_roots (
    root_label TEXT PRIMARY KEY,
    path TEXT NOT NULL,
    scope TEXT NOT NULL,
    kind TEXT NOT NULL,
    authorized_at TEXT NOT NULL,
    revoked_at TEXT
);

CREATE TABLE sources (
    source_key TEXT PRIMARY KEY,
    root_label TEXT NOT NULL,
    source_uri TEXT NOT NULL,
    memory_id TEXT NOT NULL UNIQUE REFERENCES memories (memory_id)
);

CREATE TABLE source_revisions (
    source_key TEXT NOT NULL REFERENCES sources (source_key),
    version INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    front_matter TEXT NOT NULL,
    modified_at TEXT NOT NULL,
    PRIMARY KEY (source_key, version)
);

-- Content-free deletion records. Values are ids or sha256 digests.
CREATE TABLE tombstones (
    kind TEXT NOT NULL CHECK (kind IN ('memory', 'source', 'content')),
    value TEXT NOT NULL,
    deleted_at TEXT NOT NULL,
    PRIMARY KEY (kind, value)
);

CREATE TABLE access_requests (
    access_request_id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL REFERENCES agents (agent_id),
    memory_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    fields TEXT NOT NULL,
    purpose TEXT NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('read', 'disclose')),
    recipient TEXT NOT NULL,
    duration_seconds INTEGER NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('pending', 'approved', 'denied')),
    created_at TEXT NOT NULL,
    decided_at TEXT
);

-- No foreign key to memories: a grant row outlives a deleted memory as history.
CREATE TABLE grants (
    grant_id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL REFERENCES agents (agent_id),
    memory_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    scope TEXT NOT NULL,
    fields TEXT NOT NULL,
    purpose TEXT NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('read', 'disclose')),
    recipient TEXT NOT NULL,
    not_before TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('active', 'revoked', 'imported_inactive')),
    created_at TEXT NOT NULL,
    approved_at TEXT, -- by the owner of this database; NULL for imported rows
    revoked_at TEXT,
    CHECK ((state = 'imported_inactive') = (approved_at IS NULL))
);

CREATE INDEX grants_lookup ON grants (agent_id, state, action, purpose, recipient);

CREATE TRIGGER grants_binding_immutable
BEFORE UPDATE OF grant_id, agent_id, memory_id, version, scope, fields, purpose,
    action, recipient, not_before, expires_at, created_at, approved_at ON grants
BEGIN SELECT RAISE(ABORT, 'grant binding is immutable'); END;

CREATE TRIGGER grants_never_reactivated BEFORE UPDATE OF state ON grants
WHEN NEW.state = 'active' OR OLD.state != 'active'
BEGIN SELECT RAISE(ABORT, 'grants cannot be reactivated'); END;

CREATE TABLE audit_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    occurred_at TEXT NOT NULL,
    request_id TEXT NOT NULL,
    actor_kind TEXT NOT NULL CHECK (actor_kind IN ('owner', 'agent', 'unknown')),
    actor_id TEXT,
    action TEXT NOT NULL,
    memory_id TEXT,
    version INTEGER,
    grant_id TEXT,
    purpose TEXT,
    recipient TEXT,
    result TEXT NOT NULL CHECK (result IN ('allowed', 'released', 'denied')),
    reason TEXT NOT NULL
);

CREATE TRIGGER audit_no_update BEFORE UPDATE ON audit_events
BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END;
CREATE TRIGGER audit_no_delete BEFORE DELETE ON audit_events
BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END;
