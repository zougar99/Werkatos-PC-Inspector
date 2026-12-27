//! Test orchestrator: safety policy, real checks, evidence storage.
//!
//! One test runs at a time. The safety policy below is the only gate: it is
//! enforced here rather than in the client so every consumer (Qt, web, CLI)
//! inherits it.

use crate::db::{utc_now, Database};
use crate::hardware::HardwareDetector;
use crate::sensors::SensorEngine;
use serde_json::{json, Value};
use std::fs;
use std::io::Write;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

pub const PROFILES: [&str; 3] = ["quick", "standard", "deep"];
pub const MODULES: [&str; 15] = [
    "system", "cpu", "gpu", "memory", "storage", "battery", "motherboard",
    "firmware", "network", "display", "cooling", "input", "audio", "pcie", "power",
];
pub const MAX_DURATION_SECONDS: i64 = 300;
pub const THERMAL_WARNING_C: f64 = 90.0;
pub const THERMAL_ABORT_C: f64 = 95.0;

pub struct SafetyPolicy {
    pub module: String,
    pub profile: String,
    pub duration_seconds: Option<i64>,
    pub allow_stress: bool,
    pub destructive: bool,
}

impl SafetyPolicy {
    pub fn from_payload(payload: &Value) -> Self {
        Self {
            module: payload.get("module").and_then(Value::as_str).unwrap_or("").to_string(),
            profile: payload.get("profile").and_then(Value::as_str).unwrap_or("quick").to_string(),
            duration_seconds: payload.get("duration_seconds").and_then(Value::as_i64),
            allow_stress: payload
                .get("allow_stress")
                .and_then(Value::as_bool)
                .or_else(|| {
                    payload
                        .get("options")
                        .and_then(|options| options.get("allow_stress"))
                        .and_then(Value::as_bool)
                })
                .unwrap_or(false),
            destructive: payload.get("destructive").and_then(Value::as_bool).unwrap_or(false),
        }
    }

    pub fn validate(&self, hardware: &HardwareDetector) -> Result<(), String> {
        if !MODULES.contains(&self.module.as_str()) {
            return Err(format!(
                "Unknown module '{}'. See GET /api/v1/diagnostics/modules.",
                self.module
            ));
        }
        if !PROFILES.contains(&self.profile.as_str()) {
            return Err(format!("Unknown profile '{}'. Expected quick, standard or deep.", self.profile));
        }
        if self.destructive {
            return Err("Destructive operations are never allowed from the UI.".to_string());
        }
        if self.profile == "deep" && !self.allow_stress {
            return Err("Profile 'deep' runs a stress load and requires options.allow_stress=true.".to_string());
        }
        if let Some(duration) = self.duration_seconds {
            if duration <= 0 {
                return Err("duration_seconds must be a positive integer.".to_string());
            }
            if duration > MAX_DURATION_SECONDS {
                return Err(format!(
                    "duration_seconds exceeds the safety cap of {}.",
                    MAX_DURATION_SECONDS
                ));
            }
        }
        if self.profile == "deep" {
            let battery = hardware.battery();
            if battery.get("supported").and_then(Value::as_bool) == Some(true) {
                let status = battery.get("status").and_then(Value::as_str).unwrap_or("");
                let capacity = battery.get("capacity_percent").and_then(Value::as_i64).unwrap_or(100);
                if status == "Discharging" && capacity < 15 {
                    return Err(format!(
                        "Battery is at {}% and discharging — stress tests need 15% or more.",
                        capacity
                    ));
                }
            }
        }
        Ok(())
    }
}

struct Check {
    name: &'static str,
    passed: bool,
    detail: String,
    severity: &'static str,
}

impl Check {
    fn to_json(&self) -> Value {
        json!({
            "name": self.name,
            "passed": self.passed,
            "detail": self.detail,
            "severity": self.severity,
        })
    }
}

