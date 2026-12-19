-- Canonical store. One row per (carrier, tracking_no); newest carrier scan wins.
CREATE TABLE IF NOT EXISTS shipments (
    carrier             TEXT NOT NULL,
    tracking_no         TEXT NOT NULL,
    customer            TEXT NOT NULL,
    origin              TEXT,
    destination         TEXT,
    status              TEXT NOT NULL
        CHECK (status IN ('delivered', 'in_transit', 'exception', 'held', 'pending')),
    promised_at         TEXT,           -- UTC, ISO-8601 (YYYY-MM-DDTHH:MM:SSZ)
    last_event_at       TEXT,
    last_event_desc     TEXT,
    weight_kg           REAL,
    declared_value_usd  REAL,
    source_file         TEXT,
    ingested_at         TEXT NOT NULL,
    PRIMARY KEY (carrier, tracking_no)
);

-- Rows we could not trust are quarantined with a reason, never silently dropped.
CREATE TABLE IF NOT EXISTS rejects (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    carrier      TEXT NOT NULL,
    source_file  TEXT NOT NULL,
    reason       TEXT NOT NULL,
    raw_json     TEXT NOT NULL,
    ingested_at  TEXT NOT NULL
);

-- Audit trail: what each load did, per file.
CREATE TABLE IF NOT EXISTS ingest_runs (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at       TEXT NOT NULL,
    carrier          TEXT NOT NULL,
    source_file      TEXT NOT NULL,
    rows_read        INTEGER NOT NULL,
    rows_loaded      INTEGER NOT NULL,
    rows_superseded  INTEGER NOT NULL,
    rows_rejected    INTEGER NOT NULL
);

-- Derived tables, rebuilt on every triage run.
CREATE TABLE IF NOT EXISTS exception_flags (
    carrier      TEXT NOT NULL,
    tracking_no  TEXT NOT NULL,
    code         TEXT NOT NULL,
    detail       TEXT NOT NULL,
    PRIMARY KEY (carrier, tracking_no, code)
);

CREATE TABLE IF NOT EXISTS triage (
    carrier           TEXT NOT NULL,
    tracking_no       TEXT NOT NULL,
    priority_score    REAL NOT NULL,
    priority          TEXT NOT NULL CHECK (priority IN ('P1', 'P2', 'P3')),
    suggested_action  TEXT NOT NULL,
    summary           TEXT NOT NULL,
    triaged_at        TEXT NOT NULL,
    PRIMARY KEY (carrier, tracking_no)
);

-- Investigation agent: every case keeps its full tool-call transcript as an audit trail.
CREATE TABLE IF NOT EXISTS agent_cases (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    carrier          TEXT NOT NULL,
    tracking_no      TEXT NOT NULL,
    created_at       TEXT NOT NULL,
    model            TEXT NOT NULL,
    status           TEXT NOT NULL
        CHECK (status IN ('running', 'complete', 'ended_without_report', 'max_steps_exceeded', 'error')),
    steps            INTEGER NOT NULL DEFAULT 0,
    report_json      TEXT,
    transcript_json  TEXT
);

-- The agent can only *propose* outbound messages. A human approves or rejects each one.
CREATE TABLE IF NOT EXISTS agent_drafts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id      INTEGER NOT NULL REFERENCES agent_cases (id),
    carrier      TEXT NOT NULL,
    tracking_no  TEXT NOT NULL,
    to_contact   TEXT NOT NULL,
    subject      TEXT NOT NULL,
    body         TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
    created_at   TEXT NOT NULL,
    decided_at   TEXT
);

CREATE INDEX IF NOT EXISTS idx_triage_priority ON triage (priority, priority_score DESC);
CREATE INDEX IF NOT EXISTS idx_shipments_customer ON shipments (customer);
