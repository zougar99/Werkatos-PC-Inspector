//! HTTP surface — Axum routes implementing `contracts/openapi.yaml`.

use crate::advice;
use crate::changes;
use crate::db::{utc_now, Database};
use crate::hardware::HardwareDetector;
use crate::health;
use crate::orchestrator::{self, SafetyPolicy};
use crate::pcie::PcieEngine;
use crate::power::PowerEngine;
use crate::sensors::SensorEngine;
use axum::{
    extract::{Path, State},
    http::StatusCode,
    response::{
        sse::{Event, Sse},
        IntoResponse, Response,
    },
    routing::{get, post},
    Json, Router,
};
use futures_util::StreamExt;
use serde_json::{json, Value};
use std::collections::HashSet;
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tokio_stream::wrappers::ReceiverStream;

pub struct AppState {
    pub db: Arc<Database>,
    pub hardware: Arc<HardwareDetector>,
    pub sensors: Arc<SensorEngine>,
    pub power: Arc<PowerEngine>,
    pub pcie: Arc<PcieEngine>,
    pub started_at: String,
    pub running: Mutex<HashSet<String>>,
}

type Shared = Arc<AppState>;

fn error(status: StatusCode, code: &str, message: &str) -> Response {
    (
        status,
        Json(json!({ "error": { "code": code, "message": message, "status": status.as_u16() } })),
    )
        .into_response()
}

pub fn router(state: Shared) -> Router {
    Router::new()
        .route("/health", get(health_handler))
        .route("/system/overview", get(overview))
        .route("/system/sensors", get(sensors_handler))
        .route("/system/processes", get(processes))
        .route("/system/audit-log", get(audit_log))
        .route("/system/update", get(update_state))
        .route("/system/verdict", get(verdict_handler))
        .route("/health/verdict", get(verdict_handler))
        .route("/hardware", get(hardware_handler))
        .route("/memory", get(component_memory))
        .route("/storage", get(component_storage))
        .route("/battery", get(component_battery))
        .route("/cpu", get(component_cpu))
        .route("/gpu", get(component_gpu))
        .route("/pci", get(component_pci))
        .route("/system/power", get(power_state))
        .route("/system/power/measure", post(power_measure))
        .route("/system/pcie", get(pcie_state))
        .route("/system/changes", get(change_timeline))
        .route("/advice", get(advice_report))
        .route("/diagnostics/modules", get(modules))
        .route("/tests", get(list_tests).post(start_test))
        .route("/tests/suite", post(start_suite))
        .route("/tests/:id", get(get_test))
        .route("/tests/:id/stop", post(stop_test))
        .route("/reports", get(list_reports))
        .route("/reports/:id", get(get_report))
        .route("/reports/:id/pdf", get(report_pdf))
        .route("/reports/:id/html", get(report_html))
        .route("/packages", get(packages))
        .route("/events", get(events))
        .with_state(state)
}

// ------------------------------------------------------------------ handlers

async fn health_handler(State(state): State<Shared>) -> Json<Value> {
    let versions = state.db.versions();
    Json(json!({
        "status": "ok",
        "service": "werkatos-core",
        "version": versions.get("backend").cloned().unwrap_or_else(|| "0.1.0".to_string()),
        "schema_version": versions.get("schema").cloned().unwrap_or_else(|| "1".to_string()),
        "started_at": state.started_at,
        "offline": true,
        "bind": "local-only",
    }))
}