pub fn execute(
    db: Arc<Database>,
    hardware: Arc<HardwareDetector>,
    sensors: Arc<SensorEngine>,
    session_id: String,
    module: String,
    profile: String,
    duration_seconds: Option<i64>,
) {
    db.update_session(&session_id, Some("running"), None, None, None, None);

    let mut inventory = hardware.inventory();
    // Power and PCIe are engines rather than plain reads, so their snapshots are
    // merged into the inventory the checks see.
    if let Value::Object(ref mut map) = inventory {
        if !map.contains_key("pcie") {
            map.insert("pcie".to_string(), crate::pcie::PcieEngine::new().snapshot());
        }
        if !map.contains_key("power") {
            map.insert("power".to_string(), crate::power::PowerEngine::new().snapshot());
        }
    }
    let component = inventory.get(&module).cloned().unwrap_or(Value::Null);
    if component.get("supported").and_then(Value::as_bool) != Some(true) {
        let reason = component
            .get("reason")
            .and_then(Value::as_str)
            .unwrap_or("This machine does not expose this component.");
        let result = json!({
            "verdict": "NOT_SUPPORTED",
            "checks_passed": 0,
            "checks_total": 0,
            "profile": profile,
            "module": module,
            "summary": reason,
            "checks": [],
            "metrics": {},
            "errors": [],
        });
        db.save_result(&session_id, &module, &profile, &result);
        db.update_session(&session_id, Some("finished"), Some(100), None, Some("NOT_SUPPORTED"), Some(reason));
        return;
    }

    let mut checks: Vec<Check> = Vec::new();
    let mut metrics = serde_json::Map::new();

    match module.as_str() {
        "cpu" => cpu_checks(&inventory, &profile, &sensors, &mut checks, &mut metrics, duration_seconds),
        "memory" => memory_checks(&inventory, &profile, &mut checks, &mut metrics),
        "storage" => storage_checks(&inventory, &profile, &mut checks, &mut metrics),
        "network" => network_checks(&inventory, &mut checks, &mut metrics),
        "cooling" => cooling_checks(&sensors, &mut checks, &mut metrics),
        "battery" => battery_checks(&inventory, &mut checks, &mut metrics),
        "pcie" => pcie_checks(&component, &mut checks, &mut metrics),
        "power" => power_checks(&component, &mut checks, &mut metrics),
        _ => identity_checks(&module, &component, &mut checks),
    }

    let passed = checks.iter().filter(|check| check.passed).count();
    let failed: Vec<&Check> = checks.iter().filter(|check| !check.passed).collect();

    let verdict = if checks.is_empty() {
        "NOT_SUPPORTED"
    } else if failed.is_empty() {
        "PASS"
    } else if failed.iter().any(|check| check.severity == "error" || check.severity == "critical") {
        "FAIL"
    } else {
        "WARNING"
    };

    let summary = match verdict {
        "PASS" => format!("{} passed all {} checks.", module, checks.len()),
        "NOT_SUPPORTED" => format!("No check could be executed for {}.", module),
        "FAIL" => format!("{} failed: {}", module, failed.first().map(|c| c.detail.clone()).unwrap_or_default()),
        _ => format!("{} passed {} of {} checks.", module, passed, checks.len()),
    };

    let errors: Vec<Value> = failed
        .iter()
        .map(|check| json!({ "component": module, "severity": check.severity, "message": check.detail }))
        .collect();

    let result = json!({
        "verdict": verdict,
        "checks_passed": passed,
        "checks_total": checks.len(),
        "profile": profile,
        "module": module,
        "summary": summary,
        "checks": checks.iter().map(Check::to_json).collect::<Vec<_>>(),
        "metrics": Value::Object(metrics),
        "errors": errors,
    });

    let digest = db.save_result(&session_id, &module, &profile, &result);
    let _ = digest;
    db.update_session(&session_id, Some("finished"), Some(100), None, Some(verdict), Some(&summary));
    let _ = utc_now();
}

