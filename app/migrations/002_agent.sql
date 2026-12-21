CREATE TABLE IF NOT EXISTS agent_users (
    owner BIGINT PRIMARY KEY, timezone TEXT
);
CREATE TABLE IF NOT EXISTS proposals (
    id UUID PRIMARY KEY, owner BIGINT NOT NULL REFERENCES agent_users(owner),
    message_id BIGINT NOT NULL, body TEXT NOT NULL CHECK (length(body) BETWEEN 1 AND 500),
    due TIMESTAMPTZ NOT NULL, timezone TEXT NOT NULL,
    expires TIMESTAMPTZ NOT NULL DEFAULT (clock_timestamp() + interval '5 minutes'),
    state TEXT NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','done','cancelled','expired')),
    UNIQUE (owner,message_id), UNIQUE(owner,id)
);
CREATE UNIQUE INDEX IF NOT EXISTS agent_one_pending ON proposals(owner) WHERE state='pending';
CREATE TABLE IF NOT EXISTS reminders (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    owner BIGINT NOT NULL, proposal UUID UNIQUE NOT NULL, body TEXT NOT NULL,
    due TIMESTAMPTZ NOT NULL, timezone TEXT NOT NULL,
    FOREIGN KEY(owner,proposal) REFERENCES proposals(owner,id)
);
CREATE TABLE IF NOT EXISTS agent_audit (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, owner BIGINT NOT NULL,
    request_id UUID NOT NULL, started TIMESTAMPTZ NOT NULL, action TEXT NOT NULL,
    summary TEXT NOT NULL, validation TEXT NOT NULL, outcome TEXT NOT NULL,
    reason TEXT NOT NULL, duration_ms INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS agent_latest ON agent_audit(owner,id DESC);