async fn overview(State(state): State<Shared>) -> Json<Value> {
    let inventory = enriched_inventory(&state);
    let live = state.sensors.snapshot();
    let verdict = health::verdict(&inventory, &state.db.latest_results_by_module());
    let change_summary = changes::since(&state.db.latest_snapshots(6));
    let latest_change = change_summary.get("latest").cloned().unwrap_or(json!({}));
    let power = inventory.get("power").cloned().unwrap_or(Value::Null);
    let pcie = inventory.get("pcie").cloned().unwrap_or(Value::Null);

    let cpu = inventory.get("cpu").cloned().unwrap_or(Value::Null);
    let memory = inventory.get("memory").cloned().unwrap_or(Value::Null);
    let storage = inventory.get("storage").cloned().unwrap_or(Value::Null);
    let battery = inventory.get("battery").cloned().unwrap_or(Value::Null);
    let cooling = inventory.get("cooling").cloned().unwrap_or(Value::Null);

    Json(json!({
        "system": inventory.get("system"),
        "power": {
            "detected": power.get("supported"),
            "supported": power.get("supported"),
            "package_watts": power.get("package_watts"),
            "battery": power.get("battery"),
            "cpu_policy": power.get("cpu_policy"),
            "reason": power.get("reason"),
        },
        "pcie": pcie,
        "changes": {
            "available": change_summary.get("available"),
            "headline": latest_change.get("headline"),
            "total": latest_change.get("total"),
        },
        "cpu": {
            "detected": cpu.get("supported"),
            "model": cpu.get("model"),
            "vendor": cpu.get("vendor"),
            "logical_cores": cpu.get("logical_cores"),
            "physical_cores": cpu.get("physical_cores"),
            "current_mhz": cpu.get("current_mhz"),
            "usage_percent": live.get("cpu_usage_percent"),
            "per_core_percent": live.get("cpu_per_core_percent"),
            "temperature_c": live.get("hottest_celsius"),
            "source": cpu.get("source"),
        },
        "gpu": inventory.get("gpu"),
        "memory": {
            "detected": memory.get("supported"),
            "total_bytes": memory.get("total_bytes"),
            "used_bytes": memory.get("used_bytes"),
            "available_bytes": memory.get("available_bytes"),
            "usage_percent": memory.get("usage_percent"),
            "swap_total_bytes": memory.get("swap_total_bytes"),
            "swap_used_bytes": memory.get("swap_used_bytes"),
        },
        "storage": {
            "detected": storage.get("supported"),
            "device_count": storage.get("device_count"),
            "total_bytes": storage.get("total_bytes"),
            "devices": storage.get("devices"),
        },
        "battery": battery,
        "sensors": {
            "supported": cooling.get("supported"),
            "hottest_celsius": cooling.get("hottest_celsius"),
            "hottest_label": cooling.get("hottest_label"),
            "temperatures": cooling.get("temperatures"),
            "fans": cooling.get("fans"),
            "source": cooling.get("source"),
        },
        "network": inventory.get("network"),
        "motherboard": inventory.get("motherboard"),
        "firmware": inventory.get("firmware"),
        "input": inventory.get("input"),
        "audio": inventory.get("audio"),
        "display": inventory.get("display"),
        "network_rates": live.get("network"),
        "health": {
            "state": verdict.get("state"),
            "headline": verdict.get("headline"),
            "coverage_percent": verdict.get("coverage_percent"),
            "counts": verdict.get("counts"),
        },
        "coverage": state.hardware.coverage(&inventory),
        "recent_tests": state.db.recent_results(5),
        "generated_at": utc_now(),
    }))
}

async fn sensors_handler(State(state): State<Shared>) -> Json<Value> {
    Json(state.sensors.snapshot())
}

async fn processes(State(state): State<Shared>) -> Json<Value> {
    let rows = state.sensors.top_processes(Duration::from_millis(500), 6);
    Json(json!({ "processes": rows, "source": "/proc/[pid]/stat" }))
}

async fn audit_log(State(state): State<Shared>) -> Json<Value> {
    Json(json!({ "entries": state.db.list_audit(100) }))
}

async fn update_state() -> Json<Value> {
    Json(json!({
        "current_version": "0.1.0",
        "channel": "stable",
        "online_check": { "supported": false, "reason": "Update manager is Phase 6" },
        "offline_usb": { "supported": false, "reason": "Update manager is Phase 6" },
        "signature_verification": { "supported": false, "reason": "Phase 6" },
    }))
}

async fn verdict_handler(State(state): State<Shared>) -> Json<Value> {
    let inventory = enriched_inventory(&state);
    Json(health::verdict(&inventory, &state.db.latest_results_by_module()))
}

async fn hardware_handler(State(state): State<Shared>) -> Json<Value> {
    let inventory = enriched_inventory(&state);
    let coverage = state.hardware.coverage(&inventory);
    Json(json!({
        "inventory": inventory,
        "coverage": coverage,
        "snapshot_count": state.db.snapshot_count(),
    }))
}