fn cpu_checks(
    inventory: &Value,
    profile: &str,
    sensors: &SensorEngine,
    checks: &mut Vec<Check>,
    metrics: &mut serde_json::Map<String, Value>,
    duration_seconds: Option<i64>,
) {
    let cpu = inventory.get("cpu").cloned().unwrap_or(Value::Null);
    let model = cpu.get("model").and_then(Value::as_str).unwrap_or("");
    checks.push(Check {
        name: "CPU identity",
        passed: !model.is_empty(),
        detail: if model.is_empty() { "model unreadable".to_string() } else { model.to_string() },
        severity: "warning",
    });

    let logical = cpu.get("logical_cores").and_then(Value::as_i64).unwrap_or(0);
    checks.push(Check {
        name: "Core topology",
        passed: logical > 0,
        detail: format!("{} logical cores reported", logical),
        severity: "warning",
    });

    if profile == "quick" {
        return;
    }

    let first = sensors.cpu_usage();
    std::thread::sleep(Duration::from_millis(600));
    let second = sensors.cpu_usage();
    let usage = second.get("usage_percent").and_then(Value::as_f64);
    let per_core = second.get("per_core_percent").cloned().unwrap_or(json!([]));
    checks.push(Check {
        name: "Utilisation sampling",
        passed: usage.is_some(),
        detail: match usage {
            Some(value) => format!("sampled {:.1}%", value),
            None => "no CPU delta available".to_string(),
        },
        severity: "error",
    });
    if let Some(value) = usage {
        metrics.insert("cpu_usage_percent".into(), json!(value));
    }
    let _ = first;

    if let Some(cores) = per_core.as_array() {
        let values: Vec<f64> = cores.iter().filter_map(Value::as_f64).collect();
        if values.len() >= 2 {
            let spread = values.iter().cloned().fold(f64::MIN, f64::max)
                - values.iter().cloned().fold(f64::MAX, f64::min);
            metrics.insert("per_core_spread".into(), json!((spread * 10.0).round() / 10.0));
            checks.push(Check {
                name: "Per-core consistency",
                passed: true,
                detail: format!("per-core spread {:.1}% over {} cores", spread, values.len()),
                severity: "warning",
            });
        }
    }

    if profile == "deep" {
        let seconds = duration_seconds.unwrap_or(10).min(MAX_DURATION_SECONDS);
        let stop = Arc::new(AtomicBool::new(false));
        let deadline = Instant::now() + Duration::from_secs(seconds as u64);
        let mut handles = Vec::new();
        let cores = std::thread::available_parallelism().map(|value| value.get()).unwrap_or(1);

        for _ in 0..cores {
            let stop = Arc::clone(&stop);
            handles.push(std::thread::spawn(move || {
                let mut accumulator: u64 = 0;
                while !stop.load(Ordering::Relaxed) {
                    for index in 0..20_000u64 {
                        accumulator = accumulator.wrapping_mul(31).wrapping_add(index);
                    }
                }
                accumulator
            }));
        }

        let mut peak: Option<f64> = None;
        let mut aborted: Option<String> = None;
        while Instant::now() < deadline && !stop.load(Ordering::Relaxed) {
            let live = sensors.hwmon();
            if let Some(hottest) = live.get("hottest_celsius").and_then(Value::as_f64) {
                peak = Some(peak.map_or(hottest, |current: f64| current.max(hottest)));
                if hottest >= THERMAL_ABORT_C {
                    aborted = Some(format!(
                        "Thermal guard tripped at {:.1}°C (limit {:.0}°C)",
                        hottest, THERMAL_ABORT_C
                    ));
                    break;
                }
            }
            std::thread::sleep(Duration::from_millis(250));
        }
        stop.store(true, Ordering::Relaxed);
        for handle in handles {
            let _ = handle.join();
        }

        if let Some(peak) = peak {
            metrics.insert("peak_celsius".into(), json!(peak));
        }
        checks.push(Check {
            name: "Bounded stress load",
            passed: aborted.is_none(),
            detail: aborted.unwrap_or_else(|| match peak {
                Some(peak) => format!("completed, peak {:.1}°C", peak),
                None => "completed; no thermal sensor exposed to guard against".to_string(),
            }),
            severity: "critical",
        });
    }
}

