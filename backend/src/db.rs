//! SQLite persistence.
//!
//! The schema is the same file the reference implementation uses, so the two
//! backends can share a database during development:
//! `database/migrations/0001_init.sql`.

use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::sync::Mutex;

const SCHEMA: &str = include_str!("../../database/migrations/0001_init.sql");

pub fn utc_now() -> String {
    // RFC 3339 without pulling in a date crate: seconds since the epoch is
    // enough for ordering, but the UI wants something readable, so we ask the
    // system for the formatted form via the `date`-style format string.
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default();
    let secs = now.as_secs();
    format_epoch(secs)
}

fn format_epoch(secs: u64) -> String {
    // Minimal civil-time conversion (UTC), no dependencies.
    let days = secs / 86_400;
    let rem = secs % 86_400;
    let (hour, minute, second) = (rem / 3600, (rem % 3600) / 60, rem % 60);

    let mut year = 1970u64;
    let mut remaining = days;
    loop {
        let leap = (year % 4 == 0 && year % 100 != 0) || year % 400 == 0;
        let length = if leap { 366 } else { 365 };
        if remaining < length {
            break;
        }
        remaining -= length;
        year += 1;
    }
    let leap = (year % 4 == 0 && year % 100 != 0) || year % 400 == 0;
    let months = [31, if leap { 29 } else { 28 }, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
    let mut month = 0usize;
    while month < 12 && remaining >= months[month] {
        remaining -= months[month];
        month += 1;
    }
    format!(
        "{:04}-{:02}-{:02}T{:02}:{:02}:{:02}Z",
        year,
        month + 1,
        remaining + 1,
        hour,
        minute,
        second
    )
}

pub fn fingerprint(payload: &Value) -> String {
    // Canonical form: serde_json's Map preserves insertion order, so we sort keys
    // by serialising through a BTreeMap-backed value.
    let canonical = canonical_json(payload);
    let mut hasher = Sha256::new();
    hasher.update(canonical.as_bytes());
    let digest = hasher.finalize();
    digest.iter().map(|byte| format!("{:02x}", byte)).collect()
}

fn canonical_json(value: &Value) -> String {
    match value {
        Value::Object(map) => {
            let mut keys: Vec<&String> = map.keys().collect();
            keys.sort();
            let inner: Vec<String> = keys
                .into_iter()
                .map(|key| format!("{}:{}", serde_json::to_string(key).unwrap_or_default(), canonical_json(&map[key])))
                .collect();
            format!("{{{}}}", inner.join(","))
        }
        Value::Array(items) => {
            let inner: Vec<String> = items.iter().map(canonical_json).collect();
            format!("[{}]", inner.join(","))
        }
        other => serde_json::to_string(other).unwrap_or_else(|_| "null".to_string()),
    }
}

pub struct Database {
    conn: Mutex<Connection>,
}

impl Database {
    pub fn open(path: &str) -> Result<Self, String> {
        if let Some(parent) = std::path::Path::new(path).parent() {
            if !parent.as_os_str().is_empty() {
                std::fs::create_dir_all(parent).map_err(|error| error.to_string())?;
            }
        }
        let conn = Connection::open(path).map_err(|error| error.to_string())?;
        conn.execute_batch("PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;")
            .map_err(|error| error.to_string())?;
        conn.execute_batch(SCHEMA).map_err(|error| error.to_string())?;
        Ok(Self { conn: Mutex::new(conn) })
    }

    fn lock(&self) -> std::sync::MutexGuard<'_, Connection> {
        match self.conn.lock() {
            Ok(guard) => guard,
            Err(poisoned) => poisoned.into_inner(),
        }
    }

    pub fn set_version(&self, component: &str, version: &str) -> Result<(), String> {
        let conn = self.lock();
        conn.execute(
            "INSERT OR REPLACE INTO system_versions(component, version, recorded_at) VALUES (?1, ?2, ?3)",
            params![component, version, utc_now()],
        )
        .map_err(|error| error.to_string())?;
        Ok(())
    }

    pub fn versions(&self) -> HashMap<String, String> {
        let conn = self.lock();
        let mut out = HashMap::new();
        if let Ok(mut rows) = conn.prepare("SELECT component, version FROM system_versions") {
            if let Ok(iter) = rows.query_map([], |row| {
                Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?))
            }) {
                for row in iter.flatten() {
                    out.insert(row.0, row.1);
                }
            }
        }
        out
    }

    pub fn save_snapshot(&self, payload: &Value) -> Result<(), String> {
        let conn = self.lock();
        conn.execute(
            "INSERT INTO hardware_snapshots(created_at, fingerprint, payload_json) VALUES (?1, ?2, ?3)",
            params![utc_now(), fingerprint(payload), payload.to_string()],
        )
        .map_err(|error| error.to_string())?;
        Ok(())
    }

    /// Newest-first snapshots, used by change detection.
    pub fn latest_snapshots(&self, limit: i64) -> Vec<Value> {
        let conn = self.lock();
        let mut out = Vec::new();
        if let Ok(mut statement) = conn.prepare(
            "SELECT id, created_at, payload_json FROM hardware_snapshots ORDER BY id DESC LIMIT ?1",
        ) {
            if let Ok(rows) = statement.query_map(params![limit], |row| {
                let payload: String = row.get(2)?;
                Ok(json!({
                    "id": row.get::<_, i64>(0)?,
                    "created_at": row.get::<_, String>(1)?,
                    "payload": serde_json::from_str(&payload).unwrap_or(Value::Null),
                }))
            }) {
                out.extend(rows.flatten());
            }
        }
        out
    }

    pub fn snapshot_count(&self) -> i64 {
        let conn = self.lock();
        conn.query_row("SELECT COUNT(*) FROM hardware_snapshots", [], |row| row.get(0))
            .unwrap_or(0)
    }

    pub fn record_sensors(&self, readings: &[Value]) {
        if readings.is_empty() {
            return;
        }
        let conn = self.lock();
        let timestamp = utc_now();
        for reading in readings {
            let value = match reading.get("value").and_then(Value::as_f64) {
                Some(value) => value,
                None => continue,
            };
            let unit = reading.get("unit").and_then(Value::as_str).unwrap_or("temperature");
            let _ = conn.execute(
                "INSERT INTO sensor_readings(recorded_at, kind, chip, label, value, unit)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6)",
                params![
                    &timestamp,
                    unit,
                    reading.get("chip").and_then(Value::as_str),
                    reading.get("label").and_then(Value::as_str),
                    value,
                    unit,
                ],
            );
        }
    }

    pub fn create_session(
        &self,
        id: &str,
        module: &str,
        profile: &str,
        duration: Option<i64>,
    ) -> Result<(), String> {
        let conn = self.lock();
        conn.execute(
            "INSERT INTO test_sessions(id, module, profile, status, created_at, duration_seconds, progress_percent)
             VALUES (?1, ?2, ?3, 'queued', ?4, ?5, 0)",
            params![id, module, profile, utc_now(), duration],
        )
        .map_err(|error| error.to_string())?;
        Ok(())
    }

    pub fn update_session(
        &self,
        id: &str,
        status: Option<&str>,
        progress: Option<i64>,
        current_check: Option<&str>,
        verdict: Option<&str>,
        summary: Option<&str>,
    ) {
        let conn = self.lock();
        let _ = conn.execute(
            "UPDATE test_sessions SET
                status = COALESCE(?2, status),
                progress_percent = COALESCE(?3, progress_percent),
                current_check = COALESCE(?4, current_check),
                verdict = COALESCE(?5, verdict),
                summary = COALESCE(?6, summary),
                started_at = CASE WHEN ?2 = 'running' AND started_at IS NULL THEN ?7 ELSE started_at END,
                finished_at = CASE WHEN ?2 IN ('finished','cancelled','failed') THEN ?7 ELSE finished_at END
             WHERE id = ?1",
            params![id, status, progress, current_check, verdict, summary, utc_now()],
        );
    }

    pub fn get_session(&self, id: &str) -> Option<Value> {
        let conn = self.lock();
        conn.query_row(
            "SELECT id, module, profile, status, progress_percent, current_check, verdict, summary,
                    created_at, started_at, finished_at
             FROM test_sessions WHERE id = ?1",
            params![id],
            |row| {
                Ok(json!({
                    "id": row.get::<_, String>(0)?,
                    "module": row.get::<_, String>(1)?,
                    "profile": row.get::<_, String>(2)?,
                    "status": row.get::<_, String>(3)?,
                    "progress_percent": row.get::<_, i64>(4)?,
                    "current_check": row.get::<_, Option<String>>(5)?,
                    "verdict": row.get::<_, Option<String>>(6)?,
                    "summary": row.get::<_, Option<String>>(7)?,
                    "created_at": row.get::<_, String>(8)?,
                    "started_at": row.get::<_, Option<String>>(9)?,
                    "finished_at": row.get::<_, Option<String>>(10)?,
                }))
            },
        )
        .optional()
        .ok()
        .flatten()
    }

    pub fn list_sessions(&self, limit: i64) -> Vec<Value> {
        let conn = self.lock();
        let mut out = Vec::new();
        if let Ok(mut statement) = conn.prepare(
            "SELECT id, module, profile, status, progress_percent, verdict, summary, created_at
             FROM test_sessions ORDER BY created_at DESC LIMIT ?1",
        ) {
            if let Ok(rows) = statement.query_map(params![limit], |row| {
                Ok(json!({
                    "id": row.get::<_, String>(0)?,
                    "module": row.get::<_, String>(1)?,
                    "profile": row.get::<_, String>(2)?,
                    "status": row.get::<_, String>(3)?,
                    "progress_percent": row.get::<_, i64>(4)?,
                    "verdict": row.get::<_, Option<String>>(5)?,
                    "summary": row.get::<_, Option<String>>(6)?,
                    "created_at": row.get::<_, String>(7)?,
                }))
            }) {
                out.extend(rows.flatten());
            }
        }
        out
    }

    pub fn save_result(
        &self,
        session_id: &str,
        module: &str,
        profile: &str,
        result: &Value,
    ) -> String {
        let digest = fingerprint(result);
        let conn = self.lock();
        let verdict = result.get("verdict").and_then(Value::as_str).unwrap_or("NOT_TESTED");
        let passed = result.get("checks_passed").and_then(Value::as_i64).unwrap_or(0);
        let total = result.get("checks_total").and_then(Value::as_i64).unwrap_or(0);
        let _ = conn.execute(
            "INSERT INTO test_results(session_id, module, profile, verdict, checks_passed, checks_total,
                                      created_at, evidence_json, fingerprint)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
            params![session_id, module, profile, verdict, passed, total, utc_now(), result.to_string(), digest],
        );

        if let Some(metrics) = result.get("metrics").and_then(Value::as_object) {
            if let Ok(mut statement) =
                conn.prepare("INSERT INTO test_metrics(session_id, name, value, unit) VALUES (?1,?2,?3,?4)")
            {
                for (name, value) in metrics {
                    if let Some(number) = value.as_f64() {
                        let _ = statement.execute(params![session_id, name, number, Option::<String>::None]);
                    }
                }
            }
        }

        if let Some(errors) = result.get("errors").and_then(Value::as_array) {
            if let Ok(mut statement) = conn.prepare(
                "INSERT INTO diagnostic_errors(session_id, component, severity, message, created_at)
                 VALUES (?1,?2,?3,?4,?5)",
            ) {
                for error in errors {
                    let _ = statement.execute(params![
                        session_id,
                        module,
                        error.get("severity").and_then(Value::as_str).unwrap_or("warning"),
                        error.get("message").and_then(Value::as_str).unwrap_or(""),
                        utc_now(),
                    ]);
                }
            }
        }
        digest
    }

    pub fn recent_results(&self, limit: i64) -> Vec<Value> {
        let conn = self.lock();
        let mut out = Vec::new();
        if let Ok(mut statement) = conn.prepare(
            "SELECT session_id, module, profile, verdict, checks_passed, checks_total, created_at,
                    evidence_json, fingerprint
             FROM test_results ORDER BY id DESC LIMIT ?1",
        ) {
            if let Ok(rows) = statement.query_map(params![limit], |row| {
                let evidence: String = row.get(7)?;
                Ok(json!({
                    "session_id": row.get::<_, String>(0)?,
                    "module": row.get::<_, String>(1)?,
                    "profile": row.get::<_, String>(2)?,
                    "verdict": row.get::<_, String>(3)?,
                    "checks_passed": row.get::<_, i64>(4)?,
                    "checks_total": row.get::<_, i64>(5)?,
                    "created_at": row.get::<_, String>(6)?,
                    "evidence": serde_json::from_str::<Value>(&evidence).unwrap_or(Value::Null),
                    "fingerprint": row.get::<_, Option<String>>(8)?,
                }))
            }) {
                out.extend(rows.flatten());
            }
        }
        out
    }

    pub fn latest_results_by_module(&self) -> HashMap<String, Value> {
        let mut latest: HashMap<String, Value> = HashMap::new();
        for result in self.recent_results(200) {
            if let Some(module) = result.get("module").and_then(Value::as_str) {
                latest.entry(module.to_string()).or_insert(result);
            }
        }
        latest
    }

    pub fn audit(&self, method: &str, path: &str, status: i64) {
        let conn = self.lock();
        let _ = conn.execute(
            "INSERT INTO audit_log(created_at, method, path, status) VALUES (?1,?2,?3,?4)",
            params![utc_now(), method, path, status],
        );
    }

    pub fn list_audit(&self, limit: i64) -> Vec<Value> {
        let conn = self.lock();
        let mut out = Vec::new();
        if let Ok(mut statement) = conn.prepare(
            "SELECT created_at, method, path, status FROM audit_log ORDER BY id DESC LIMIT ?1",
        ) {
            if let Ok(rows) = statement.query_map(params![limit], |row| {
                Ok(json!({
                    "created_at": row.get::<_, String>(0)?,
                    "method": row.get::<_, String>(1)?,
                    "path": row.get::<_, String>(2)?,
                    "status": row.get::<_, i64>(3)?,
                }))
            }) {
                out.extend(rows.flatten());
            }
        }
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn epoch_formatting_matches_a_known_date() {
        // 2026-12-27T00:00:00Z
        assert_eq!(format_epoch(1_798_329_600), "2026-12-27T00:00:00Z");
    }

    #[test]
    fn fingerprint_is_stable_and_key_order_independent() {
        let a = json!({"b": 1, "a": [1, 2]});
        let b = json!({"a": [1, 2], "b": 1});
        assert_eq!(fingerprint(&a), fingerprint(&b));
        assert_eq!(fingerprint(&a).len(), 64);
    }

    #[test]
    fn fingerprint_changes_with_content() {
        assert_ne!(fingerprint(&json!({"a": 1})), fingerprint(&json!({"a": 2})));
    }

    #[test]
    fn session_round_trip() {
        let dir = std::env::temp_dir().join(format!("werkatos-test-{}", std::process::id()));
        let path = dir.join("db.sqlite");
        let db = Database::open(path.to_str().unwrap()).unwrap();
        db.create_session("s1", "cpu", "quick", None).unwrap();
        db.update_session("s1", Some("finished"), Some(100), None, Some("PASS"), Some("ok"));
        let session = db.get_session("s1").unwrap();
        assert_eq!(session.get("status").and_then(Value::as_str), Some("finished"));
        assert_eq!(db.list_sessions(5).len(), 1);
        let _ = std::fs::remove_dir_all(dir);
    }
}