macro_rules! component_handler {
    ($name:ident, $key:expr) => {
        async fn $name(State(state): State<Shared>) -> Json<Value> {
            let inventory = state.hardware.inventory();
            Json(inventory.get($key).cloned().unwrap_or(Value::Null))
        }
    };
}

component_handler!(component_memory, "memory");
component_handler!(component_storage, "storage");
component_handler!(component_battery, "battery");
component_handler!(component_cpu, "cpu");
component_handler!(component_gpu, "gpu");
component_handler!(component_pci, "pci");

async fn modules(State(state): State<Shared>) -> Json<Value> {
    let inventory = state.hardware.inventory();
    let catalogue: Vec<Value> = orchestrator::MODULES
        .iter()
        .map(|module| {
            let data = inventory.get(*module).cloned().unwrap_or(Value::Null);
            json!({
                "module": module,
                "label": module.replace('_', " ").to_uppercase(),
                "supported": data.get("supported").and_then(Value::as_bool).unwrap_or(false),
                "reason": data.get("reason"),
                "profiles": orchestrator::PROFILES,
                "deep_requires_stress_consent": true,
                "max_duration_seconds": orchestrator::MAX_DURATION_SECONDS,
            })
        })
        .collect();
    Json(json!({ "modules": catalogue }))
}

async fn list_tests(State(state): State<Shared>) -> Json<Value> {
    Json(json!({
        "tests": state.db.list_sessions(50),
        "recent_results": state.db.recent_results(50),
    }))
}

async fn start_test(State(state): State<Shared>, Json(payload): Json<Value>) -> Response {
    let policy = SafetyPolicy::from_payload(&payload);
    if policy.module.is_empty() {
        return error(StatusCode::BAD_REQUEST, "VALIDATION", "Field 'module' is required.");
    }
    if let Err(message) = policy.validate(&state.hardware) {
        return error(StatusCode::BAD_REQUEST, "SAFETY_POLICY", &message);
    }

    let session_id = uuid_like();
    if let Err(message) = state.db.create_session(
        &session_id,
        &policy.module,
        &policy.profile,
        policy.duration_seconds,
    ) {
        return error(StatusCode::INTERNAL_SERVER_ERROR, "INTERNAL", &message);
    }

    {
        let mut running = match state.running.lock() {
            Ok(guard) => guard,
            Err(poisoned) => poisoned.into_inner(),
        };
        running.insert(session_id.clone());
    }

    let state_clone = Arc::clone(&state);
    let id = session_id.clone();
    let module = policy.module.clone();
    let profile = policy.profile.clone();
    let duration = policy.duration_seconds;
    std::thread::spawn(move || {
        orchestrator::execute(
            Arc::clone(&state_clone.db),
            Arc::clone(&state_clone.hardware),
            Arc::clone(&state_clone.sensors),
            id.clone(),
            module,
            profile,
            duration,
        );
        if let Ok(mut running) = state_clone.running.lock() {
            running.remove(&id);
        }
    });

    (
        StatusCode::ACCEPTED,
        Json(json!({
            "id": session_id,
            "module": policy.module,
            "profile": policy.profile,
            "status": "queued",
            "progress_percent": 0,
            "created_at": utc_now(),
        })),
    )
        .into_response()
}