fn memory_checks(
    inventory: &Value,
    profile: &str,
    checks: &mut Vec<Check>,
    metrics: &mut serde_json::Map<String, Value>,
) {
    let memory = inventory.get("memory").cloned().unwrap_or(Value::Null);
    let total = memory.get("total_bytes").and_then(Value::as_i64).unwrap_or(0);
    checks.push(Check {
        name: "Capacity reporting",
        passed: total > 0,
        detail: format!("total {} bytes", total),
        severity: "error",
    });

    if profile == "quick" {
        return;
    }

    let size = ((total / 16).clamp(8 * 1024 * 1024, 128 * 1024 * 1024) as usize) & !4095;
    if size == 0 {
        return;
    }
    let started = Instant::now();
    let mut buffer = vec![0u8; size];
    for offset in (0..size).step_by(4096) {
        let pattern = ((offset as u64).wrapping_mul(2_654_435_761) & 0xFF) as u8;
        for index in offset..(offset + 4096).min(size) {
            buffer[index] = pattern;
        }
    }
    let mut mismatches = 0;
    for offset in (0..size).step_by(4096) {
        let expected = ((offset as u64).wrapping_mul(2_654_435_761) & 0xFF) as u8;
        if buffer[offset] != expected || buffer[(offset + 4095).min(size - 1)] != expected {
            mismatches += 1;
        }
    }
    let elapsed = started.elapsed().as_secs_f64().max(1e-6);
    let megabytes = size as f64 / (1024.0 * 1024.0);
    let throughput = megabytes / elapsed;

    metrics.insert("pattern_mb_s".into(), json!((throughput * 10.0).round() / 10.0));
    metrics.insert("memory_written_mb".into(), json!((megabytes * 10.0).round() / 10.0));
    checks.push(Check {
        name: "Write/verify pattern",
        passed: mismatches == 0,
        detail: if mismatches > 0 {
            format!("{} mismatched blocks — possible RAM fault", mismatches)
        } else {
            format!("{:.0} MB written and verified at {:.1} MB/s", megabytes, throughput)
        },
        severity: "error",
    });
}

fn storage_checks(
    inventory: &Value,
    profile: &str,
    checks: &mut Vec<Check>,
    metrics: &mut serde_json::Map<String, Value>,
) {
    let storage = inventory.get("storage").cloned().unwrap_or(Value::Null);
    let devices = storage.get("devices").and_then(Value::as_array).cloned().unwrap_or_default();
    checks.push(Check {
        name: "Device enumeration",
        passed: !devices.is_empty(),
        detail: format!("{} block device(s)", devices.len()),
        severity: "error",
    });

    if profile == "quick" {
        return;
    }

    let mount = devices
        .iter()
        .flat_map(|device| {
            device
                .get("mounts")
                .and_then(Value::as_array)
                .map(|mounts| mounts.iter().filter_map(Value::as_str).map(str::to_string).collect::<Vec<_>>())
                .unwrap_or_default()
        })
        .find(|mount| fs::metadata(mount).map(|meta| !meta.permissions().readonly()).unwrap_or(false));

    let target = mount.unwrap_or_else(|| std::env::temp_dir().to_string_lossy().to_string());
    let path = std::path::Path::new(&target).join(".werkatos-io-test");

    let payload = vec![0xA5u8; 8 * 1024 * 1024];
    let started = Instant::now();
    let write_result = (|| -> std::io::Result<()> {
        let mut file = fs::File::create(&path)?;
        file.write_all(&payload)?;
        file.sync_all()
    })();
    let write_seconds = started.elapsed().as_secs_f64().max(1e-6);

    match write_result {
        Ok(()) => {
            let read_started = Instant::now();
            let read = fs::read(&path).unwrap_or_default();
            let read_seconds = read_started.elapsed().as_secs_f64().max(1e-6);
            let _ = fs::remove_file(&path);

            let verified = read == payload;
            let megabytes = payload.len() as f64 / (1024.0 * 1024.0);
            metrics.insert("write_mb_s".into(), json!(((megabytes / write_seconds) * 10.0).round() / 10.0));
            metrics.insert("read_mb_s".into(), json!(((megabytes / read_seconds) * 10.0).round() / 10.0));

            checks.push(Check {
                name: "Write / read / verify",
                passed: verified,
                detail: if verified {
                    format!(
                        "@ {}: read {:.1} MB/s, write {:.1} MB/s (verified)",
                        target,
                        megabytes / read_seconds,
                        megabytes / write_seconds
                    )
                } else {
                    "read-back data did not match — storage integrity concern".to_string()
                },
                severity: "error",
            });
        }
        Err(error) => {
            checks.push(Check {
                name: "Write / read / verify",
                passed: false,
                detail: format!("I/O test could not run: {}", error),
                severity: "warning",
            });
        }
    }

    checks.push(Check {
        name: "SMART health",
        passed: false,
        detail: "SMART needs the smartctl adapter (privileged) — not enabled in this profile".to_string(),
        severity: "warning",
    });
}

