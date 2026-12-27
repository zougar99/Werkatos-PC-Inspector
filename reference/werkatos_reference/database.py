"""SQLite persistence layer.

One file, one connection guarded by a lock (the API server is threaded). The
schema is created from ``database/migrations/0001_init.sql`` when available and
otherwise from the embedded copy below, so the reference implementation can run
straight from a checkout without a migration step.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional

SCHEMA_VERSION = 1

EMBEDDED_SCHEMA = """
CREATE TABLE IF NOT EXISTS hardware_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    fingerprint TEXT,
    payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sensor_readings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recorded_at TEXT NOT NULL,
    kind TEXT NOT NULL,
    chip TEXT,
    label TEXT,
    value REAL,
    unit TEXT
);
CREATE INDEX IF NOT EXISTS idx_sensor_readings_time ON sensor_readings(recorded_at);

CREATE TABLE IF NOT EXISTS test_sessions (
    id TEXT PRIMARY KEY,
    module TEXT NOT NULL,
    profile TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    duration_seconds INTEGER,
    progress_percent INTEGER DEFAULT 0,
    current_check TEXT,
    verdict TEXT,
    summary TEXT,
    error TEXT
);

CREATE TABLE IF NOT EXISTS test_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    module TEXT NOT NULL,
    profile TEXT NOT NULL,
    verdict TEXT NOT NULL,
    checks_passed INTEGER DEFAULT 0,
    checks_total INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    fingerprint TEXT,
    FOREIGN KEY (session_id) REFERENCES test_sessions(id)
);

CREATE TABLE IF NOT EXISTS test_metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    name TEXT NOT NULL,
    value REAL,
    unit TEXT
);

CREATE TABLE IF NOT EXISTS diagnostic_errors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT,
    component TEXT NOT NULL,
    severity TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS installed_packages (
    name TEXT PRIMARY KEY,
    version TEXT,
    license TEXT,
    purpose TEXT,
    adapter TEXT,
    detected_at TEXT
);

CREATE TABLE IF NOT EXISTS reports (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    session_id TEXT,
    kind TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    fingerprint TEXT
);