/// Queue every testable module in one request.
///
/// The client used to have to know which modules were supported, which meant a
/// dashboard page that had not loaded the catalogue could queue nothing at all.
/// The backend owns the inventory, so the backend decides.
async fn start_suite(State(state): State<Shared>, Json(payload): Json<Value>) -> Response {
    let profile = payload
        .get("profile")
        .and_then(Value::as_str)
        .unwrap_or("standard")
        .to_string();
    let only_missing = payload
        .get("only_missing")
        .and_then(Value::as_bool)
        .unwrap_or(false);
    let options = payload.get("options").cloned().unwrap_or(json!({}));

    if !orchestrator::PROFILES.contains(&profile.as_str()) {
        return error(
            StatusCode::BAD_REQUEST,
            "SAFETY_POLICY",
            &format!("Unknown profile '{}'. Expected one of quick, standard, deep.", profile),
        );
    }

    let inventory = enriched_inventory(&state);
    let already_tested = state.db.latest_results_by_module();
    let mut queued: Vec<Value> = Vec::new();
    let mut skipped: Vec<Value> = Vec::new();
    let mut testable = 0usize;
    // Safety refusals must not be silently downgraded to "skipped": a suite that
    // asked for a deep run without consent is refused, exactly like POST /tests.
    let mut refusal: Option<String> = None;

    for module in orchestrator::MODULES.iter().copied() {
        // `system` is a composite: its evidence is the per-component tests, so it
        // is never queued as a suite member.
        if module == "system" {
            skipped.push(json!({
                "module": module,
                "reason": "Composite module — its evidence is the per-component tests.",
                "composite": true,
            }));
            continue;
        }

        let component = inventory.get(module).cloned().unwrap_or(Value::Null);
        if component.get("supported").and_then(Value::as_bool) != Some(true) {
            skipped.push(json!({
                "module": module,
                "reason": component.get("reason").and_then(Value::as_str)
                    .unwrap_or("No telemetry is available for this component on this machine."),
            }));
            continue;
        }
        testable += 1;
        if only_missing && already_tested.contains_key(module) {
            skipped.push(json!({ "module": module, "reason": "Already has test evidence." }));
            continue;
        }

        let request = json!({
            "module": module,
            "profile": profile.clone(),
            "options": options.clone(),
        });
        let policy = SafetyPolicy::from_payload(&request);
        if let Err(message) = policy.validate(&state.hardware) {
            if refusal.is_none() {
                refusal = Some(message.clone());
            }
            skipped.push(json!({ "module": module, "reason": message }));
            continue;
        }

        let session_id = uuid_like();
        if let Err(message) = state.db.create_session(
            &session_id,
            &policy.module,
            &policy.profile,
            policy.duration_seconds,
        ) {
            skipped.push(json!({ "module": module, "reason": message }));
            continue;
        }

        {
            let mut running = match state.running.lock() {
                Ok(guard) => guard,
                Err(poisoned) => poisoned.into_inner(),
            };
            running.insert(session_id.clone());
        }

        let state_clone = Arc::clone(&state);
        let id = session_id.clone();
        let module_name = policy.module.clone();
        let profile_name = policy.profile.clone();
        let duration = policy.duration_seconds;
        std::thread::spawn(move || {
            orchestrator::execute(
                Arc::clone(&state_clone.db),
                Arc::clone(&state_clone.hardware),
                Arc::clone(&state_clone.sensors),
                id.clone(),
                module_name,
                profile_name,
                duration,
            );
            if let Ok(mut running) = state_clone.running.lock() {
                running.remove(&id);
            }
        });

        queued.push(json!({ "module": module, "session_id": session_id }));
    }

    let queued_count = queued.len();
    let skipped_count = skipped.len();

    if queued_count == 0 {
        if let Some(reason) = refusal {
            return error(StatusCode::BAD_REQUEST, "SAFETY_POLICY", &reason);
        }
    }

    // Built outside json! because a `{ }` block after a key is parsed as a nested
    // object by the macro, not as an expression.
    let message = if queued_count > 0 {
        format!("{} test(s) queued, {} module(s) skipped.", queued_count, skipped_count)
    } else if only_missing && testable > 0 {
        "Nothing to queue: every testable module already has test evidence.".to_string()
    } else {
        "Nothing to queue: no module on this machine is testable with this profile.".to_string()
    };

    (
        StatusCode::ACCEPTED,
        Json(json!({
            "profile": profile,
            "queued": queued,
            "queued_count": queued_count,
            "skipped": skipped,
            "skipped_count": skipped_count,
            "only_missing": only_missing,
            "queued_at": utc_now(),
            "message": message,
        })),
    )
        .into_response()
}

async fn get_test(State(state): State<Shared>, Path(id): Path<String>) -> Response {
    match state.db.get_session(&id) {
        Some(session) => Json(session).into_response(),
        None => error(StatusCode::NOT_FOUND, "NOT_FOUND", "Unknown test session"),
    }
}

