ALTER TABLE agent_users ADD COLUMN IF NOT EXISTS destination_chat_id bigint;
ALTER TABLE agent_users ADD COLUMN IF NOT EXISTS location jsonb;
ALTER TABLE agent_users ADD COLUMN IF NOT EXISTS briefing boolean NOT NULL DEFAULT false;
ALTER TABLE agent_users ADD COLUMN IF NOT EXISTS city_key uuid;
ALTER TABLE agent_users ADD COLUMN IF NOT EXISTS city_label text;
ALTER TABLE agent_users ADD COLUMN IF NOT EXISTS city_expires timestamptz;
ALTER TABLE proposals ADD COLUMN IF NOT EXISTS schedule_verified boolean NOT NULL DEFAULT false;
CREATE TABLE IF NOT EXISTS outbox (
 id uuid PRIMARY KEY, owner bigint NOT NULL REFERENCES agent_users(owner),
 kind text NOT NULL CHECK(kind IN ('reminder_delivery','daily_briefing')),
 reminder bigint UNIQUE REFERENCES reminders(id), local_day date,
 due timestamptz NOT NULL, next_try timestamptz NOT NULL,
 state text NOT NULL DEFAULT 'pending' CHECK(state IN
 ('pending','sending','retry','sent','failed','missed','cancelled')),
 attempts integer NOT NULL DEFAULT 0 CHECK(attempts BETWEEN 0 AND 3),
 error_code text, sent_at timestamptz, lease uuid, UNIQUE(owner,local_day),
 CHECK ((kind='reminder_delivery' AND reminder IS NOT NULL AND local_day IS NULL)
 OR (kind='daily_briefing' AND reminder IS NULL AND local_day IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS outbox_ready ON outbox(next_try) WHERE state IN ('pending','sending','retry');
CREATE TABLE IF NOT EXISTS traces(
 id uuid PRIMARY KEY, request_id uuid NOT NULL, owner bigint NOT NULL, started timestamptz NOT NULL,
 kind text NOT NULL, route text NOT NULL
);
CREATE INDEX IF NOT EXISTS traces_owner ON traces(owner,started DESC);
CREATE TABLE IF NOT EXISTS spans(
 trace_id uuid REFERENCES traces(id) ON DELETE CASCADE, seq int,
 component text NOT NULL, operation text NOT NULL, duration_ms int NOT NULL,
 status text NOT NULL, tool text, error_code text, input_tokens int, output_tokens int,
 PRIMARY KEY(trace_id,seq)
);