CREATE TABLE IF NOT EXISTS update_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    applied_at TEXT NOT NULL,
    channel TEXT NOT NULL,
    from_version TEXT,
    to_version TEXT,
    result TEXT NOT NULL,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS system_versions (
    component TEXT PRIMARY KEY,
    version TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    severity TEXT NOT NULL,
    component TEXT NOT NULL,
    message TEXT NOT NULL,
    value REAL,
    acknowledged INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    method TEXT NOT NULL,
    path TEXT NOT NULL,
    status INTEGER NOT NULL,
    detail TEXT
);
"""


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def fingerprint(payload: Any) -> str:
    """Stable SHA-256 over canonical JSON.

    Used as tamper evidence on reports and test results: the same evidence must
    always produce the same digest, so a re-export can be compared byte for byte.
    """
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class Database:
    def __init__(self, path: str) -> None:
        self.path = path
        directory = os.path.dirname(os.path.abspath(path))
        if directory:
            os.makedirs(directory, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._init_schema()

    # -- schema ------------------------------------------------------------
    def _init_schema(self) -> None:
        migration = os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
            "database", "migrations", "0001_init.sql",
        )
        sql = EMBEDDED_SCHEMA
        if os.path.exists(migration):
            try:
                with open(migration, "r", encoding="utf-8") as handle:
                    sql = handle.read()
            except OSError:
                sql = EMBEDDED_SCHEMA

        with self._lock:
            self._conn.executescript(sql)
            self._conn.execute(
                "INSERT OR REPLACE INTO system_versions(component, version, recorded_at) VALUES (?,?,?)",
                ("schema", str(SCHEMA_VERSION), utc_now()),
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- generic -----------------------------------------------------------
    def _execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cursor = self._conn.execute(sql, params)
            self._conn.commit()
            return cursor

    def _query(self, sql: str, params: tuple = ()) -> List[sqlite3.Row]:
        with self._lock:
            return list(self._conn.execute(sql, params).fetchall())

    # -- snapshots ---------------------------------------------------------
    def save_snapshot(self, payload: Dict[str, Any]) -> int:
        digest = fingerprint(payload)
        cursor = self._execute(
            "INSERT INTO hardware_snapshots(created_at, fingerprint, payload_json) VALUES (?,?,?)",
            (utc_now(), digest, json.dumps(payload, default=str)),
        )
        return int(cursor.lastrowid or 0)

    def latest_snapshots(self, limit: int = 2) -> List[Dict[str, Any]]:
        rows = self._query(
            "SELECT id, created_at, fingerprint, payload_json FROM hardware_snapshots ORDER BY id DESC LIMIT ?",
            (limit,),
        )
        result = []
        for row in rows:
            result.append(
                {
                    "id": row["id"],
                    "created_at": row["created_at"],
                    "fingerprint": row["fingerprint"],
                    "payload": json.loads(row["payload_json"]),
                }
            )
        return result

    def snapshot_count(self) -> int:
        rows = self._query("SELECT COUNT(*) AS n FROM hardware_snapshots")
        return int(rows[0]["n"]) if rows else 0

    # -- sensor history ----------------------------------------------------
    def record_sensors(self, readings: List[Dict[str, Any]]) -> int:
        if not readings:
            return 0
        timestamp = utc_now()
        with self._lock:
            self._conn.executemany(
                "INSERT INTO sensor_readings(recorded_at, kind, chip, label, value, unit) VALUES (?,?,?,?,?,?)",
                [
                    (timestamp, r.get("kind"), r.get("chip"), r.get("label"), r.get("value"), r.get("unit"))
                    for r in readings
                    if r.get("value") is not None
                ],
            )
            self._conn.commit()
        return len(readings)

    def sensor_history(self, limit: int = 200) -> List[Dict[str, Any]]:
        rows = self._query(
            "SELECT recorded_at, kind, chip, label, value, unit FROM sensor_readings ORDER BY id DESC LIMIT ?",
            (limit,),
        )
        return [dict(row) for row in reversed(rows)]

    # -- tests -------------------------------------------------------------
    def create_session(self, session_id: str, module: str, profile: str, duration: Optional[int]) -> None:
        self._execute(
            "INSERT INTO test_sessions(id, module, profile, status, created_at, duration_seconds, progress_percent)"
            " VALUES (?,?,?,?,?,?,0)",
            (session_id, module, profile, "queued", utc_now(), duration),
        )

    def update_session(self, session_id: str, **fields: Any) -> None:
        if not fields:
            return
        assignments = ", ".join("%s = ?" % key for key in fields)
        self._execute(
            "UPDATE test_sessions SET %s WHERE id = ?" % assignments,
            tuple(fields.values()) + (session_id,),
        )

    def get_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        rows = self._query("SELECT * FROM test_sessions WHERE id = ?", (session_id,))
        return dict(rows[0]) if rows else None

    def list_sessions(self, limit: int = 50) -> List[Dict[str, Any]]:
        rows = self._query("SELECT * FROM test_sessions ORDER BY created_at DESC LIMIT ?", (limit,))
        return [dict(row) for row in rows]

    def save_result(self, session_id: str, module: str, profile: str, result: Dict[str, Any]) -> str:
        digest = fingerprint(result)
        self._execute(
            "INSERT INTO test_results(session_id, module, profile, verdict, checks_passed, checks_total,"
            " created_at, evidence_json, fingerprint) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                session_id,
                module,
                profile,
                result.get("verdict", "NOT_TESTED"),
                result.get("checks_passed", 0),
                result.get("checks_total", 0),
                utc_now(),
                json.dumps(result, default=str),
                digest,
            ),
        )
        for name, metric in (result.get("metrics") or {}).items():
            value = metric.get("value") if isinstance(metric, dict) else metric
            unit = metric.get("unit") if isinstance(metric, dict) else None
            if isinstance(value, (int, float)):
                self._execute(
                    "INSERT INTO test_metrics(session_id, name, value, unit) VALUES (?,?,?,?)",
                    (session_id, name, float(value), unit),
                )
        for error in result.get("errors", []):
            self._execute(
                "INSERT INTO diagnostic_errors(session_id, component, severity, message, created_at)"
                " VALUES (?,?,?,?,?)",
                (
                    session_id,
                    error.get("component", module),
                    error.get("severity", "warning"),
                    error.get("message", ""),
                    utc_now(),
                ),
            )
        return digest

    def latest_results_by_module(self) -> Dict[str, Dict[str, Any]]:
        """Most recent *completed* result per module, used by the verdict engine."""
        rows = self._query(
            "SELECT module, verdict, created_at, checks_passed, checks_total, evidence_json"
            " FROM test_results ORDER BY id DESC"
        )
        latest: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            if row["module"] in latest:
                continue
            latest[row["module"]] = {
                "module": row["module"],
                "verdict": row["verdict"],
                "created_at": row["created_at"],
                "checks_passed": row["checks_passed"],
                "checks_total": row["checks_total"],
                "evidence": json.loads(row["evidence_json"]),
            }
        return latest

    def recent_results(self, limit: int = 20) -> List[Dict[str, Any]]:
        rows = self._query(
            "SELECT session_id, module, profile, verdict, checks_passed, checks_total, created_at,"
            " evidence_json, fingerprint FROM test_results ORDER BY id DESC LIMIT ?",
            (limit,),
        )
        return [
            {
                "session_id": row["session_id"],
                "module": row["module"],
                "profile": row["profile"],
                "verdict": row["verdict"],
                "checks_passed": row["checks_passed"],
                "checks_total": row["checks_total"],
                "created_at": row["created_at"],
                "fingerprint": row["fingerprint"],
                "evidence": json.loads(row["evidence_json"]),
            }
            for row in rows
        ]

    # -- metric trends -----------------------------------------------------
    def metric_series(self, name: str, limit: int = 30) -> List[Dict[str, Any]]:
        rows = self._query(
            "SELECT m.value, m.unit, r.created_at FROM test_metrics m"
            " JOIN test_results r ON r.session_id = m.session_id"
            " WHERE m.name = ? ORDER BY m.id DESC LIMIT ?",
            (name, limit),
        )
        return [dict(row) for row in reversed(rows)]

    # -- reports -----------------------------------------------------------
    def save_report(self, report_id: str, session_id: Optional[str], kind: str, payload: Dict[str, Any]) -> str:
        digest = fingerprint(payload)
        self._execute(
            "INSERT OR REPLACE INTO reports(id, created_at, session_id, kind, payload_json, fingerprint)"
            " VALUES (?,?,?,?,?,?)",
            (report_id, utc_now(), session_id, kind, json.dumps(payload, default=str), digest),
        )
        return digest

    def list_reports(self, limit: int = 50) -> List[Dict[str, Any]]:
        rows = self._query(
            "SELECT id, created_at, session_id, kind, fingerprint FROM reports ORDER BY created_at DESC LIMIT ?",
            (limit,),
        )
        return [dict(row) for row in rows]

    def get_report(self, report_id: str) -> Optional[Dict[str, Any]]:
        rows = self._query("SELECT * FROM reports WHERE id = ?", (report_id,))
        if not rows:
            return None
        row = rows[0]
        return {
            "id": row["id"],
            "created_at": row["created_at"],
            "session_id": row["session_id"],
            "kind": row["kind"],
            "fingerprint": row["fingerprint"],
            "payload": json.loads(row["payload_json"]),
        }

    # -- packages / versions ----------------------------------------------
    def record_package(self, name: str, version: Optional[str], license_name: Optional[str],
                       purpose: Optional[str], adapter: Optional[str]) -> None:
        self._execute(
            "INSERT OR REPLACE INTO installed_packages(name, version, license, purpose, adapter, detected_at)"
            " VALUES (?,?,?,?,?,?)",
            (name, version, license_name, purpose, adapter, utc_now()),
        )

    def list_packages(self) -> List[Dict[str, Any]]:
        rows = self._query("SELECT * FROM installed_packages ORDER BY name")
        return [dict(row) for row in rows]

    def set_version(self, component: str, version: str) -> None:
        self._execute(
            "INSERT OR REPLACE INTO system_versions(component, version, recorded_at) VALUES (?,?,?)",
            (component, version, utc_now()),
        )

    def versions(self) -> Dict[str, str]:
        rows = self._query("SELECT component, version FROM system_versions")
        return {row["component"]: row["version"] for row in rows}

    # -- alerts ------------------------------------------------------------
    def add_alert(self, severity: str, component: str, message: str, value: Optional[float]) -> None:
        self._execute(
            "INSERT INTO alerts(created_at, severity, component, message, value) VALUES (?,?,?,?,?)",
            (utc_now(), severity, component, message, value),
        )

    def list_alerts(self, limit: int = 20) -> List[Dict[str, Any]]:
        rows = self._query("SELECT * FROM alerts ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(row) for row in rows]

    def acknowledge_alert(self, alert_id: int) -> bool:
        cursor = self._execute("UPDATE alerts SET acknowledged = 1 WHERE id = ?", (alert_id,))
        return cursor.rowcount > 0

    # -- audit -------------------------------------------------------------
    def audit(self, method: str, path: str, status: int, detail: Optional[str] = None) -> None:
        self._execute(
            "INSERT INTO audit_log(created_at, method, path, status, detail) VALUES (?,?,?,?,?)",
            (utc_now(), method, path, status, detail),
        )

    def list_audit(self, limit: int = 100) -> List[Dict[str, Any]]:
        rows = self._query("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(row) for row in rows]

    # -- change detection --------------------------------------------------
    def diff_latest_snapshots(self) -> Optional[Dict[str, Any]]:
        snapshots = self.latest_snapshots(2)
        if len(snapshots) < 2:
            return None
        older, newer = snapshots[1], snapshots[0]
        changes: List[Dict[str, Any]] = []

        def summarise(component: str) -> Optional[str]:
            data = newer["payload"].get(component) or {}
            if not isinstance(data, dict):
                return None
            for key in ("model", "product_name", "board_name", "size_human", "hostname"):
                if data.get(key):
                    return str(data[key])
            names = [d.get("name") for d in (data.get("devices") or []) if isinstance(d, dict)]
            return ", ".join(filter(None, names)) or None

        for component in ("cpu", "gpu", "memory", "storage", "battery", "motherboard", "network"):
            before = (older["payload"].get(component) or {}).get("supported")
            after = (newer["payload"].get(component) or {}).get("supported")
            if before != after:
                changes.append(
                    {
                        "component": component,
                        "change": "added" if after else "removed",
                        "detail": summarise(component),
                    }
                )
                continue
            old_summary = summarise(component)
            new_summary = summarise(component)
            if old_summary and new_summary and old_summary != new_summary:
                changes.append(
                    {
                        "component": component,
                        "change": "modified",
                        "from": old_summary,
                        "to": new_summary,
                    }
                )

        return {
            "from_snapshot": {"id": older["id"], "created_at": older["created_at"]},
            "to_snapshot": {"id": newer["id"], "created_at": newer["created_at"]},
            "changes": changes,
            "change_count": len(changes),
        }