async fn stop_test(State(state): State<Shared>, Path(id): Path<String>) -> Response {
    match state.db.get_session(&id) {
        Some(session) => {
            let status = session.get("status").and_then(Value::as_str).unwrap_or("");
            if matches!(status, "finished" | "cancelled" | "failed") {
                return error(StatusCode::CONFLICT, "CONFLICT", "Test already completed.");
            }
            state.db.update_session(&id, Some("cancelled"), None, None, None, Some("Cancelled by user"));
            (StatusCode::ACCEPTED, Json(json!({ "id": id, "action": "stop", "accepted": true })))
                .into_response()
        }
        None => error(StatusCode::NOT_FOUND, "NOT_FOUND", "Unknown test session"),
    }
}

async fn list_reports(State(state): State<Shared>) -> Json<Value> {
    Json(json!({
        "reports": state.db.recent_results(50),
        "results": state.db.recent_results(50),
    }))
}

fn build_report(state: &Shared, id: &str) -> Option<Value> {
    let session = state.db.get_session(id)?;
    let evidence = state
        .db
        .recent_results(200)
        .into_iter()
        .find(|result| result.get("session_id").and_then(Value::as_str) == Some(id));
    Some(json!({
        "report_kind": "test_session",
        "generated_at": utc_now(),
        "session": session,
        "verdict": evidence
            .as_ref()
            .and_then(|result| result.get("verdict").cloned())
            .unwrap_or(Value::Null),
        "evidence": evidence
            .as_ref()
            .and_then(|result| result.get("evidence").cloned())
            .unwrap_or(Value::Null),
        "fingerprint": evidence
            .as_ref()
            .and_then(|result| result.get("fingerprint").cloned())
            .unwrap_or(Value::Null),
    }))
}


/// Inventory enriched with the engine-backed components, so the verdict engine
/// sees the same shape the reference implementation produces.
fn enriched_inventory(state: &Shared) -> Value {
    let mut inventory = state.hardware.inventory();
    if let Value::Object(ref mut map) = inventory {
        map.insert("pcie".to_string(), state.pcie.snapshot());
        map.insert("power".to_string(), state.power.snapshot());
    }
    inventory
}

async fn power_state(State(state): State<Shared>) -> Json<Value> {
    let mut snapshot = state.power.snapshot();
    if let Value::Object(ref mut map) = snapshot {
        map.insert("measured_at".to_string(), json!(utc_now()));
    }
    Json(snapshot)
}

async fn power_measure(State(state): State<Shared>) -> Json<Value> {
    let mut plateau = state.power.plateau(3, 250);
    if let Value::Object(ref mut map) = plateau {
        map.insert("measured_at".to_string(), json!(utc_now()));
        map.insert(
            "source".to_string(),
            json!("/sys/class/powercap/*/energy_uj (three samples)"),
        );
    }
    Json(plateau)
}

async fn pcie_state(State(state): State<Shared>) -> Json<Value> {
    let mut snapshot = state.pcie.snapshot();
    let table = if snapshot.get("supported").and_then(Value::as_bool) == Some(true) {
        Value::Array(state.pcie.link_table())
    } else {
        Value::Array(Vec::new())
    };
    if let Value::Object(ref mut map) = snapshot {
        map.insert("link_table".to_string(), table);
    }
    Json(snapshot)
}

async fn change_timeline(State(state): State<Shared>) -> Json<Value> {
    Json(changes::since(&state.db.latest_snapshots(6)))
}

async fn advice_report(State(state): State<Shared>) -> Json<Value> {
    let inventory = enriched_inventory(&state);
    let verdict = health::verdict(&inventory, &state.db.latest_results_by_module());
    let change_summary = changes::since(&state.db.latest_snapshots(6));
    let latest = change_summary.get("latest").cloned().unwrap_or(json!({}));
    Json(advice::report(
        &inventory,
        &verdict,
        &latest,
        &state.db.recent_results(50),
    ))
}

async fn report_html(State(state): State<Shared>, Path(id): Path<String>) -> Response {
    match build_report(&state, &id) {
        Some(report) => {
            let body = crate::html::render_session_report(&report);
            (
                StatusCode::OK,
                [
                    ("Content-Type", "text/html; charset=utf-8"),
                    ("Cache-Control", "no-store"),
                ],
                body,
            )
                .into_response()
        }
        None => error(StatusCode::NOT_FOUND, "NOT_FOUND", "Unknown test session"),
    }
}

