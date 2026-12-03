CREATE TABLE IF NOT EXISTS conversations (
    session_id    TEXT PRIMARY KEY,
    user_id       TEXT NOT NULL,
    agent_version TEXT NOT NULL,
    started_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    turns         INTEGER NOT NULL DEFAULT 0,
    total_cost_usd REAL NOT NULL DEFAULT 0,
    total_seconds REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES conversations(session_id),
    role       TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content    TEXT NOT NULL,
    trace_id   TEXT NOT NULL,
    created_at TEXT NOT NULL
);
-- one row per observation of the turn: model calls (kind 'generation') and tool calls (kind 'tool')
CREATE TABLE IF NOT EXISTS steps (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    TEXT NOT NULL REFERENCES conversations(session_id),
    trace_id      TEXT NOT NULL,
    step_no       INTEGER NOT NULL,
    kind          TEXT NOT NULL CHECK (kind IN ('generation', 'tool')),
    name          TEXT NOT NULL,
    started_at    TEXT NOT NULL,
    duration_s    REAL NOT NULL,
    input_tokens  INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd      REAL NOT NULL DEFAULT 0,
    status        TEXT NOT NULL CHECK (status IN ('ok', 'error')),
    error_message TEXT,
    args_json     TEXT
);
-- one summary row per turn (= per trace), so the pipeline does not re-aggregate steps for every question
CREATE TABLE IF NOT EXISTS turns (
    trace_id      TEXT PRIMARY KEY,
    session_id    TEXT NOT NULL REFERENCES conversations(session_id),
    user_id       TEXT NOT NULL,
    agent_version TEXT NOT NULL,
    started_at    TEXT NOT NULL,
    duration_s    REAL NOT NULL,
    cost_usd      REAL NOT NULL,
    n_steps       INTEGER NOT NULL,
    n_errors      INTEGER NOT NULL,
    input_tokens  INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_trace ON messages(trace_id);
CREATE INDEX IF NOT EXISTS idx_steps_trace ON steps(trace_id);
CREATE INDEX IF NOT EXISTS idx_turns_started ON turns(started_at);
