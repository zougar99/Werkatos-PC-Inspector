-- Werkatos PC Inspector — initial schema (migration 0001)
-- Held in SQLite so the whole application works offline on the live USB.
-- Every measurement row keeps its timestamp: results are only comparable when
-- the observer knows when they were taken.

PRAGMA foreign_keys = ON;

-- Inventory snapshots. We store snapshots rather than only "current state" so
-- hardware change detection (added / removed / replaced) is possible offline.
CREATE TABLE IF NOT EXISTS hardware_snapshots (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at    TEXT    NOT NULL,
    fingerprint   TEXT,
    payload_json  TEXT    NOT NULL
);

-- Sensor time series (temperatures, fans, voltages).
CREATE TABLE IF NOT EXISTS sensor_readings (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    recorded_at  TEXT    NOT NULL,
    kind         TEXT    NOT NULL,
    chip         TEXT,
    label        TEXT,
    value        REAL,
    unit         TEXT
);
CREATE INDEX IF NOT EXISTS idx_sensor_readings_time ON sensor_readings(recorded_at);
CREATE INDEX IF NOT EXISTS idx_sensor_readings_kind ON sensor_readings(kind);

-- One row per requested test run (queued -> running -> finished/cancelled).
CREATE TABLE IF NOT EXISTS test_sessions (
    id                TEXT    PRIMARY KEY,
    module            TEXT    NOT NULL,
    profile           TEXT    NOT NULL,
    status            TEXT    NOT NULL,
    created_at        TEXT    NOT NULL,
    started_at        TEXT,
    finished_at       TEXT,
    duration_seconds  INTEGER,
    progress_percent  INTEGER DEFAULT 0,
    current_check     TEXT,
    verdict           TEXT,
    summary           TEXT,
    error             TEXT
);
CREATE INDEX IF NOT EXISTS idx_test_sessions_created ON test_sessions(created_at);

-- Immutable evidence for a completed session, with a content fingerprint.
CREATE TABLE IF NOT EXISTS test_results (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id     TEXT    NOT NULL,
    module         TEXT    NOT NULL,
    profile        TEXT    NOT NULL,
    verdict        TEXT    NOT NULL,
    checks_passed  INTEGER DEFAULT 0,
    checks_total   INTEGER DEFAULT 0,
    created_at     TEXT    NOT NULL,
    evidence_json  TEXT    NOT NULL,
    fingerprint    TEXT,
    FOREIGN KEY (session_id) REFERENCES test_sessions(id)
);
CREATE INDEX IF NOT EXISTS idx_test_results_module ON test_results(module);

-- Individual measurements, extracted so trends/regressions are queryable.
CREATE TABLE IF NOT EXISTS test_metrics (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  TEXT    NOT NULL,
    name        TEXT    NOT NULL,
    value       REAL,
    unit        TEXT
);
CREATE INDEX IF NOT EXISTS idx_test_metrics_name ON test_metrics(name);

-- Findings raised by tests (SMART failure, thermal excursion, mismatch...).
CREATE TABLE IF NOT EXISTS diagnostic_errors (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  TEXT,
    component   TEXT    NOT NULL,
    severity    TEXT    NOT NULL,
    message     TEXT    NOT NULL,
    created_at  TEXT    NOT NULL
);

-- Which diagnostic tools are present on this image, and under which license.
CREATE TABLE IF NOT EXISTS installed_packages (
    name         TEXT PRIMARY KEY,
    version      TEXT,
    license      TEXT,
    purpose      TEXT,
    adapter      TEXT,
    detected_at  TEXT
);

-- Generated reports, content-addressed by fingerprint.
CREATE TABLE IF NOT EXISTS reports (
    id            TEXT PRIMARY KEY,
    created_at    TEXT NOT NULL,
    session_id    TEXT,
    kind          TEXT NOT NULL,
    payload_json  TEXT NOT NULL,
    fingerprint   TEXT
);

-- Update history: online channel and USB offline bundles share this table.
CREATE TABLE IF NOT EXISTS update_history (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    applied_at    TEXT NOT NULL,
    channel       TEXT NOT NULL,
    from_version  TEXT,
    to_version    TEXT,
    result        TEXT NOT NULL,
    notes         TEXT
);

CREATE TABLE IF NOT EXISTS system_versions (
    component    TEXT PRIMARY KEY,
    version      TEXT NOT NULL,
    recorded_at  TEXT NOT NULL
);

-- Persistent alerts from the background monitor (threshold crossings).
CREATE TABLE IF NOT EXISTS alerts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at    TEXT    NOT NULL,
    severity      TEXT    NOT NULL,
    component     TEXT    NOT NULL,
    message       TEXT    NOT NULL,
    value         REAL,
    acknowledged  INTEGER DEFAULT 0
);

-- API audit trail: which operations were requested and how they ended.
CREATE TABLE IF NOT EXISTS audit_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at  TEXT    NOT NULL,
    method      TEXT    NOT NULL,
    path        TEXT    NOT NULL,
    status      INTEGER NOT NULL,
    detail      TEXT
);
CREATE INDEX IF NOT EXISTS idx_audit_time ON audit_log(created_at);