async fn get_report(State(state): State<Shared>, Path(id): Path<String>) -> Response {
    match build_report(&state, &id) {
        Some(report) => Json(report).into_response(),
        None => error(StatusCode::NOT_FOUND, "NOT_FOUND", "Unknown test session"),
    }
}

async fn report_pdf(State(state): State<Shared>, Path(id): Path<String>) -> Response {
    match build_report(&state, &id) {
        Some(report) => {
            let bytes = crate::pdf::render_session_report(&report);
            (
                StatusCode::OK,
                [
                    ("Content-Type", "application/pdf"),
                    ("Content-Disposition", "attachment; filename=\"werkatos-report.pdf\""),
                ],
                bytes,
            )
                .into_response()
        }
        None => error(StatusCode::NOT_FOUND, "NOT_FOUND", "Unknown test session"),
    }
}

async fn packages() -> Json<Value> {
    let catalog = [
        ("lshw", "Hardware inventory", "GPL-2.0", 1),
        ("pciutils", "PCI enumeration", "GPL-2.0", 1),
        ("usbutils", "USB enumeration", "GPL-2.0", 1),
        ("dmidecode", "DMI/SMBIOS (root)", "GPL-2.0", 4),
        ("lm_sensors", "Temperature and fans", "GPL-2.0", 2),
        ("smartmontools", "SMART health", "GPL-2.0", 3),
        ("nvme-cli", "NVMe health log", "GPL-2.0", 3),
        ("stress-ng", "CPU stress profiles", "GPL-2.0", 3),
        ("memtester", "RAM fault detection", "GPL-2.0", 3),
        ("fio", "Storage throughput", "GPL-2.0", 3),
        ("glmark2", "GPU benchmark", "GPL-3.0", 3),
        ("vulkan-tools", "Vulkan capability", "Apache-2.0", 3),
        ("iperf3", "Network throughput", "BSD-3-Clause", 4),
        ("ethtool", "Link capabilities", "GPL-2.0", 4),
        ("fwupd", "Firmware updates", "LGPL-2.1", 6),
        ("upower", "Battery details", "GPL-2.0", 2),
    ];
    let entries: Vec<Value> = catalog
        .iter()
        .map(|(name, purpose, license, phase)| {
            json!({
                "name": name,
                "purpose": purpose,
                "license": license,
                "phase": phase,
                "installed": false,
                "version": Value::Null,
                "adapter_active": *phase <= 1,
            })
        })
        .collect();
    Json(json!({ "packages": entries, "installed_count": 0, "total": catalog.len() }))
}

async fn events(
    State(state): State<Shared>,
) -> Sse<impl futures_util::Stream<Item = Result<Event, std::convert::Infallible>>> {
    let (tx, rx) = tokio::sync::mpsc::channel::<Event>(16);
    tokio::spawn(async move {
        let mut ticker = tokio::time::interval(Duration::from_secs(2));
        loop {
            ticker.tick().await;
            let snapshot = state.sensors.snapshot();
            let payload = serde_json::to_string(&snapshot).unwrap_or_else(|_| "{}".to_string());
            if tx.send(Event::default().event("snapshot").data(payload)).await.is_err() {
                break;
            }
        }
    });
    Sse::new(ReceiverStream::new(rx).map(Ok))
}

fn uuid_like() -> String {
    // No uuid crate: combine the clock, pid and an address to get a unique,
    // sortable-enough identifier for a local session.
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default();
    let nanos = now.as_nanos();
    let pid = std::process::id();
    let entropy = &now as *const _ as usize;
    format!(
        "{:08x}-{:04x}-{:04x}-{:04x}-{:012x}",
        (nanos >> 32) as u32,
        (nanos >> 16) as u16,
        nanos as u16,
        pid as u16,
        (entropy as u64) & 0xffff_ffff_ffff
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn generated_ids_are_unique_enough() {
        let first = uuid_like();
        let second = uuid_like();
        assert_ne!(first, second);
        assert_eq!(first.len(), 36);
    }
}