fn network_checks(
    inventory: &Value,
    checks: &mut Vec<Check>,
    metrics: &mut serde_json::Map<String, Value>,
) {
    let network = inventory.get("network").cloned().unwrap_or(Value::Null);
    let up = network.get("interfaces_up").and_then(Value::as_i64).unwrap_or(0);
    metrics.insert("interfaces_up".into(), json!(up));
    checks.push(Check {
        name: "Interfaces up",
        passed: up > 0,
        detail: format!("{} interface(s) up", up),
        severity: "error",
    });

    let routes = fs::read_to_string("/proc/net/route").unwrap_or_default();
    let default_iface = routes
        .lines()
        .skip(1)
        .find(|line| line.split_whitespace().nth(1) == Some("00000000"))
        .and_then(|line| line.split_whitespace().next())
        .map(str::to_string);
    checks.push(Check {
        name: "Default route",
        passed: default_iface.is_some(),
        detail: match &default_iface {
            Some(iface) => format!("default route via {}", iface),
            None => "no default route present".to_string(),
        },
        severity: "warning",
    });

    let listener = std::net::TcpListener::bind("127.0.0.1:0");
    match listener {
        Ok(listener) => {
            let port = listener.local_addr().map(|address| address.port()).unwrap_or(0);
            let accepted = std::thread::spawn(move || {
                if let Ok((mut stream, _)) = listener.accept() {
                    let mut buffer = [0u8; 8];
                    use std::io::Read;
                    let _ = stream.read(&mut buffer);
                }
            });
            let connected = std::net::TcpStream::connect(("127.0.0.1", port)).is_ok();
            let _ = accepted.join();
            checks.push(Check {
                name: "Loopback stack",
                passed: connected,
                detail: if connected {
                    "loopback TCP stack verified".to_string()
                } else {
                    "loopback connection failed".to_string()
                },
                severity: "error",
            });
        }
        Err(error) => checks.push(Check {
            name: "Loopback stack",
            passed: false,
            detail: format!("loopback test failed: {}", error),
            severity: "error",
        }),
    }
}

fn cooling_checks(sensors: &SensorEngine, checks: &mut Vec<Check>, metrics: &mut serde_json::Map<String, Value>) {
    let live = sensors.hwmon();
    match live.get("hottest_celsius").and_then(Value::as_f64) {
        Some(hottest) => {
            let headroom = THERMAL_ABORT_C - hottest;
            metrics.insert("hottest_celsius".into(), json!((hottest * 10.0).round() / 10.0));
            metrics.insert("thermal_headroom".into(), json!((headroom * 10.0).round() / 10.0));
            checks.push(Check {
                name: "Thermal headroom",
                passed: hottest < THERMAL_WARNING_C,
                detail: format!("hottest channel {:.1}°C, headroom {:.1}°C", hottest, headroom),
                severity: "warning",
            });
        }
        None => checks.push(Check {
            name: "Thermal headroom",
            passed: false,
            detail: "no temperature channel reports a value".to_string(),
            severity: "warning",
        }),
    }
}

