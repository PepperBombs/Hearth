-- Which system user an agent runs as: one uid per agent and one agent per uid.
-- The numbers belong to the user namespace the core runs in on this host, so
-- they are never exported or imported. A new binding_id ends older sessions.
CREATE TABLE agent_uids (
    agent_id TEXT NOT NULL PRIMARY KEY REFERENCES agents (agent_id),
    uid INTEGER NOT NULL UNIQUE CHECK (
        typeof(uid) = 'integer' AND uid BETWEEN 0 AND 4294967294),
    binding_id TEXT NOT NULL UNIQUE,
    registered_at TEXT NOT NULL
);

-- The kernel's word for who connected; NULL for offline commands and old rows.
ALTER TABLE audit_events ADD COLUMN peer_uid INTEGER;

-- Whose credential was presented when the caller did not prove to be them.
ALTER TABLE audit_events ADD COLUMN claimed_actor_id TEXT;