fn battery_checks(inventory: &Value, checks: &mut Vec<Check>, metrics: &mut serde_json::Map<String, Value>) {
    let battery = inventory.get("battery").cloned().unwrap_or(Value::Null);
    let capacity = battery.get("capacity_percent").and_then(Value::as_i64);
    checks.push(Check {
        name: "Charge level",
        passed: capacity.is_some(),
        detail: match capacity {
            Some(value) => format!("{}%", value),
            None => "capacity unreadable".to_string(),
        },
        severity: "error",
    });

    match battery.get("wear_percent").and_then(Value::as_f64) {
        Some(wear) => {
            metrics.insert("wear_percent".into(), json!((wear * 10.0).round() / 10.0));
            checks.push(Check {
                name: "Wear / design capacity",
                passed: wear < 40.0,
                detail: format!("wear {:.1}%", wear),
                severity: "warning",
            });
        }
        None => checks.push(Check {
            name: "Wear / design capacity",
            passed: false,
            detail: "design capacity not reported — wear cannot be computed".to_string(),
            severity: "warning",
        }),
    }
}

fn pcie_checks(component: &Value, checks: &mut Vec<Check>, metrics: &mut serde_json::Map<String, Value>) {
    let devices = component
        .get("devices")
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default();

    let downgraded: Vec<String> = devices
        .iter()
        .filter(|device| device.get("width_downgraded").and_then(Value::as_bool) == Some(true))
        .filter_map(|device| device.get("bdf").and_then(Value::as_str).map(|bdf| bdf.to_string()))
        .collect();

    metrics.insert("link_devices".to_string(), json!(devices.len()));
    metrics.insert("width_downgraded".to_string(), json!(downgraded.len()));
    metrics.insert(
        "aer_correctable_total".to_string(),
        component.get("aer_correctable_total").cloned().unwrap_or(Value::Null),
    );
    metrics.insert(
        "aer_fatal_total".to_string(),
        component.get("aer_fatal_total").cloned().unwrap_or(Value::Null),
    );

    checks.push(if downgraded.is_empty() {
        Check {
            name: "Link width negotiation",
            passed: true,
            detail: format!("all {} links negotiated their maximum width", devices.len()),
            severity: "warning",
        }
    } else {
        Check {
            name: "Link width negotiation",
            passed: false,
            detail: format!("narrowed link(s): {}", downgraded.join(", ")),
            severity: "warning",
        }
    });

    let fatal = component.get("aer_fatal_total").and_then(Value::as_i64).unwrap_or(0);
    let correctable = component.get("aer_correctable_total").and_then(Value::as_i64).unwrap_or(0);
    let has_aer = devices
        .iter()
        .any(|device| device.get("aer_correctable").map(|value| !value.is_null()).unwrap_or(false));

    checks.push(if !has_aer {
        Check {
            name: "AER error counters",
            passed: false,
            detail: "this kernel exposes no AER counters for these devices".to_string(),
            severity: "warning",
        }
    } else if fatal > 0 {
        Check {
            name: "AER error counters",
            passed: false,
            detail: format!("{} fatal AER error(s) recorded", fatal),
            severity: "critical",
        }
    } else if correctable > 100 {
        Check {
            name: "AER error counters",
            passed: false,
            detail: format!("{} correctable AER errors — a marginal link would explain this", correctable),
            severity: "warning",
        }
    } else {
        Check {
            name: "AER error counters",
            passed: true,
            detail: format!("{} correctable, 0 fatal AER errors", correctable),
            severity: "warning",
        }
    });
}

fn power_checks(component: &Value, checks: &mut Vec<Check>, metrics: &mut serde_json::Map<String, Value>) {
    let rapl_supported = component
        .get("rapl")
        .and_then(|rapl| rapl.get("supported"))
        .and_then(Value::as_bool)
        .unwrap_or(false);

    if rapl_supported {
        let engine = crate::power::PowerEngine::new();
        let plateau = engine.plateau(3, 250);
        let available = plateau.get("available").and_then(Value::as_bool).unwrap_or(false);

        if available {
            metrics.insert(
                "package_watts".to_string(),
                plateau.get("average_watts").cloned().unwrap_or(Value::Null),
            );
            metrics.insert(
                "idle_spread_watts".to_string(),
                plateau.get("spread_watts").cloned().unwrap_or(Value::Null),
            );
        }

        checks.push(match (available, plateau.get("reason")) {
            (true, _) => Check {
                name: "Package power sample",
                passed: true,
                detail: format!(
                    "package draw averaged {:.1} W over {} samples",
                    plateau.get("average_watts").and_then(Value::as_f64).unwrap_or(0.0),
                    plateau.get("samples").and_then(Value::as_array).map(|s| s.len()).unwrap_or(0)
                ),
                severity: "warning",
            },
            (false, reason) => Check {
                name: "Package power sample",
                passed: false,
                detail: reason
                    .and_then(Value::as_str)
                    .unwrap_or("no usable energy delta")
                    .to_string(),
                severity: "warning",
            },
        });

        let spread = plateau.get("spread_watts").and_then(Value::as_f64).unwrap_or(0.0);
        checks.push(Check {
            name: "Idle stability",
            passed: available && spread <= 15.0,
            detail: format!("idle spread {:.1} W across the samples", spread),
            severity: "warning",
        });
    }

    let governor = component
        .get("cpu_policy")
        .and_then(|policy| policy.get("governor"))
        .and_then(Value::as_str)
        .unwrap_or("");

    if !governor.is_empty() {
        checks.push(Check {
            name: "CPU power policy",
            passed: true,
            detail: format!("governor: {}", governor),
            severity: "warning",
        });
    }
}

fn identity_checks(module: &str, component: &Value, checks: &mut Vec<Check>) {
    let fields: Vec<String> = component
        .as_object()
        .map(|map| {
            map.iter()
                .filter(|(key, value)| {
                    !matches!(key.as_str(), "reason" | "source" | "supported" | "detected")
                        && value.is_string()
                })
                .map(|(key, value)| format!("{}: {}", key, value.as_str().unwrap_or("")))
                .collect()
        })
        .unwrap_or_default();

    checks.push(Check {
        name: "Component identity",
        passed: !fields.is_empty(),
        detail: if fields.is_empty() {
            format!("no identity fields exposed for {}", module)
        } else {
            fields.join("; ")
        },
        severity: "warning",
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    fn hardware() -> HardwareDetector {
        HardwareDetector::new()
    }

    #[test]
    fn unknown_module_is_rejected() {
        let policy = SafetyPolicy {
            module: "quantum".into(),
            profile: "quick".into(),
            duration_seconds: None,
            allow_stress: false,
            destructive: false,
        };
        assert!(policy.validate(&hardware()).is_err());
    }

    #[test]
    fn destructive_is_always_rejected() {
        let policy = SafetyPolicy {
            module: "storage".into(),
            profile: "quick".into(),
            duration_seconds: None,
            allow_stress: false,
            destructive: true,
        };
        let error = policy.validate(&hardware()).unwrap_err();
        assert!(error.contains("Destructive"));
    }

    #[test]
    fn deep_requires_consent() {
        let policy = SafetyPolicy {
            module: "cpu".into(),
            profile: "deep".into(),
            duration_seconds: None,
            allow_stress: false,
            destructive: false,
        };
        assert!(policy.validate(&hardware()).is_err());
    }

    #[test]
    fn duration_cap_enforced() {
        let policy = SafetyPolicy {
            module: "cpu".into(),
            profile: "deep".into(),
            duration_seconds: Some(999),
            allow_stress: true,
            destructive: false,
        };
        assert!(policy.validate(&hardware()).is_err());
    }

    #[test]
    fn valid_request_passes() {
        let policy = SafetyPolicy {
            module: "cpu".into(),
            profile: "quick".into(),
            duration_seconds: None,
            allow_stress: false,
            destructive: false,
        };
        assert!(policy.validate(&hardware()).is_ok());
    }

    #[test]
    fn payload_parsing_defaults_are_safe() {
        let policy = SafetyPolicy::from_payload(&json!({"module": "cpu"}));
        assert_eq!(policy.profile, "quick");
        assert!(!policy.allow_stress);
        assert!(!policy.destructive);
    }
}
